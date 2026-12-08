"""Hybrid driver: Arduino Mega (USB) for the 6 arm servos + Raspberry Pi (Wi-Fi/BT) for conveyor, gates & camera."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from app.config import JointConfig, settings
from app.drivers.base import ArmDriver, CameraStreamProvider
from app.drivers.pi_bluetooth import PiBluetoothDriver
from app.drivers.pi_edge import PiEdgeDriver
from app.drivers.serial_mega import SerialMegaDriver
from app.models import ArmTelemetry, DriverType

logger = logging.getLogger(__name__)


class HybridMegaPiDriver(ArmDriver):
    """Coordinates an Arduino Mega (6 arm servos) in tandem with a Raspberry Pi (conveyor, gates & camera)."""

    def __init__(
        self,
        *,
        driver_type: DriverType,
        mega_port: str,
        pi_url: str | None = None,
        pi_port: str | None = None,
        baudrate: int = settings.serial_baud,
        arm_driver: ArmDriver | None = None,
        pi_driver: ArmDriver | None = None,
    ) -> None:
        if driver_type not in ("mega_pi_wifi", "mega_pi_bt"):
            raise ValueError(f"Unsupported hybrid driver type: {driver_type}")
        if not mega_port:
            raise ValueError("Arduino Mega serial port is required for hybrid mode")

        if driver_type == "mega_pi_bt":
            if not pi_port:
                raise ValueError("Raspberry Pi Bluetooth COM port is required for 'mega_pi_bt'")
            if mega_port.strip().upper() == pi_port.strip().upper():
                raise ValueError("Arduino Mega and Raspberry Pi Bluetooth must use different COM ports")

        self.driver_type: DriverType = driver_type
        self._mega_port = mega_port
        self._pi_url = pi_url
        self._pi_port = pi_port

        self._arm: ArmDriver = (
            arm_driver
            if arm_driver is not None
            else SerialMegaDriver(port=mega_port, baudrate=baudrate)
        )
        if pi_driver is not None:
            self._pi: ArmDriver = pi_driver
        elif driver_type == "mega_pi_wifi":
            self._pi = PiEdgeDriver(pi_url=pi_url, arm_pwm_enabled=False)
        else:
            assert pi_port is not None
            self._pi = PiBluetoothDriver(port=pi_port, baudrate=baudrate, arm_pwm_enabled=False)

        cam = getattr(self._pi, "camera", None)
        self.camera: CameraStreamProvider | None = cam if isinstance(cam, CameraStreamProvider) else None

    async def connect(self) -> None:
        try:
            await self._arm.connect()
        except Exception as exc:
            raise RuntimeError(f"Arduino Mega ({self._mega_port}) connection failed: {exc}") from exc

        try:
            await self._pi.connect()
        except Exception as exc:
            await self._safe_disconnect(self._arm)
            target = self._pi_url if self.driver_type == "mega_pi_wifi" else self._pi_port
            raise RuntimeError(f"Raspberry Pi ({target}) connection failed: {exc}") from exc

        # Ensure the Raspberry Pi releases its 6 arm servo PWM outputs
        if hasattr(self._pi, "set_arm_pwm_enabled"):
            try:
                await self._pi.set_arm_pwm_enabled(False)  # type: ignore[attr-defined]
            except Exception as exc:
                logger.debug("Could not notify Pi to release arm PWM: %s", exc)

    async def _safe_disconnect(self, drv: ArmDriver) -> None:
        try:
            await drv.disconnect()
        except Exception as exc:
            logger.debug("Ignoring error disconnecting sub-driver %s: %s", drv.driver_type, exc)

    async def disconnect(self) -> None:
        await asyncio.gather(
            self._safe_disconnect(self._arm),
            self._safe_disconnect(self._pi),
        )

    async def set_joints(self, angles: list[float], speed_dps: float) -> None:
        await self._arm.set_joints(angles, speed_dps)

    async def home(self) -> None:
        await self._arm.home()

    async def sync_joint_config(self, joints: list[JointConfig]) -> None:
        await self._arm.sync_joint_config(joints)

    async def set_belt(self, running: bool, speed_hz: int, direction: int = 1) -> None:
        await self._pi.set_belt(running, speed_hz, direction)

    async def set_gate(self, color: str, angle: float) -> None:
        await self._pi.set_gate(color, angle)

    async def sync_gate_config(self, gates: dict[str, Any]) -> None:
        await self._pi.sync_gate_config(gates)

    async def sync_belt_invert(self, inverted: bool) -> None:
        await self._pi.sync_belt_invert(inverted)

    @property
    def supports_edge_automation(self) -> bool:
        return self._pi.supports_edge_automation

    @property
    def edge_dashboard_url(self) -> str | None:
        return self._pi.edge_dashboard_url

    def set_bottle_detected_callback(self, callback: Any) -> None:
        self._pi.set_bottle_detected_callback(callback)

    async def sync_edge_automation_config(self, cfg: dict[str, Any]) -> dict[str, Any] | None:
        return await self._pi.sync_edge_automation_config(cfg)

    async def start_edge_automation(self, mode: str) -> dict[str, Any]:
        return await self._pi.start_edge_automation(mode)

    async def stop_edge_automation(self) -> dict[str, Any] | None:
        return await self._pi.stop_edge_automation()

    async def reset_edge_automation_counts(self) -> dict[str, Any] | None:
        return await self._pi.reset_edge_automation_counts()

    async def get_edge_automation_state(self) -> dict[str, Any] | None:
        return await self._pi.get_edge_automation_state()

    async def estop(self) -> None:
        results = await asyncio.gather(
            self._arm.estop(),
            self._pi.estop(),
            return_exceptions=True,
        )
        for label, res in zip(("Arduino Mega", "Raspberry Pi"), results):
            if isinstance(res, Exception):
                logger.warning("E-Stop error on %s: %s", label, res)

    async def reset(self) -> None:
        await self._arm.reset()
        try:
            await self._pi.reset()
        except Exception as exc:
            logger.debug("Best-effort Pi reset skipped/failed: %s", exc)

    def _format_port_label(self, arm_port: str | None, pi_port: str | None) -> str:
        left = arm_port or self._mega_port
        right = pi_port or (self._pi_url or self._pi_port or "Pi")
        if right.startswith("http://"):
            right = right[7:]
        elif right.startswith("https://"):
            right = right[8:]
        return f"{left} + {right}"

    def get_telemetry(self) -> ArmTelemetry:
        arm_tel = self._arm.get_telemetry()
        pi_tel = self._pi.get_telemetry()
        pi_online = pi_tel.state != "DISCONNECTED"
        return ArmTelemetry(
            angles=arm_tel.angles,
            targets=arm_tel.targets,
            speed_dps=arm_tel.speed_dps,
            state=arm_tel.state,
            driver=self.driver_type,
            port=self._format_port_label(arm_tel.port, pi_tel.port),
            camera_available=bool(self.camera.is_available()) if self.camera is not None else False,
            aux_connected=pi_online,
            timestamp=time.time(),
        )
