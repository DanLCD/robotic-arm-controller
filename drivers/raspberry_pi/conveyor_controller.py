"""Conveyor belt (TB6600 stepper) & 3 sorting diverter servos controller for Raspberry Pi 3B+."""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

from config import (
    SORTING_SERVOS,
    TB6600_DEFAULT_HZ,
    TB6600_DIR_GPIO,
    TB6600_ENA_ACTIVE_LOW,
    TB6600_ENA_GPIO,
    TB6600_MAX_HZ,
    TB6600_MIN_HZ,
    TB6600_PUL_GPIO,
    SortingServoConfig,
)

logger = logging.getLogger(__name__)

GATE_DEFAULTS_PATH = Path(__file__).resolve().parent / "pi_gate_defaults.json"

try:
    import pigpio  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    pigpio = None


def gate_angle_to_pulse_us(angle: float, cfg: SortingServoConfig) -> int:
    clamped = max(0.0, min(180.0, float(angle)))
    return int(round(cfg.min_pulse_us + (clamped / 180.0) * (cfg.max_pulse_us - cfg.min_pulse_us)))


class PiConveyorController:
    """Drives TB6600 stepper via pigpio DMA PWM + 3 sorting diverter servos."""

    def __init__(self, defaults_path: Path = GATE_DEFAULTS_PATH) -> None:
        self._lock = threading.Lock()
        self._pi = None
        self._defaults_path = defaults_path
        self.hardware_mode: str = "sim"
        self.belt_running: bool = False
        self.belt_speed_hz: int = TB6600_DEFAULT_HZ
        self.belt_direction: int = 1  # 1 = forward, -1 = reverse
        self._last_hw_direction: int | None = None
        self._estopped: bool = False
        self._closed_angles: dict[str, float] = {
            color: cfg.closed_angle for color, cfg in SORTING_SERVOS.items()
        }
        self._load_gate_defaults()
        self.gates: dict[str, float] = dict(self._closed_angles)

    def _load_gate_defaults(self) -> None:
        if not self._defaults_path.exists():
            return
        try:
            data = json.loads(self._defaults_path.read_text(encoding="utf-8"))
            for color in SORTING_SERVOS:
                if color in data:
                    val = data[color]
                    angle = val["closed_angle"] if isinstance(val, dict) else val
                    self._closed_angles[color] = round(max(0.0, min(180.0, float(angle))), 1)
            logger.info("Loaded persisted Pi gate closed angles: %s", self._closed_angles)
        except Exception as exc:
            logger.warning("Could not load %s (%s); using factory gate defaults.", self._defaults_path, exc)

    def _save_gate_defaults(self) -> None:
        tmp_path = self._defaults_path.with_suffix(".json.tmp")
        try:
            payload = json.dumps(self._closed_angles, indent=2)
            tmp_path.write_text(payload, encoding="utf-8")
            os.replace(tmp_path, self._defaults_path)
        except Exception as exc:
            logger.warning("Could not persist gate defaults to %s: %s", self._defaults_path, exc)
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass

    def update_gate_defaults(self, closed_angles: dict[str, float]) -> None:
        """Persist custom closed_angle per gate so the Pi boots straight to the right angles."""
        with self._lock:
            for color, raw_val in closed_angles.items():
                key = color.lower()
                if key in SORTING_SERVOS:
                    angle = raw_val["closed_angle"] if isinstance(raw_val, dict) else raw_val
                    self._closed_angles[key] = round(max(0.0, min(180.0, float(angle))), 1)
            self._save_gate_defaults()
            logger.info("Updated Pi boot gate closed angles: %s", self._closed_angles)

    def start(self) -> None:
        with self._lock:
            self.gates = dict(self._closed_angles)
            if pigpio is not None:
                pi = pigpio.pi()
                if pi.connected:
                    self._pi = pi
                    self.hardware_mode = "pigpio"
                    pi.set_mode(TB6600_PUL_GPIO, pigpio.OUTPUT)
                    pi.set_mode(TB6600_DIR_GPIO, pigpio.OUTPUT)
                    pi.set_mode(TB6600_ENA_GPIO, pigpio.OUTPUT)
                    self._apply_belt_hw()
                    for color, angle in self.gates.items():
                        self._apply_gate_hw(color, angle)
                    logger.info("PiConveyorController connected to pigpiod (gates=%s).", self.gates)
                    return
            logger.info("PiConveyorController running in simulation mode (gates=%s).", self.gates)

    def stop(self) -> None:
        with self._lock:
            self._estop_locked()
            if self._pi is not None:
                for cfg in SORTING_SERVOS.values():
                    try:
                        self._pi.set_servo_pulsewidth(cfg.bcm_gpio, 0)
                    except Exception:
                        pass
                self._pi.stop()
                self._pi = None

    def set_belt(self, running: bool, speed_hz: int | None = None, direction: int = 1) -> None:
        with self._lock:
            want_running = bool(running)
            if want_running and self._estopped:
                raise RuntimeError("Conveyor is ESTOPPED; send reset before starting belt")
            if speed_hz is not None:
                self.belt_speed_hz = max(TB6600_MIN_HZ, min(TB6600_MAX_HZ, int(speed_hz)))
            self.belt_direction = 1 if direction >= 0 else -1
            self.belt_running = want_running
            self._apply_belt_hw()

    def set_gate(self, color: str, angle: float) -> None:
        with self._lock:
            if self._estopped:
                raise RuntimeError("Conveyor is ESTOPPED; send reset before moving gates")
            key = color.lower()
            if key not in SORTING_SERVOS:
                raise ValueError(f"Unknown sorting gate color: {color}")
            clamped = round(max(0.0, min(180.0, float(angle))), 1)
            self.gates[key] = clamped
            self._apply_gate_hw(key, clamped)

    def _estop_locked(self) -> None:
        self._estopped = True
        self.belt_running = False
        self._apply_belt_hw()
        for color, closed_angle in self._closed_angles.items():
            self.gates[color] = closed_angle
            self._apply_gate_hw(color, closed_angle)

    def estop(self) -> None:
        with self._lock:
            self._estop_locked()

    def reset(self) -> None:
        with self._lock:
            self._estopped = False

    def get_state(self) -> dict[str, Any]:
        with self._lock:
            return {
                "belt_running": self.belt_running,
                "belt_speed_hz": self.belt_speed_hz,
                "belt_direction": self.belt_direction,
                "estopped": self._estopped,
                "gates": dict(self.gates),
                "closed_angles": dict(self._closed_angles),
            }

    def _apply_belt_hw(self) -> None:
        if self._pi is None:
            return
        ena_on = 0 if TB6600_ENA_ACTIVE_LOW else 1
        ena_off = 1 - ena_on
        if self.belt_running:
            dir_changed = self._last_hw_direction != self.belt_direction
            if dir_changed:
                # Pause pulses briefly so TB6600 meets DIR-to-PUL setup time when reversing on the fly
                self._pi.set_PWM_dutycycle(TB6600_PUL_GPIO, 0)
            self._pi.write(TB6600_ENA_GPIO, ena_on)
            self._pi.write(TB6600_DIR_GPIO, 0 if self.belt_direction >= 0 else 1)
            self._last_hw_direction = self.belt_direction
            if dir_changed:
                time.sleep(0.001)
            self._pi.set_PWM_frequency(TB6600_PUL_GPIO, self.belt_speed_hz)
            self._pi.set_PWM_dutycycle(TB6600_PUL_GPIO, 128)  # 50% square wave
        else:
            self._pi.set_PWM_dutycycle(TB6600_PUL_GPIO, 0)
            self._pi.write(TB6600_ENA_GPIO, ena_off)

    def _apply_gate_hw(self, color: str, angle: float) -> None:
        if self._pi is None:
            return
        cfg = SORTING_SERVOS[color]
        self._pi.set_servo_pulsewidth(cfg.bcm_gpio, gate_angle_to_pulse_us(angle, cfg))
