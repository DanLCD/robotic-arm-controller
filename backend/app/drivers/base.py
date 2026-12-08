from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from typing import Any
from app.config import DEFAULT_JOINTS, JointConfig, settings
from app.models import ArmTelemetry, DriverType


def clamp_angles(
    angles: list[float],
    joints: list[JointConfig] = DEFAULT_JOINTS,
) -> list[float]:
    """Clamp each joint angle to its configured mechanical [min_angle, max_angle] range."""
    if len(angles) != len(joints):
        raise ValueError(f"Expected {len(joints)} joint angles, got {len(angles)}")
    return [
        round(max(j.min_angle, min(j.max_angle, float(a))), 2)
        for a, j in zip(angles, joints)
    ]


def clamp_speed(speed_dps: float) -> float:
    """Clamp motion speed to configured safe bounds."""
    return round(max(settings.min_speed_dps, min(settings.max_speed_dps, float(speed_dps))), 2)


class ArmDriver(ABC):
    """Abstract interface for robotic arm hardware/edge drivers."""

    driver_type: DriverType

    @abstractmethod
    async def connect(self) -> None:
        """Establish connection to the arm controller."""

    @abstractmethod
    async def disconnect(self) -> None:
        """Close connection and clean up background tasks."""

    @abstractmethod
    async def set_joints(self, angles: list[float], speed_dps: float) -> None:
        """Command the arm to move to target joint angles (degrees) at speed_dps."""

    @abstractmethod
    async def home(self) -> None:
        """Move all joints to their configured home pose."""

    @abstractmethod
    async def estop(self) -> None:
        """Trigger immediate emergency stop."""

    @abstractmethod
    async def reset(self) -> None:
        """Clear emergency stop state and return to READY."""

    @abstractmethod
    def get_telemetry(self) -> ArmTelemetry:
        """Return the latest telemetry snapshot."""

    async def set_belt(self, running: bool, speed_hz: int, direction: int = 1) -> None:
        """Optional conveyor belt TB6600 stepper control (supported by Pi & Mock drivers)."""
        raise NotImplementedError(f"Driver '{self.driver_type}' does not support conveyor belt control")

    async def set_gate(self, color: str, angle: float) -> None:
        """Optional sorting diverter servo control (supported by Pi & Mock drivers)."""
        raise NotImplementedError(f"Driver '{self.driver_type}' does not support sorting gates")

    async def sync_joint_config(self, joints: list[JointConfig]) -> None:
        """Optional hook to push updated joint limits & inversion flags to edge hardware."""
        return None

    async def sync_gate_config(self, gates: dict[str, Any]) -> None:
        """Optional hook to persist gate closed_angle defaults on edge hardware."""
        return None

    async def sync_belt_invert(self, inverted: bool) -> None:
        """Optional hook to persist conveyor belt direction inversion on edge hardware."""
        return None

    @property
    def supports_edge_automation(self) -> bool:
        """Return True if this driver can run autonomous sorting/classification on the Pi."""
        return False

    @property
    def edge_dashboard_url(self) -> str | None:
        """Return the standalone Pi web dashboard URL if available."""
        return None

    def set_bottle_detected_callback(self, callback: Any) -> None:
        """Register an async callback(color) invoked when edge vision confirms a bottle."""
        return None

    async def sync_edge_automation_config(self, cfg: dict[str, Any]) -> dict[str, Any] | None:
        return None

    async def start_edge_automation(self, mode: str) -> dict[str, Any]:
        raise NotImplementedError(f"Driver '{self.driver_type}' does not support on-Pi automation")

    async def stop_edge_automation(self) -> dict[str, Any] | None:
        return None

    async def reset_edge_automation_counts(self) -> dict[str, Any] | None:
        return None

    async def get_edge_automation_state(self) -> dict[str, Any] | None:
        return None


class CameraStreamProvider(ABC):
    """Abstract interface for future Raspberry Pi camera video streaming."""

    @abstractmethod
    def is_available(self) -> bool:
        """Return True when a live camera stream is reachable."""

    @abstractmethod
    def get_stream_url(self) -> str | None:
        """Return the upstream MJPEG/WebRTC stream URL if available."""

    def get_latest_frame(self, max_age_s: float | None = None) -> bytes | None:
        """Optional instant access to the most recently cached JPEG frame."""
        return None

    @abstractmethod
    async def stream_mjpeg(self) -> AsyncIterator[bytes]:
        """Yield multipart MJPEG frames for HTTP streaming."""
