"""Hybrid driver: Arduino Mega (USB) for ALL actuators + Raspberry Pi (Wi-Fi/BT) for camera only."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

import httpx

from app.config import JointConfig, settings
from app.drivers.base import ArmDriver, CameraStreamProvider
from app.drivers.pi_bluetooth import PiBluetoothDriver
from app.drivers.pi_edge import PiCameraStreamProvider, normalize_pi_urls
from app.drivers.serial_mega import SerialMegaDriver
from app.models import ArmState, ArmTelemetry, DriverType

logger = logging.getLogger(__name__)


class PiCameraOnlyLink:
    """Minimal HTTP-only camera link to a Raspberry Pi (no WebSocket, no actuator traffic)."""

    driver_type: DriverType = "pi_edge"

    def __init__(self, pi_url: str | None = None, *, poll_interval_s: float = 3.0) -> None:
        raw = pi_url or settings.pi_edge_url
        if not raw:
            raise ValueError("Raspberry Pi URL is required (e.g. 192.168.1.50:8001)")
        self._http_base, _ = normalize_pi_urls(raw)
        self._poll_interval_s = poll_interval_s
        self.camera = PiCameraStreamProvider(self._http_base)
        self._online: bool = False
        self._poll_task: asyncio.Task[None] | None = None

    async def _check_health(self) -> bool:
        url = f"{self._http_base}/health"
        async with httpx.AsyncClient(timeout=httpx.Timeout(connect=2.5, read=2.5, write=2.0, pool=2.0)) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            data = resp.json()
            cam_ok = bool(data.get("camera_available", False))
            self._online = True
            self.camera.set_available(cam_ok)
            return cam_ok

    async def connect(self) -> None:
        try:
            await self._check_health()
        except Exception as exc:
            self._online = False
            self.camera.set_available(False)
            raise RuntimeError(f"Could not reach Raspberry Pi at {self._http_base}: {exc}") from exc
        if self._poll_task is None or self._poll_task.done():
            self._poll_task = asyncio.create_task(self._health_loop())

    async def disconnect(self) -> None:
        task = self._poll_task
        self._poll_task = None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        self._online = False
        await self.camera.close()

    async def _health_loop(self) -> None:
        while True:
            await asyncio.sleep(self._poll_interval_s)
            try:
                await self._check_health()
            except asyncio.CancelledError:
                raise
            except Exception:
                self._online = False
                self.camera.set_available(False)

    def get_telemetry(self) -> ArmTelemetry:
        state: ArmState = "READY" if self._online else "DISCONNECTED"
        return ArmTelemetry(
            angles=[0.0] * 6,
            targets=[0.0] * 6,
            speed_dps=settings.default_speed_dps,
            state=state,
            driver="pi_edge",
            port=self._http_base,
            camera_available=self.camera.is_available(),
            timestamp=time.time(),
        )


class HybridMegaPiDriver(ArmDriver):
    """Arduino Mega (USB) drives ALL actuators (arm + belt + gates); Raspberry Pi provides camera only."""

    def __init__(
        self,
        *,
        driver_type: DriverType,
        mega_port: str,
        pi_url: str | None = None,
        pi_port: str | None = None,
        baudrate: int = settings.serial_baud,
        arm_driver: ArmDriver | None = None,
        pi_driver: Any | None = None,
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
            self._pi: Any = pi_driver
        elif driver_type == "mega_pi_wifi":
            self._pi = PiCameraOnlyLink(pi_url=pi_url)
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

        if hasattr(self._pi, "set_arm_pwm_enabled"):
            try:
                await self._pi.set_arm_pwm_enabled(False)
            except Exception as exc:
                logger.debug("Could not notify Pi to release arm PWM: %s", exc)

    async def _safe_disconnect(self, drv: Any) -> None:
        try:
            await drv.disconnect()
        except Exception as exc:
            logger.debug("Ignoring error disconnecting sub-driver: %s", exc)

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
        await self._arm.set_belt(running, speed_hz, direction)

    async def set_gate(self, color: str, angle: float) -> None:
        await self._arm.set_gate(color, angle)

    async def sync_gate_config(self, gates: dict[str, Any]) -> None:
        await self._arm.sync_gate_config(gates)

    async def estop(self) -> None:
        await self._arm.estop()

    async def reset(self) -> None:
        await self._arm.reset()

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
