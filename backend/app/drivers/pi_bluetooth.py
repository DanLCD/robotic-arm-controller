import asyncio
import base64
import logging
import time
from collections.abc import AsyncIterator
from typing import Any

import serial

from app.config import DEFAULT_JOINTS, JointConfig, settings
from app.drivers.base import ArmDriver, CameraStreamProvider, clamp_angles, clamp_speed
from app.drivers.serial_mega import encode_move_frame
from app.models import ArmState, ArmTelemetry, DriverType

logger = logging.getLogger(__name__)

BT_HEARTBEAT_INTERVAL_SEC = 2.0  # Send <P> every 2s to keep link awake & feed Pi watchdog
BT_RX_WATCHDOG_SEC = 6.0         # Mark link DISCONNECTED if no frames arrive for 6s


def parse_bt_frame(raw_frame: str) -> tuple[str, Any]:
    """Parse a Bluetooth SPP '<...>' frame from the Raspberry Pi edge node.

    Supports:
      <TEL:a0,a1,a2,a3,a4,a5,STATE,CAM_BOOL>
      <IMG:<base64_jpeg>>
      <OK:...> / <ERR:...> / <PONG>
    """
    frame = raw_frame.strip()
    if frame.startswith("<") and frame.endswith(">"):
        frame = frame[1:-1]

    if frame == "PONG":
        return ("PONG", None)
    if frame.startswith("OK:"):
        return ("OK", frame[3:])
    if frame.startswith("ERR:"):
        return ("ERR", frame[4:])
    if frame.startswith("IMG:"):
        try:
            jpeg_bytes = base64.b64decode(frame[4:], validate=True)
            return ("IMG", jpeg_bytes)
        except Exception:
            return ("ERR", "BAD_IMG_BASE64")
    if frame.startswith("TEL:"):
        parts = frame[4:].split(",")
        expected_joints = len(DEFAULT_JOINTS)
        if len(parts) not in (expected_joints + 1, expected_joints + 2):
            return ("ERR", f"MALFORMED_TEL:{frame}")
        try:
            angles = [float(p) for p in parts[:expected_joints]]
        except ValueError:
            return ("ERR", f"NON_NUMERIC_TEL:{frame}")
        state_str = parts[expected_joints].strip()
        if state_str not in ("READY", "MOVING", "ESTOPPED"):
            state_str = "READY"
        cam_available = (
            parts[expected_joints + 1].strip() == "1"
            if len(parts) == expected_joints + 2
            else False
        )
        return ("TEL", (angles, state_str, cam_available))
    return ("UNKNOWN", frame)


class PiBluetoothCameraProvider(CameraStreamProvider):
    """Serves live MJPEG frames decoded from Raspberry Pi Bluetooth SPP <IMG:...> packets.

    Automatically sends <C:1> when a viewer opens the camera stream and <C:0> when
    all viewers close, keeping Bluetooth bandwidth low and stable during normal control.
    """

    def __init__(self, on_stream_toggle=None, *, idle_grace_s: float = 3.0) -> None:
        self._available = False
        self._latest_frame: bytes | None = None
        self._latest_frame_ts: float = 0.0
        self._frame_seq = 0
        self._frame_event = asyncio.Event()
        self._active_viewers = 0
        self._on_stream_toggle = on_stream_toggle
        self._idle_grace_s = idle_grace_s
        self._stream_active = False
        self._idle_stop_task: asyncio.Task[None] | None = None

    def _cancel_idle_stop(self) -> None:
        if self._idle_stop_task is not None:
            self._idle_stop_task.cancel()
            self._idle_stop_task = None

    def _notify_waiters(self) -> None:
        prev = self._frame_event
        self._frame_event = asyncio.Event()
        prev.set()

    def set_available(self, available: bool) -> None:
        self._available = available
        if not available:
            self._cancel_idle_stop()
            self._stream_active = False
            self._latest_frame = None
            self._latest_frame_ts = 0.0
            self._notify_waiters()

    def push_frame(self, jpeg_bytes: bytes) -> None:
        self._latest_frame = jpeg_bytes
        self._latest_frame_ts = time.monotonic()
        self._frame_seq += 1
        self._available = True
        self._notify_waiters()

    def is_available(self) -> bool:
        return self._available

    def get_stream_url(self) -> str | None:
        if not self._available:
            return None
        return "/api/camera/stream"

    def get_latest_frame(self, max_age_s: float | None = None) -> bytes | None:
        if not self._available or self._latest_frame is None:
            return None
        if max_age_s is not None and (time.monotonic() - self._latest_frame_ts) > max_age_s:
            return None
        return self._latest_frame

    async def stream_mjpeg(self) -> AsyncIterator[bytes]:
        self._active_viewers += 1
        try:
            self._cancel_idle_stop()
            if not self._stream_active and self._on_stream_toggle is not None:
                self._stream_active = True
                await self._on_stream_toggle(True)

            has_fresh = (
                self._latest_frame is not None
                and (time.monotonic() - self._latest_frame_ts) <= 2.0
            )
            last_seq = -1 if has_fresh else self._frame_seq
            while self._available:
                if self._latest_frame is not None and self._frame_seq != last_seq:
                    last_seq = self._frame_seq
                    frame = self._latest_frame
                    yield (
                        b"--frame\r\n"
                        b"Content-Type: image/jpeg\r\n"
                        + f"Content-Length: {len(frame)}\r\n\r\n".encode("ascii")
                        + frame
                        + b"\r\n"
                    )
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
            if self._active_viewers == 0 and self._stream_active and self._on_stream_toggle is not None:
                self._cancel_idle_stop()

                async def _delayed_stop() -> None:
                    try:
                        await asyncio.sleep(self._idle_grace_s)
                        if self._active_viewers == 0 and self._stream_active:
                            self._stream_active = False
                            await self._on_stream_toggle(False)
                    except (asyncio.CancelledError, Exception):
                        return

                self._idle_stop_task = asyncio.create_task(_delayed_stop())


class PiBluetoothDriver(ArmDriver):
    """Bluetooth Classic SPP (RFCOMM COM port) driver for Raspberry Pi 3B+."""

    driver_type: DriverType = "pi_bluetooth"

    def __init__(
        self,
        port: str,
        baudrate: int = settings.serial_baud,
        *,
        arm_pwm_enabled: bool = True,
    ) -> None:
        self._port = port
        self._baudrate = baudrate
        self._arm_pwm_enabled = arm_pwm_enabled
        self._serial: serial.Serial | None = None
        self._running = False
        self._reader_task: asyncio.Task[None] | None = None
        self._heartbeat_task: asyncio.Task[None] | None = None
        self._write_lock = asyncio.Lock()
        self._last_rx_time: float = 0.0
        self.camera = PiBluetoothCameraProvider(on_stream_toggle=self._set_bt_camera_streaming)

        home = [j.home_angle for j in DEFAULT_JOINTS]
        self._angles: list[float] = list(home)
        self._targets: list[float] = list(home)
        self._speed_dps: float = settings.default_speed_dps
        self._state: ArmState = "DISCONNECTED"
        self._last_error: str | None = None

    async def connect(self) -> None:
        if self._running and self._serial is not None and self._serial.is_open:
            return
        await self.disconnect()
        try:
            self._serial = await asyncio.to_thread(
                serial.Serial,
                self._port,
                self._baudrate,
                timeout=0.1,
                write_timeout=2.0,
            )
        except Exception as exc:
            self._state = "DISCONNECTED"
            raise RuntimeError(
                f"Could not open Bluetooth COM port {self._port}: {exc}"
            ) from exc

        try:
            await asyncio.to_thread(self._serial.reset_input_buffer)
            await asyncio.to_thread(self._serial.reset_output_buffer)
        except Exception:
            pass

        self._running = True
        self._state = "READY"
        self._last_rx_time = time.monotonic()
        self._reader_task = asyncio.create_task(self._read_loop())
        self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())
        try:
            await self.set_arm_pwm_enabled(self._arm_pwm_enabled)
            if self._arm_pwm_enabled:
                await self.sync_joint_config(DEFAULT_JOINTS)
        except Exception:
            logger.debug("Could not sync initial arm PWM/joint inversion over Bluetooth")

    async def _close_serial_handle(self) -> None:
        ser = self._serial
        self._serial = None
        if ser is not None:
            try:
                # Abort any blocked Windows COM read/write before closing handle
                if hasattr(ser, "cancel_read"):
                    ser.cancel_read()
                if hasattr(ser, "cancel_write"):
                    ser.cancel_write()
            except Exception:
                pass
            try:
                await asyncio.to_thread(ser.close)
            except Exception:
                logger.exception("Error closing Bluetooth COM port %s", self._port)

    async def disconnect(self) -> None:
        self._running = False
        current = asyncio.current_task()
        for attr in ("_heartbeat_task", "_reader_task"):
            task = getattr(self, attr)
            setattr(self, attr, None)
            if task is not None and task is not current:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        await self._close_serial_handle()
        self.camera.set_available(False)
        self._state = "DISCONNECTED"

    async def _send_raw(self, payload: bytes) -> None:
        if self._serial is None or not self._serial.is_open or self._state == "DISCONNECTED":
            raise RuntimeError(f"Bluetooth port {self._port} is disconnected; click Reconnect")
        async with self._write_lock:
            if self._serial is None or not self._serial.is_open:
                raise RuntimeError(f"Bluetooth port {self._port} is disconnected; click Reconnect")
            try:
                await asyncio.to_thread(self._serial.write, payload)
            except (serial.SerialTimeoutException, serial.SerialException, OSError) as exc:
                logger.warning("Bluetooth write failed on %s: %s", self._port, exc)
                self._last_error = str(exc)
                await self.disconnect()
                raise RuntimeError(
                    f"Bluetooth write error on {self._port} ({exc}); port closed — click Reconnect"
                ) from exc

    async def _set_bt_camera_streaming(self, enabled: bool) -> None:
        if self._serial is None or not self._serial.is_open or self._state == "DISCONNECTED":
            return
        try:
            await self._send_raw(b"<C:1>\n" if enabled else b"<C:0>\n")
        except Exception:
            pass

    async def set_joints(self, angles: list[float], speed_dps: float) -> None:
        if self._state == "ESTOPPED":
            raise RuntimeError("Arm is ESTOPPED; send reset before moving")
        clamped = clamp_angles(angles)
        spd = clamp_speed(speed_dps)
        self._targets = clamped
        self._speed_dps = spd
        await self._send_raw(encode_move_frame(clamped, spd))

    async def home(self) -> None:
        if self._state == "ESTOPPED":
            raise RuntimeError("Arm is ESTOPPED; send reset before homing")
        home_angles = [j.home_angle for j in DEFAULT_JOINTS]
        await self.set_joints(home_angles, settings.default_speed_dps)

    async def set_arm_pwm_enabled(self, enabled: bool) -> None:
        self._arm_pwm_enabled = bool(enabled)
        if self._serial is None or not self._serial.is_open or self._state == "DISCONNECTED":
            return
        flag = "1" if self._arm_pwm_enabled else "0"
        await self._send_raw(f"<AP:{flag}>\n".encode("ascii"))

    async def sync_joint_config(self, joints: list[JointConfig]) -> None:
        if self._serial is None or not self._serial.is_open or self._state == "DISCONNECTED":
            return
        limits_csv = ",".join(f"{float(j.min_angle):.1f},{float(j.max_angle):.1f}" for j in joints)
        flags = ",".join("1" if j.inverted else "0" for j in joints)
        await self._send_raw(f"<L:{limits_csv}>\n".encode("ascii"))
        await self._send_raw(f"<I:{flags}>\n".encode("ascii"))

    async def sync_gate_config(self, gates: dict[str, Any]) -> None:
        if self._serial is None or not self._serial.is_open or self._state == "DISCONNECTED":
            return
        vals = []
        for color in ("red", "blue", "yellow"):
            g = gates.get(color)
            angle = g.closed_angle if hasattr(g, "closed_angle") else (g["closed_angle"] if isinstance(g, dict) else 0.0)
            vals.append(f"{float(angle):.1f}")
        await self._send_raw(f"<GC:{','.join(vals)}>\n".encode("ascii"))

    async def estop(self) -> None:
        if self._serial is None or not self._serial.is_open or self._state == "DISCONNECTED":
            raise RuntimeError(f"Bluetooth port {self._port} is disconnected; click Reconnect")
        self._state = "ESTOPPED"
        self._targets = list(self._angles)
        await self._send_raw(b"<E>\n")

    async def reset(self) -> None:
        await self._send_raw(b"<R>\n")

    async def set_belt(self, running: bool, speed_hz: int, direction: int = 1) -> None:
        flag = 1 if running else 0
        d = 1 if direction >= 0 else -1
        await self._send_raw(f"<B:{flag},{int(speed_hz)},{d}>\n".encode("ascii"))

    async def set_gate(self, color: str, angle: float) -> None:
        await self._send_raw(f"<G:{color.lower()},{float(angle):.1f}>\n".encode("ascii"))

    def get_telemetry(self) -> ArmTelemetry:
        return ArmTelemetry(
            angles=[round(a, 1) for a in self._angles],
            targets=[round(t, 1) for t in self._targets],
            speed_dps=self._speed_dps,
            state=self._state,
            driver=self.driver_type,
            port=f"BT:{self._port}",
            camera_available=self.camera.is_available(),
            timestamp=time.time(),
        )

    async def _read_loop(self) -> None:
        buffer = ""
        while self._running and self._serial is not None:
            try:
                chunk: bytes = await asyncio.to_thread(self._serial.read_until, b"\n")
                if not chunk:
                    continue
                buffer += chunk.decode("ascii", errors="ignore")
                while True:
                    start = buffer.find("<")
                    if start == -1:
                        buffer = ""
                        break
                    if start > 0:
                        buffer = buffer[start:]
                    end = buffer.find(">", 1)
                    if end == -1:
                        max_len = 512 * 1024 if buffer.startswith("<IMG:") else 4096
                        if len(buffer) > max_len:
                            buffer = ""
                        break
                    frame = buffer[1:end]
                    buffer = buffer[end + 1 :]
                    self._handle_frame(frame)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Bluetooth read error on %s: %s", self._port, exc)
                self._last_error = str(exc)
                self._running = False
                self._state = "DISCONNECTED"
                self.camera.set_available(False)
                await self._close_serial_handle()
                break

    async def _heartbeat_loop(self) -> None:
        """Sends <P> every 2s and tears down the COM port if the Pi stops responding."""
        while self._running and self._serial is not None:
            await asyncio.sleep(BT_HEARTBEAT_INTERVAL_SEC)
            if not self._running:
                break
            if time.monotonic() - self._last_rx_time > BT_RX_WATCHDOG_SEC:
                logger.warning(
                    "Bluetooth port %s silent for >%.1fs; closing zombified connection.",
                    self._port,
                    BT_RX_WATCHDOG_SEC,
                )
                await self.disconnect()
                break
            try:
                await self._send_raw(b"<P>\n")
            except Exception:
                break

    def _handle_frame(self, frame: str) -> None:
        self._last_rx_time = time.monotonic()
        kind, payload = parse_bt_frame(frame)
        if kind == "TEL":
            angles, state_str, cam_available = payload
            self._angles = angles
            self._state = state_str
            self.camera.set_available(cam_available)
        elif kind == "IMG":
            self.camera.push_frame(payload)
        elif kind == "ERR":
            self._last_error = str(payload)
            logger.warning("Raspberry Pi BT error frame: %s", payload)
