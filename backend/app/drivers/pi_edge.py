import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx
import websockets
from websockets.asyncio.client import ClientConnection

from app.config import DEFAULT_JOINTS, settings
from app.drivers.base import ArmDriver, CameraStreamProvider, clamp_angles, clamp_speed
from app.models import ArmState, ArmTelemetry, DriverType

logger = logging.getLogger(__name__)


def normalize_pi_urls(raw_url: str) -> tuple[str, str]:
    """Normalize user input like '192.168.1.50:8001' or 'http://...' into (http_base, ws_url)."""
    cleaned = raw_url.strip().rstrip("/")
    if not cleaned:
        raise ValueError("Raspberry Pi URL cannot be empty")

    if cleaned.startswith("ws://"):
        http_base = "http://" + cleaned[5:]
    elif cleaned.startswith("wss://"):
        http_base = "https://" + cleaned[6:]
    elif cleaned.startswith("http://") or cleaned.startswith("https://"):
        http_base = cleaned
    else:
        http_base = f"http://{cleaned}"

    if http_base.endswith("/ws/arm"):
        http_base = http_base[:-7]

    ws_scheme = "wss://" if http_base.startswith("https://") else "ws://"
    host_part = http_base.split("://", 1)[1]
    ws_url = f"{ws_scheme}{host_part}/ws/arm"
    return http_base, ws_url


class PiCameraStreamProvider(CameraStreamProvider):
    """Shared fan-out hub for the Raspberry Pi edge node's live MJPEG stream.

    Maintains at most ONE upstream HTTP connection to the Pi regardless of how
    many browser views or automation loops subscribe, caches the latest JPEG
    frame for instant first-frame delivery, and keeps the upstream warm for a
    short grace period so switching views/modals is seamless.
    """

    def __init__(
        self,
        http_base: str | None = None,
        *,
        idle_grace_s: float = 3.0,
    ) -> None:
        self._http_base = http_base.rstrip("/") if http_base else None
        self._idle_grace_s = idle_grace_s
        self._available = False
        self._latest_frame: bytes | None = None
        self._latest_frame_ts: float = 0.0
        self._frame_seq: int = 0
        self._frame_event = asyncio.Event()
        self._active_viewers: int = 0
        self._upstream_task: asyncio.Task[None] | None = None
        self._idle_close_task: asyncio.Task[None] | None = None

    def set_available(self, available: bool) -> None:
        self._available = available
        if not available:
            self._latest_frame = None
            self._latest_frame_ts = 0.0
            self._notify_waiters()
            self._stop_upstream_now()

    def _notify_waiters(self) -> None:
        prev = self._frame_event
        self._frame_event = asyncio.Event()
        prev.set()

    def is_available(self) -> bool:
        return bool(self._http_base) and self._available

    def get_stream_url(self) -> str | None:
        if not self.is_available():
            return None
        return "/api/camera/stream"

    def get_latest_frame(self, max_age_s: float | None = None) -> bytes | None:
        if not self.is_available() or self._latest_frame is None:
            return None
        if max_age_s is not None and (time.monotonic() - self._latest_frame_ts) > max_age_s:
            return None
        return self._latest_frame

    def _cancel_idle_close(self) -> None:
        if self._idle_close_task is not None:
            self._idle_close_task.cancel()
            self._idle_close_task = None

    def _stop_upstream_now(self) -> None:
        self._cancel_idle_close()
        if self._upstream_task is not None:
            self._upstream_task.cancel()
            self._upstream_task = None

    async def close(self) -> None:
        self._cancel_idle_close()
        task = self._upstream_task
        self._upstream_task = None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        self._latest_frame = None
        self._available = False

    def _ensure_upstream_started(self) -> None:
        self._cancel_idle_close()
        if self._upstream_task is None or self._upstream_task.done():
            self._upstream_task = asyncio.create_task(self._upstream_reader_loop())

    def _schedule_idle_close(self) -> None:
        self._cancel_idle_close()

        async def _delayed_stop() -> None:
            try:
                await asyncio.sleep(self._idle_grace_s)
                if self._active_viewers == 0 and self._upstream_task is not None:
                    self._upstream_task.cancel()
                    self._upstream_task = None
            except asyncio.CancelledError:
                return

        self._idle_close_task = asyncio.create_task(_delayed_stop())

    async def _iter_upstream_bytes(self) -> AsyncIterator[bytes]:
        if not self._http_base:
            return
        upstream = f"{self._http_base}/camera/mjpeg"
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(connect=5.0, read=15.0, write=5.0, pool=5.0)
        ) as client:
            async with client.stream("GET", upstream) as response:
                response.raise_for_status()
                async for chunk in response.aiter_bytes(chunk_size=4096):
                    if chunk:
                        yield chunk

    async def _upstream_reader_loop(self) -> None:
        while self._available and (self._active_viewers > 0 or self._idle_close_task is not None):
            buf = b""
            try:
                async for chunk in self._iter_upstream_bytes():
                    buf += chunk
                    while True:
                        soi = buf.find(b"\xff\xd8")
                        if soi == -1:
                            buf = b""
                            break
                        eoi = buf.find(b"\xff\xd9", soi + 2)
                        if eoi == -1:
                            buf = buf[soi:]
                            break
                        self._latest_frame = buf[soi : eoi + 2]
                        self._latest_frame_ts = time.monotonic()
                        buf = buf[eoi + 2 :]
                        self._frame_seq += 1
                        self._notify_waiters()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("Upstream Pi MJPEG stream error (%s): %s", self._http_base, exc)
                if self._available and self._active_viewers > 0:
                    await asyncio.sleep(0.5)
                else:
                    break

    @staticmethod
    def _wrap_mjpeg_frame(frame: bytes) -> bytes:
        return (
            b"--frame\r\n"
            b"Content-Type: image/jpeg\r\n"
            + f"Content-Length: {len(frame)}\r\n\r\n".encode("ascii")
            + frame
            + b"\r\n"
        )

    async def stream_mjpeg(self) -> AsyncIterator[bytes]:
        if not self._http_base:
            raise RuntimeError("Raspberry Pi camera URL is not configured")

        self._active_viewers += 1
        self._ensure_upstream_started()
        # Replay cached frame immediately only if it is fresh; otherwise wait for next live frame
        has_fresh = (
            self._latest_frame is not None
            and (time.monotonic() - self._latest_frame_ts) <= 2.0
        )
        last_seq = -1 if has_fresh else self._frame_seq
        try:
            while self._available:
                if self._latest_frame is not None and self._frame_seq != last_seq:
                    last_seq = self._frame_seq
                    yield self._wrap_mjpeg_frame(self._latest_frame)
                    continue
                wait_event = self._frame_event
                try:
                    await asyncio.wait_for(wait_event.wait(), timeout=0.5)
                except TimeoutError:
                    pass
        except (asyncio.CancelledError, GeneratorExit):
            return
        finally:
            self._active_viewers = max(0, self._active_viewers - 1)
            if self._active_viewers == 0:
                self._schedule_idle_close()


class PiEdgeDriver(ArmDriver):
    """Networked Raspberry Pi 3B+ edge-node driver (WebSocket control + MJPEG camera)."""

    driver_type: DriverType = "pi_edge"

    def __init__(self, pi_url: str | None = None, *, arm_pwm_enabled: bool = True) -> None:
        raw = pi_url or settings.pi_edge_url
        if not raw:
            raise ValueError(
                "Raspberry Pi URL is required (e.g. 192.168.1.50:8001)"
            )
        self._http_base, self._ws_url = normalize_pi_urls(raw)
        self._arm_pwm_enabled = arm_pwm_enabled
        self.camera = PiCameraStreamProvider(self._http_base)

        home = [j.home_angle for j in DEFAULT_JOINTS]
        self._angles: list[float] = list(home)
        self._targets: list[float] = list(home)
        self._speed_dps: float = settings.default_speed_dps
        self._state: ArmState = "DISCONNECTED"
        self._ws: ClientConnection | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self._send_lock = asyncio.Lock()
        self._on_bottle_detected = None

    @property
    def supports_edge_automation(self) -> bool:
        return True

    @property
    def edge_dashboard_url(self) -> str | None:
        return f"{self._http_base}/"

    def set_bottle_detected_callback(self, callback: Any) -> None:
        self._on_bottle_detected = callback

    async def connect(self) -> None:
        if self._ws is not None and self._state != "DISCONNECTED":
            return
        await self.disconnect()
        try:
            self._ws = await websockets.connect(
                self._ws_url,
                open_timeout=5.0,
                ping_interval=5.0,
                ping_timeout=5.0,
            )
        except Exception as exc:
            self._state = "DISCONNECTED"
            self.camera.set_available(False)
            raise RuntimeError(f"Could not connect to Raspberry Pi at {self._ws_url}: {exc}") from exc

        self._state = "READY"
        self._reader_task = asyncio.create_task(self._read_loop())
        try:
            await self.set_arm_pwm_enabled(self._arm_pwm_enabled)
            if self._arm_pwm_enabled:
                await self.sync_joint_config(DEFAULT_JOINTS)
        except Exception:
            logger.debug("Could not sync initial arm PWM/joint config to Pi")

    async def disconnect(self) -> None:
        task = self._reader_task
        self._reader_task = None
        if task is not None and task is not asyncio.current_task():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        ws = self._ws
        self._ws = None
        if ws is not None:
            try:
                await ws.close()
            except Exception:
                pass
        self._state = "DISCONNECTED"
        await self.camera.close()

    async def _send_json(self, payload: dict[str, Any]) -> None:
        if self._ws is None or self._state == "DISCONNECTED":
            raise RuntimeError(f"Raspberry Pi ({self._http_base}) is disconnected; click Reconnect")
        async with self._send_lock:
            if self._ws is None:
                raise RuntimeError(f"Raspberry Pi ({self._http_base}) is disconnected; click Reconnect")
            try:
                await self._ws.send(json.dumps(payload))
            except Exception as exc:
                logger.warning("Failed sending command to Pi %s: %s", self._ws_url, exc)
                await self.disconnect()
                raise RuntimeError(
                    f"Lost connection to Raspberry Pi ({exc}); click Reconnect"
                ) from exc

    async def set_joints(self, angles: list[float], speed_dps: float) -> None:
        if self._state == "ESTOPPED":
            raise RuntimeError("Arm is ESTOPPED; send reset before moving")
        clamped = clamp_angles(angles)
        spd = clamp_speed(speed_dps)
        self._targets = clamped
        self._speed_dps = spd
        await self._send_json({"type": "set_joints", "angles": clamped, "speed_dps": spd})

    async def home(self) -> None:
        if self._state == "ESTOPPED":
            raise RuntimeError("Arm is ESTOPPED; send reset before homing")
        home_angles = [j.home_angle for j in DEFAULT_JOINTS]
        await self.set_joints(home_angles, settings.default_speed_dps)

    async def set_arm_pwm_enabled(self, enabled: bool) -> None:
        self._arm_pwm_enabled = bool(enabled)
        if self._ws is None or self._state == "DISCONNECTED":
            return
        await self._send_json({"type": "set_arm_pwm", "enabled": self._arm_pwm_enabled})

    async def sync_joint_config(self, joints: list) -> None:
        if self._ws is None or self._state == "DISCONNECTED":
            return
        await self._send_json(
            {"type": "set_joint_config", "joints": [j.model_dump() for j in joints]}
        )

    async def sync_gate_config(self, gates: dict[str, Any]) -> None:
        if self._ws is None or self._state == "DISCONNECTED":
            return
        serialized = {
            k: (v.model_dump() if hasattr(v, "model_dump") else v)
            for k, v in gates.items()
        }
        await self._send_json({"type": "set_gate_config", "gates": serialized})

    async def sync_belt_invert(self, inverted: bool) -> None:
        if self._ws is None or self._state == "DISCONNECTED":
            return
        await self._send_json({"type": "set_belt_invert", "inverted": bool(inverted)})

    async def _edge_http(
        self, method: str, path: str, payload: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        url = f"{self._http_base}{path}"
        async with httpx.AsyncClient(timeout=httpx.Timeout(connect=2.0, read=3.0, write=2.0, pool=2.0)) as client:
            resp = await client.request(method, url, json=payload)
            if resp.status_code >= 400:
                try:
                    detail = resp.json().get("detail", resp.text)
                except Exception:
                    detail = resp.text
                raise RuntimeError(f"Raspberry Pi error ({resp.status_code}): {detail}")
            return resp.json()

    async def sync_edge_automation_config(self, cfg: dict[str, Any]) -> dict[str, Any] | None:
        return await self._edge_http("PUT", "/automation/config", cfg)

    async def start_edge_automation(self, mode: str) -> dict[str, Any]:
        return await self._edge_http("POST", "/automation/start", {"mode": mode})

    async def stop_edge_automation(self) -> dict[str, Any] | None:
        return await self._edge_http("POST", "/automation/stop")

    async def reset_edge_automation_counts(self) -> dict[str, Any] | None:
        return await self._edge_http("POST", "/automation/reset-counts")

    async def get_edge_automation_state(self) -> dict[str, Any] | None:
        return await self._edge_http("GET", "/automation/state")

    async def estop(self) -> None:
        self._state = "ESTOPPED"
        self._targets = list(self._angles)
        await self._send_json({"type": "estop"})

    async def reset(self) -> None:
        await self._send_json({"type": "reset"})

    async def set_belt(self, running: bool, speed_hz: int, direction: int = 1) -> None:
        await self._send_json(
            {"type": "set_belt", "running": running, "speed_hz": speed_hz, "direction": direction}
        )

    async def set_gate(self, color: str, angle: float) -> None:
        await self._send_json({"type": "set_gate", "color": color, "angle": angle})

    def get_telemetry(self) -> ArmTelemetry:
        return ArmTelemetry(
            angles=[round(a, 1) for a in self._angles],
            targets=[round(t, 1) for t in self._targets],
            speed_dps=self._speed_dps,
            state=self._state,
            driver=self.driver_type,
            port=self._http_base,
            camera_available=self.camera.is_available(),
            timestamp=time.time(),
        )

    async def _read_loop(self) -> None:
        assert self._ws is not None
        try:
            async for raw_msg in self._ws:
                if not isinstance(raw_msg, str):
                    continue
                try:
                    data = json.loads(raw_msg)
                except json.JSONDecodeError:
                    continue

                if data.get("type") == "telemetry":
                    angles = data.get("angles")
                    targets = data.get("targets")
                    if isinstance(angles, list) and len(angles) == len(DEFAULT_JOINTS):
                        self._angles = [float(a) for a in angles]
                    if isinstance(targets, list) and len(targets) == len(DEFAULT_JOINTS):
                        self._targets = [float(t) for t in targets]
                    state_str = data.get("state")
                    if state_str in ("READY", "MOVING", "ESTOPPED"):
                        self._state = state_str
                    self.camera.set_available(bool(data.get("camera_available", False)))
                elif data.get("type") == "bottle_detected":
                    color = data.get("color")
                    if color in ("red", "blue", "yellow") and self._on_bottle_detected is not None:
                        asyncio.create_task(self._on_bottle_detected(color))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Raspberry Pi WebSocket disconnected (%s): %s", self._ws_url, exc)
        finally:
            self._state = "DISCONNECTED"
            self.camera.set_available(False)
            ws = self._ws
            self._ws = None
            if ws is not None:
                try:
                    await ws.close()
                except Exception:
                    pass
