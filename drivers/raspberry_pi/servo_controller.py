"""Hardware-timed servo controller for Raspberry Pi 3B+ using pigpio."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from typing import Literal

from config import (
    DEFAULT_SPEED_DPS,
    MAX_SPEED_DPS,
    MIN_SPEED_DPS,
    SERVO_CONFIGS,
    SERVO_UPDATE_HZ,
    ServoPinConfig,
)

logger = logging.getLogger(__name__)

ArmState = Literal["READY", "MOVING", "ESTOPPED"]

try:
    import pigpio  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - allows running/testing off-Pi
    pigpio = None


def angle_to_pulse_us(
    angle: float,
    cfg: ServoPinConfig,
    min_angle: float | None = None,
    max_angle: float | None = None,
    inverted: bool | None = None,
) -> int:
    """Convert logical joint angle (deg) to servo PWM pulse width (microseconds)."""
    lo = cfg.min_angle if min_angle is None else min_angle
    hi = cfg.max_angle if max_angle is None else max_angle
    inv = cfg.inverted if inverted is None else inverted
    clamped = max(lo, min(hi, float(angle)))
    physical_deg = (180.0 - clamped) if inv else clamped
    ratio = max(0.0, min(1.0, physical_deg / 180.0))
    return int(round(cfg.min_pulse_us + ratio * (cfg.max_pulse_us - cfg.min_pulse_us)))


class PiServoController:
    """Drives 6 heavy-duty servos via pigpio DMA PWM with smooth speed ramping."""

    def __init__(self, enabled: bool = True) -> None:
        self._lock = threading.Lock()
        self._pi = None
        self._boot_enabled: bool = enabled
        self._pwm_enabled: bool = enabled
        self.hardware_mode: str = "sim" if enabled else "disabled (external Mega)"
        self._min_angles: list[float] = [c.min_angle for c in SERVO_CONFIGS]
        self._max_angles: list[float] = [c.max_angle for c in SERVO_CONFIGS]
        self._home_angles: list[float] = [c.home_angle for c in SERVO_CONFIGS]
        self._inverted: list[bool] = [c.inverted for c in SERVO_CONFIGS]
        self._angles: list[float] = [c.home_angle for c in SERVO_CONFIGS]
        self._targets: list[float] = [c.home_angle for c in SERVO_CONFIGS]
        self._speed_dps: float = DEFAULT_SPEED_DPS
        self._state: ArmState = "READY"
        self._running = False
        self._loop_task: asyncio.Task[None] | None = None

    @property
    def pwm_enabled(self) -> bool:
        with self._lock:
            return self._pwm_enabled

    async def start(self) -> None:
        if not self._boot_enabled:
            with self._lock:
                self._pwm_enabled = False
                self.hardware_mode = "disabled (external Mega)"
            logger.info(
                "Arm servo PWM disabled via ARM_SERVOS_ENABLED=0 "
                "(6 arm GPIO pins left unclaimed for external Arduino Mega)."
            )
            return

        if pigpio is not None:
            pi = pigpio.pi()
            if pi.connected:
                with self._lock:
                    self._pi = pi
                    self.hardware_mode = "pigpio"
                logger.info("Connected to pigpiod for hardware-timed DMA servo PWM.")
            else:
                logger.warning(
                    "pigpio is installed but pigpiod daemon is not running "
                    "(run 'sudo systemctl start pigpiod'). Falling back to simulation mode."
                )
        else:
            logger.warning("pigpio not installed; running Raspberry Pi edge in simulation mode.")

        with self._lock:
            self._write_all_servos()
        self._running = True
        self._loop_task = asyncio.create_task(self._motion_loop())

    async def stop(self) -> None:
        self._running = False
        if self._loop_task is not None:
            self._loop_task.cancel()
            try:
                await self._loop_task
            except asyncio.CancelledError:
                pass
            self._loop_task = None

        with self._lock:
            if self._pi is not None:
                for cfg in SERVO_CONFIGS:
                    try:
                        # 0 stops PWM pulses so servos relax on clean shutdown
                        self._pi.set_servo_pulsewidth(cfg.bcm_gpio, 0)
                    except Exception:
                        pass
                self._pi.stop()
                self._pi = None

    def _release_all_servos(self) -> None:
        if self._pi is None:
            return
        for cfg in SERVO_CONFIGS:
            try:
                # 0 stops PWM pulses and frees pigpio DMA slots
                self._pi.set_servo_pulsewidth(cfg.bcm_gpio, 0)
            except Exception:
                pass

    def set_pwm_enabled(self, enabled: bool) -> None:
        """Enable or disable the 6 arm servo PWM outputs at runtime."""
        want = bool(enabled)
        if not self._boot_enabled and want:
            logger.info("Ignoring request to enable arm PWM because ARM_SERVOS_ENABLED=0 at boot.")
            return
        with self._lock:
            if want == self._pwm_enabled:
                return
            self._pwm_enabled = want
            if not want:
                self._release_all_servos()
                if self._state == "MOVING":
                    self._targets = list(self._angles)
                    self._state = "READY"
                logger.info("Released 6 arm servo PWM outputs (external Arduino Mega mode).")
            else:
                if self._state != "ESTOPPED":
                    self._write_all_servos()
                logger.info("Re-enabled 6 arm servo PWM outputs on Raspberry Pi.")

    def _write_all_servos(self) -> None:
        if self._pi is None or not self._pwm_enabled:
            return
        for i, (angle, cfg) in enumerate(zip(self._angles, SERVO_CONFIGS)):
            pulse = angle_to_pulse_us(
                angle,
                cfg,
                min_angle=self._min_angles[i],
                max_angle=self._max_angles[i],
                inverted=self._inverted[i],
            )
            self._pi.set_servo_pulsewidth(cfg.bcm_gpio, pulse)

    def update_joint_configs(self, joints: list[dict]) -> None:
        """Update per-joint min/max limits, home angles, and inversion flags at runtime."""
        if len(joints) != len(SERVO_CONFIGS):
            raise ValueError(f"Expected {len(SERVO_CONFIGS)} joint configs, got {len(joints)}")
        with self._lock:
            inversion_changed = False
            needs_move = False
            for i, j in enumerate(joints):
                lo = max(0.0, min(180.0, float(j.get("min_angle", self._min_angles[i]))))
                hi = max(lo, min(180.0, float(j.get("max_angle", self._max_angles[i]))))
                self._min_angles[i] = lo
                self._max_angles[i] = hi
                if "home_angle" in j:
                    self._home_angles[i] = max(lo, min(hi, float(j["home_angle"])))
                else:
                    self._home_angles[i] = max(lo, min(hi, self._home_angles[i]))
                if "inverted" in j:
                    new_inv = bool(j["inverted"])
                    if new_inv != self._inverted[i]:
                        self._inverted[i] = new_inv
                        inversion_changed = True
                # Clamp targets rather than snapping current angles directly to hardware
                self._targets[i] = max(lo, min(hi, self._targets[i]))
                if abs(self._targets[i] - self._angles[i]) > 0.05:
                    needs_move = True

            if self._state != "ESTOPPED":
                if inversion_changed:
                    self._write_all_servos()
                if needs_move and self._pwm_enabled:
                    self._state = "MOVING"

    def set_inversions(self, flags: list[bool]) -> None:
        if len(flags) != len(SERVO_CONFIGS):
            raise ValueError(f"Expected {len(SERVO_CONFIGS)} inversion flags")
        with self._lock:
            self._inverted = [bool(f) for f in flags]
            if self._state != "ESTOPPED":
                self._write_all_servos()

    def _set_joints_locked(self, angles: list[float], speed_dps: float) -> None:
        if self._state == "ESTOPPED":
            raise RuntimeError("Arm is ESTOPPED; send reset before moving")
        if not self._pwm_enabled:
            return
        if len(angles) != len(SERVO_CONFIGS):
            raise ValueError(f"Expected {len(SERVO_CONFIGS)} angles, got {len(angles)}")

        self._targets = [
            round(max(self._min_angles[i], min(self._max_angles[i], float(a))), 2)
            for i, a in enumerate(angles)
        ]
        self._speed_dps = round(
            max(MIN_SPEED_DPS, min(MAX_SPEED_DPS, float(speed_dps))), 2
        )
        self._state = "MOVING"

    def set_joints(self, angles: list[float], speed_dps: float) -> None:
        with self._lock:
            self._set_joints_locked(angles, speed_dps)

    def home(self) -> None:
        with self._lock:
            self._set_joints_locked(list(self._home_angles), DEFAULT_SPEED_DPS)

    def estop(self) -> None:
        with self._lock:
            self._targets = list(self._angles)
            self._state = "ESTOPPED"

    def reset(self) -> None:
        with self._lock:
            if self._state == "ESTOPPED":
                self._targets = list(self._angles)
                self._state = "READY"

    def get_telemetry(self, camera_available: bool) -> dict:
        with self._lock:
            angles = [round(a, 1) for a in self._angles]
            targets = [round(t, 1) for t in self._targets]
            speed_dps = self._speed_dps
            state = self._state
        return {
            "type": "telemetry",
            "angles": angles,
            "targets": targets,
            "speed_dps": speed_dps,
            "state": state,
            "camera_available": camera_available,
            "timestamp": time.time(),
        }

    async def _motion_loop(self) -> None:
        tick_interval = 1.0 / SERVO_UPDATE_HZ
        last_time = time.monotonic()
        while self._running:
            with self._lock:
                pwm_enabled = self._pwm_enabled
            if not pwm_enabled:
                await asyncio.sleep(0.2)
                last_time = time.monotonic()
                continue

            now = time.monotonic()
            dt = min(0.1, max(0.0, now - last_time))
            last_time = now

            with self._lock:
                if self._pwm_enabled and self._state != "ESTOPPED":
                    max_step = self._speed_dps * dt
                    any_moving = False
                    for i in range(len(self._angles)):
                        diff = self._targets[i] - self._angles[i]
                        if abs(diff) > 0.05:
                            any_moving = True
                            if abs(diff) <= max_step:
                                self._angles[i] = self._targets[i]
                            else:
                                self._angles[i] += max_step if diff > 0 else -max_step
                        else:
                            self._angles[i] = self._targets[i]

                    next_state: ArmState = "MOVING" if any_moving else "READY"
                    state_changed = next_state != self._state
                    self._state = next_state
                    if any_moving or state_changed:
                        self._write_all_servos()

            await asyncio.sleep(tick_interval)
