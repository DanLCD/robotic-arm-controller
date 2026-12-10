"""Tests for HybridMegaPiDriver, Mega joint config sync, and Pi arm PWM release."""

from __future__ import annotations

import asyncio
import importlib.util
import sys
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from app.automation.config_store import AutomationConfig, GateTimingConfig
from app.automation.engine import AutomationEngine
from app.config import DEFAULT_JOINTS, factory_joints
from app.drivers.base import ArmDriver, CameraStreamProvider
from app.drivers.hybrid_mega_pi import HybridMegaPiDriver
from app.drivers.serial_mega import SerialMegaDriver
from app.models import ArmState, ArmTelemetry, DriverType


class FakeCamera(CameraStreamProvider):
    def __init__(self, available: bool = True) -> None:
        self._available = available

    def is_available(self) -> bool:
        return self._available

    def get_stream_url(self) -> str | None:
        return "/api/camera/stream" if self._available else None

    async def stream_mjpeg(self) -> AsyncIterator[bytes]:
        while True:
            await asyncio.sleep(0.1)
            if False:  # pragma: no cover
                yield b""


class FakeSubDriver(ArmDriver):
    """In-memory stand-in for either SerialMegaDriver or PiEdgeDriver/PiBluetoothDriver."""

    def __init__(
        self,
        driver_type: DriverType,
        port: str,
        *,
        fail_connect: bool = False,
        fail_estop: bool = False,
        with_camera: bool = False,
    ) -> None:
        self.driver_type = driver_type
        self._port = port
        self._fail_connect = fail_connect
        self._fail_estop = fail_estop
        self.state: ArmState = "DISCONNECTED"
        self.angles: list[float] = [j.home_angle for j in DEFAULT_JOINTS]
        self.targets: list[float] = list(self.angles)
        self.speed_dps: float = 45.0
        self.connected = False
        self.disconnected_count = 0
        self.arm_pwm_history: list[bool] = []
        self.joint_calls: list[tuple[list[float], float]] = []
        self.home_calls = 0
        self.estop_calls = 0
        self.reset_calls = 0
        self.belt_calls: list[tuple[bool, int, int]] = []
        self.gate_calls: list[tuple[str, float]] = []
        self.joint_config_syncs: int = 0
        self.gate_config_syncs: int = 0
        if with_camera:
            self.camera = FakeCamera(available=True)

    async def connect(self) -> None:
        if self._fail_connect:
            raise RuntimeError(f"Simulated connect failure on {self._port}")
        self.connected = True
        self.state = "READY"

    async def disconnect(self) -> None:
        self.connected = False
        self.state = "DISCONNECTED"
        self.disconnected_count += 1

    async def set_arm_pwm_enabled(self, enabled: bool) -> None:
        self.arm_pwm_history.append(enabled)

    async def set_joints(self, angles: list[float], speed_dps: float) -> None:
        self.angles = list(angles)
        self.targets = list(angles)
        self.speed_dps = speed_dps
        self.joint_calls.append((list(angles), speed_dps))

    async def home(self) -> None:
        self.home_calls += 1
        self.angles = [j.home_angle for j in DEFAULT_JOINTS]
        self.targets = list(self.angles)

    async def estop(self) -> None:
        self.estop_calls += 1
        self.state = "ESTOPPED"
        if self._fail_estop:
            raise RuntimeError(f"Simulated estop failure on {self._port}")

    async def reset(self) -> None:
        self.reset_calls += 1
        self.state = "READY"

    async def set_belt(self, running: bool, speed_hz: int, direction: int = 1) -> None:
        self.belt_calls.append((running, speed_hz, direction))

    async def set_gate(self, color: str, angle: float) -> None:
        self.gate_calls.append((color, angle))

    async def sync_joint_config(self, joints: list) -> None:
        self.joint_config_syncs += 1

    async def sync_gate_config(self, gates: dict[str, Any]) -> None:
        self.gate_config_syncs += 1

    def get_telemetry(self) -> ArmTelemetry:
        return ArmTelemetry(
            angles=list(self.angles),
            targets=list(self.targets),
            speed_dps=self.speed_dps,
            state=self.state,
            driver=self.driver_type,
            port=self._port,
            camera_available=hasattr(self, "camera") and self.camera.is_available(),
            timestamp=time.time(),
        )


def test_hybrid_routes_arm_to_mega_and_peripherals_to_pi() -> None:
    async def _run() -> None:
        mega = FakeSubDriver("serial", "COM3")
        pi = FakeSubDriver("pi_edge", "http://192.168.1.50:8001", with_camera=True)
        driver = HybridMegaPiDriver(
            driver_type="mega_pi_wifi",
            mega_port="COM3",
            pi_url="192.168.1.50:8001",
            arm_driver=mega,
            pi_driver=pi,
        )

        await driver.connect()
        assert mega.connected is True
        assert pi.connected is True
        assert pi.arm_pwm_history == [False]

        # Arm commands go ONLY to Mega
        await driver.set_joints([100.0, 90.0, 120.0, 45.0, 90.0, 80.0], 60.0)
        await driver.home()
        await driver.sync_joint_config(factory_joints())
        assert len(mega.joint_calls) == 1
        assert mega.home_calls == 1
        assert mega.joint_config_syncs == 1
        assert pi.joint_calls == []
        assert pi.home_calls == 0
        assert pi.joint_config_syncs == 0

        # Conveyor & gate commands go ONLY to Pi
        await driver.set_belt(True, 900, 1)
        await driver.set_gate("red", 65.0)
        await driver.sync_gate_config({"red": {"closed_angle": 5.0}})
        assert pi.belt_calls == [(True, 900, 1)]
        assert pi.gate_calls == [("red", 65.0)]
        assert pi.gate_config_syncs == 1
        assert mega.belt_calls == []
        assert mega.gate_calls == []

        # Telemetry merges Mega arm state + Pi camera/aux status
        tel = driver.get_telemetry()
        assert tel.driver == "mega_pi_wifi"
        assert tel.port == "COM3 + 192.168.1.50:8001"
        assert tel.camera_available is True
        assert tel.aux_connected is True
        assert driver.camera is pi.camera

        # Simulated Pi disconnect sets aux_connected=False while Mega remains READY
        pi.state = "DISCONNECTED"
        tel2 = driver.get_telemetry()
        assert tel2.state == "READY"
        assert tel2.aux_connected is False

        await driver.disconnect()
        assert mega.connected is False
        assert pi.connected is False

    asyncio.run(_run())


def test_hybrid_connect_rolls_back_mega_if_pi_fails() -> None:
    async def _run() -> None:
        mega = FakeSubDriver("serial", "COM3")
        pi = FakeSubDriver("pi_edge", "http://192.168.1.50:8001", fail_connect=True)
        driver = HybridMegaPiDriver(
            driver_type="mega_pi_wifi",
            mega_port="COM3",
            pi_url="192.168.1.50:8001",
            arm_driver=mega,
            pi_driver=pi,
        )

        with pytest.raises(RuntimeError, match="Raspberry Pi"):
            await driver.connect()

        assert mega.connected is False
        assert mega.disconnected_count == 1

    asyncio.run(_run())


def test_hybrid_bt_rejects_same_com_port() -> None:
    with pytest.raises(ValueError, match="different COM ports"):
        HybridMegaPiDriver(
            driver_type="mega_pi_bt",
            mega_port="COM4",
            pi_port="com4",
        )


def test_hybrid_estop_stops_both_even_if_one_raises() -> None:
    async def _run() -> None:
        mega = FakeSubDriver("serial", "COM3", fail_estop=True)
        pi = FakeSubDriver("pi_bluetooth", "BT:COM5", with_camera=True)
        driver = HybridMegaPiDriver(
            driver_type="mega_pi_bt",
            mega_port="COM3",
            pi_port="COM5",
            arm_driver=mega,
            pi_driver=pi,
        )

        await driver.connect()
        with pytest.raises(RuntimeError, match="Arduino Mega"):
            await driver.estop()

        assert mega.estop_calls == 1
        assert pi.estop_calls == 1
        assert mega.state == "ESTOPPED"
        assert pi.state == "ESTOPPED"

        await driver.reset()
        assert mega.reset_calls == 1
        assert pi.reset_calls == 1

    asyncio.run(_run())


def test_hybrid_telemetry_reports_estopped_if_only_pi_is_estopped() -> None:
    async def _run() -> None:
        mega = FakeSubDriver("serial", "COM3")
        pi = FakeSubDriver("pi_edge", "192.168.1.50:8001", with_camera=True)
        driver = HybridMegaPiDriver(
            driver_type="mega_pi_wifi",
            mega_port="COM3",
            pi_url="http://192.168.1.50:8001",
            arm_driver=mega,
            pi_driver=pi,
        )

        await driver.connect()
        pi.state = "ESTOPPED"
        tel = driver.get_telemetry()
        assert tel.state == "ESTOPPED"

    asyncio.run(_run())


def test_serial_mega_sync_joint_config_encodes_limits_and_inversions() -> None:
    async def _run() -> None:
        sent: list[bytes] = []

        class RecordingSerial:
            is_open = True

            def write(self, data: bytes) -> int:
                sent.append(data)
                return len(data)

            def close(self) -> None:
                self.is_open = False

        drv = SerialMegaDriver(port="COM99")
        drv._serial = RecordingSerial()  # type: ignore[assignment]
        drv._running = True
        drv._state = "READY"

        joints = factory_joints()
        await drv.sync_joint_config(joints)

        assert sent == [
            b"<L:0.0,180.0,0.0,180.0,0.0,180.0,0.0,180.0,0.0,180.0,75.0,180.0>\n",
            b"<I:0,1,1,1,0,0>\n",
        ]

    asyncio.run(_run())


def test_automation_engine_works_with_hybrid_driver() -> None:
    async def _run() -> None:
        mega = FakeSubDriver("serial", "COM3")
        pi = FakeSubDriver("pi_edge", "http://192.168.1.50:8001", with_camera=True)
        driver = HybridMegaPiDriver(
            driver_type="mega_pi_wifi",
            mega_port="COM3",
            pi_url="192.168.1.50:8001",
            arm_driver=mega,
            pi_driver=pi,
        )
        await driver.connect()

        cfg = AutomationConfig(
            mode="sorting",
            gates={
                "red": GateTimingConfig(travel_delay_s=0.01, hold_duration_s=0.05, closed_angle=0.0, open_angle=65.0),
                "blue": GateTimingConfig(travel_delay_s=0.01, hold_duration_s=0.05),
                "yellow": GateTimingConfig(travel_delay_s=0.01, hold_duration_s=0.05),
            },
        )
        engine = AutomationEngine(
            get_driver=lambda: driver,
            get_camera=lambda: driver.camera,
            config=cfg,
        )
        await engine.start()
        assert pi.belt_calls[-1][0] is True

        await engine.handle_detected_bottle("red")
        await asyncio.sleep(0.12)
        assert ("red", 65.0) in pi.gate_calls
        assert ("red", 0.0) in pi.gate_calls
        assert engine.counts["red"] == 1
        assert mega.joint_calls == []

        await engine.stop()
        await driver.disconnect()

    asyncio.run(_run())


def test_pi_servo_controller_disabled_and_runtime_release() -> None:
    pi_dir = Path(__file__).resolve().parents[2] / "drivers" / "raspberry_pi"
    sys.path.insert(0, str(pi_dir))
    try:
        spec = importlib.util.spec_from_file_location("pi_servo_mod", pi_dir / "servo_controller.py")
        assert spec is not None and spec.loader is not None
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        # Boot-disabled mode never starts loop or claims pigpio
        ctrl_off = mod.PiServoController(enabled=False)
        asyncio.run(ctrl_off.start())
        assert ctrl_off.pwm_enabled is False
        assert ctrl_off.hardware_mode == "disabled (external Mega)"
        assert ctrl_off._loop_task is None
        ctrl_off.set_pwm_enabled(True)
        assert ctrl_off.pwm_enabled is False  # stays locked off when boot-disabled

        # Runtime release zeroes all 6 arm servo GPIOs
        pulses: list[tuple[int, int]] = []

        class FakePigpio:
            def set_servo_pulsewidth(self, gpio: int, pulse: int) -> None:
                pulses.append((gpio, pulse))

        ctrl_on = mod.PiServoController(enabled=True)
        ctrl_on._pi = FakePigpio()
        ctrl_on.set_pwm_enabled(False)
        assert ctrl_on.pwm_enabled is False
        assert len(pulses) == 6
        assert all(p == 0 for _, p in pulses)

        pulses.clear()
        ctrl_on._write_all_servos()
        assert pulses == []  # no pulses written while disabled
    finally:
        sys.path.remove(str(pi_dir))
