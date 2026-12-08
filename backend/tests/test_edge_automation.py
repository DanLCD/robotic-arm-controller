"""Tests for Raspberry Pi autonomous edge automation, belt_invert, and PC delegation."""

from __future__ import annotations

import asyncio
import importlib.util
import sys
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from app.automation.config_store import AutomationConfig, GateTimingConfig
from app.automation.engine import AutomationEngine
from app.drivers.mock_driver import MockArmDriver

PI_DIR = Path(__file__).resolve().parents[2] / "drivers" / "raspberry_pi"


def _make_bottle_bgr(bgr: tuple[int, int, int]) -> np.ndarray:
    frame = np.full((240, 320, 3), (20, 20, 20), dtype=np.uint8)
    cv2.rectangle(frame, (110, 60), (210, 180), bgr, -1)
    return frame


def _load_pi_modules():
    """Import drivers/raspberry_pi modules in isolation."""
    inserted = False
    if str(PI_DIR) not in sys.path:
        sys.path.insert(0, str(PI_DIR))
        inserted = True
    try:
        loaded = {}
        for name in ("config", "color_detector", "conveyor_controller", "edge_automation"):
            spec = importlib.util.spec_from_file_location(name, PI_DIR / f"{name}.py")
            assert spec is not None and spec.loader is not None
            mod = importlib.util.module_from_spec(spec)
            sys.modules[name] = mod
            spec.loader.exec_module(mod)
            loaded[name] = mod
        return loaded
    finally:
        if inserted:
            sys.path.remove(str(PI_DIR))


def test_pi_conveyor_belt_invert_flips_dir_pin(tmp_path: Path) -> None:
    mods = _load_pi_modules()
    conveyor_mod = mods["conveyor_controller"]
    cfg_mod = mods["config"]

    writes: list[tuple[int, int]] = []

    class FakePigpio:
        def write(self, gpio: int, level: int) -> None:
            writes.append((gpio, level))

        def set_PWM_frequency(self, _gpio: int, _hz: int) -> None:
            pass

        def set_PWM_dutycycle(self, _gpio: int, _dc: int) -> None:
            pass

        def set_servo_pulsewidth(self, _gpio: int, _pw: int) -> None:
            pass

    defaults_file = tmp_path / "pi_gate_defaults.json"
    conv = conveyor_mod.PiConveyorController(defaults_path=defaults_file)
    conv._pi = FakePigpio()

    # Normal polarity: Forward (direction=1) -> DIR=0
    conv.set_belt(True, 800, 1)
    dir_writes = [lvl for gpio, lvl in writes if gpio == cfg_mod.TB6600_DIR_GPIO]
    assert dir_writes[-1] == 0

    # Inverted polarity: Forward (direction=1) -> DIR=1, persisted to disk
    conv.set_belt_invert(True)
    dir_writes = [lvl for gpio, lvl in writes if gpio == cfg_mod.TB6600_DIR_GPIO]
    assert dir_writes[-1] == 1

    # Reload from disk confirms persistence
    conv2 = conveyor_mod.PiConveyorController(defaults_path=defaults_file)
    assert conv2.belt_invert is True


def test_pi_edge_automation_autonomous_sorting_and_detect_only(tmp_path: Path) -> None:
    mods = _load_pi_modules()
    conveyor_mod = mods["conveyor_controller"]
    edge_mod = mods["edge_automation"]

    class FakePiCamera:
        def __init__(self) -> None:
            self.is_available = True
            self._bgr: np.ndarray | None = None
            self._seq = 0

        def push(self, bgr: np.ndarray) -> None:
            self._bgr = bgr
            self._seq += 1

        def get_latest_bgr(self):
            return self._bgr, self._seq

        def get_latest_frame(self):
            return None

    async def _run() -> None:
        cam = FakePiCamera()
        conv = conveyor_mod.PiConveyorController(defaults_path=tmp_path / "gates.json")
        events: list[tuple[str, float]] = []

        async def on_detect(color: str, area_pct: float) -> None:
            events.append((color, area_pct))

        auto = edge_mod.PiEdgeAutomation(
            camera=cam,
            conveyor=conv,
            config_path=tmp_path / "pi_auto.json",
            on_bottle_detected=on_detect,
        )
        auto.update_config(
            {
                "auto_start_on_boot": True,
                "confirm_frames": 2,
                "gates": {
                    "red": {"travel_delay_s": 0.02, "hold_duration_s": 0.08, "closed_angle": 0.0, "open_angle": 70.0},
                },
            }
        )
        assert auto.config["auto_start_on_boot"] is True

        # Autonomous sorting mode (no PC required)
        await auto.start("sorting")
        assert conv.belt_running is True

        red_frame = _make_bottle_bgr((20, 20, 230))
        cam.push(red_frame)
        await asyncio.sleep(0.16)
        cam.push(red_frame)
        await asyncio.sleep(0.28)

        assert auto.counts["red"] == 1
        assert conv.gates["red"] == 0.0  # returned to closed after hold
        assert len(events) == 1 and events[0][0] == "red"
        await auto.stop()
        assert conv.belt_running is False

        # Detect-only mode (for Arm Pick): fires event without actuating gates
        events.clear()
        await auto.start("detect_only")
        blue_frame = _make_bottle_bgr((230, 60, 20))
        cam.push(blue_frame)
        await asyncio.sleep(0.16)
        cam.push(blue_frame)
        await asyncio.sleep(0.20)
        assert len(events) == 1 and events[0][0] == "blue"
        assert auto.counts["blue"] == 0  # sorting gate not run in detect_only
        await auto.stop()

    asyncio.run(_run())


def test_pc_automation_engine_delegates_to_pi_in_sorting_and_arm_pick() -> None:
    class FakeEdgeDriver(MockArmDriver):
        def __init__(self) -> None:
            super().__init__()
            self.synced_cfgs: list[dict[str, Any]] = []
            self.started_modes: list[str] = []
            self.stopped_count = 0
            self.cb = None

        @property
        def supports_edge_automation(self) -> bool:
            return True

        @property
        def edge_dashboard_url(self) -> str | None:
            return "http://192.168.1.50:8001/"

        def set_bottle_detected_callback(self, callback: Any) -> None:
            self.cb = callback

        async def sync_edge_automation_config(self, cfg: dict[str, Any]) -> dict[str, Any] | None:
            self.synced_cfgs.append(cfg)
            return {"ok": True}

        async def start_edge_automation(self, mode: str) -> dict[str, Any]:
            self.started_modes.append(mode)
            return {"running": True, "phase": f"Running ({mode})"}

        async def stop_edge_automation(self) -> dict[str, Any] | None:
            self.stopped_count += 1
            return {"running": False}

        async def get_edge_automation_state(self) -> dict[str, Any] | None:
            return {
                "running": True,
                "phase": "Scanning (Pi)",
                "counts": {"red": 3, "blue": 1, "yellow": 0},
                "belt_running": True,
                "gates": {"red": 0.0, "blue": 0.0, "yellow": 0.0},
            }

    async def _run() -> None:
        drv = FakeEdgeDriver()
        await drv.connect()

        # 1. Sorting mode on Pi: no PC _vision_task started, counts polled from Pi
        cfg = AutomationConfig(
            mode="sorting",
            run_on_pi=True,
            auto_start_on_pi_boot=True,
            belt_invert=True,
            gates={
                "red": GateTimingConfig(travel_delay_s=0.1, hold_duration_s=0.1),
                "blue": GateTimingConfig(travel_delay_s=0.1, hold_duration_s=0.1),
                "yellow": GateTimingConfig(travel_delay_s=0.1, hold_duration_s=0.1),
            },
        )
        engine = AutomationEngine(get_driver=lambda: drv, get_camera=lambda: None, config=cfg)
        await engine.start()
        assert drv.started_modes == ["sorting"]
        assert drv.synced_cfgs[-1]["auto_start_on_boot"] is True
        assert drv.synced_cfgs[-1]["belt_invert"] is True
        assert engine._vision_task is None
        await asyncio.sleep(0.08)
        state = engine.get_state()
        assert state["counts"]["red"] == 3
        assert state["edge_supported"] is True
        assert state["edge_dashboard_url"] == "http://192.168.1.50:8001/"
        await engine.stop()
        assert drv.stopped_count == 1

        # 2. Arm Pick mode with Pi classification: starts detect_only & registers callback
        engine.config = engine.config.model_copy(update={"mode": "arm_pick", "pick_align_delay_s": 0.0})
        await engine.start()
        assert drv.started_modes[-1] == "detect_only"
        assert drv.cb is not None
        assert engine._vision_task is None
        await engine.stop()
        assert drv.cb is None

    asyncio.run(_run())
