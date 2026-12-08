import asyncio
import logging
import time
from typing import Any

import serial
import serial.tools.list_ports

from app.config import DEFAULT_JOINTS, settings
from app.drivers.base import ArmDriver, clamp_angles, clamp_speed
from app.models import ArmState, ArmTelemetry, DriverType, SerialPortInfo

logger = logging.getLogger(__name__)


def list_serial_ports() -> list[SerialPortInfo]:
    """Return available system serial/COM ports."""
    ports = serial.tools.list_ports.comports()
    return [
        SerialPortInfo(
            device=p.device,
            description=p.description or "Unknown device",
            hwid=p.hwid or "",
        )
        for p in ports
    ]


def encode_move_frame(angles: list[float], speed_dps: float) -> bytes:
    """Encode a <M:a0,a1,a2,a3,a4,a5,spd> ASCII command frame."""
    clamped = clamp_angles(angles)
    spd = clamp_speed(speed_dps)
    values = ",".join(f"{a:.1f}" for a in clamped)
    return f"<M:{values},{spd:.1f}>\n".encode("ascii")


def parse_serial_frame(raw_frame: str) -> tuple[str, Any]:
    """Parse a single '<...>' frame payload (without angle brackets).

    Returns (kind, payload) where kind is one of:
      'TEL', 'OK', 'ERR', 'PONG', 'UNKNOWN'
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
    if frame.startswith("TEL:"):
        parts = frame[4:].split(",")
        if len(parts) != len(DEFAULT_JOINTS) + 1:
            return ("ERR", f"MALFORMED_TEL:{frame}")
        try:
            angles = [float(p) for p in parts[:-1]]
        except ValueError:
            return ("ERR", f"NON_NUMERIC_TEL:{frame}")
        state_str = parts[-1].strip()
        if state_str not in ("READY", "MOVING", "ESTOPPED"):
            state_str = "READY"
        return ("TEL", (angles, state_str))
    return ("UNKNOWN", frame)


class SerialMegaDriver(ArmDriver):
    """Serial ASCII driver for Arduino Mega 2560."""

    driver_type: DriverType = "serial"

    def __init__(self, port: str, baudrate: int = settings.serial_baud) -> None:
        self._port = port
        self._baudrate = baudrate
        self._serial: serial.Serial | None = None
        self._running = False
        self._reader_task: asyncio.Task[None] | None = None
        self._write_lock = asyncio.Lock()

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
        self._serial = await asyncio.to_thread(
            serial.Serial,
            self._port,
            self._baudrate,
            timeout=0.1,
            write_timeout=1.0,
        )
        # Arduino Mega resets on serial open; allow brief bootloader settle
        await asyncio.sleep(1.8)
        try:
            await asyncio.to_thread(self._serial.reset_input_buffer)
            await asyncio.to_thread(self._serial.reset_output_buffer)
        except Exception:
            logger.debug("Could not flush buffers on %s", self._port)
        self._running = True
        self._state = "READY"
        self._reader_task = asyncio.create_task(self._read_loop())
        try:
            await self.sync_joint_config(DEFAULT_JOINTS)
        except Exception:
            logger.debug("Could not sync initial joint config to Arduino Mega")

    async def _close_serial_handle(self) -> None:
        ser = self._serial
        self._serial = None
        if ser is not None:
            try:
                await asyncio.to_thread(ser.close)
            except Exception:
                logger.exception("Error closing serial port %s", self._port)

    async def disconnect(self) -> None:
        self._running = False
        task = self._reader_task
        self._reader_task = None
        if task is not None and task is not asyncio.current_task():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        await self._close_serial_handle()
        self._state = "DISCONNECTED"

    async def _send_raw(self, payload: bytes) -> None:
        if self._serial is None or not self._serial.is_open or self._state == "DISCONNECTED":
            raise RuntimeError(f"Serial port {self._port} is disconnected; click Reconnect")
        async with self._write_lock:
            if self._serial is None or not self._serial.is_open:
                raise RuntimeError(f"Serial port {self._port} is disconnected; click Reconnect")
            try:
                await asyncio.to_thread(self._serial.write, payload)
            except (serial.SerialTimeoutException, serial.SerialException, OSError) as exc:
                logger.warning("Serial write failed on %s: %s", self._port, exc)
                self._last_error = str(exc)
                await self.disconnect()
                raise RuntimeError(
                    f"Serial write error on {self._port} ({exc}); port closed — click Reconnect"
                ) from exc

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

    async def sync_joint_config(self, joints: list) -> None:
        if self._serial is None or not self._serial.is_open or self._state == "DISCONNECTED":
            return
        limits_csv = ",".join(f"{float(j.min_angle):.1f},{float(j.max_angle):.1f}" for j in joints)
        flags_csv = ",".join("1" if j.inverted else "0" for j in joints)
        await self._send_raw(f"<L:{limits_csv}>\n".encode("ascii"))
        await self._send_raw(f"<I:{flags_csv}>\n".encode("ascii"))

    async def set_belt(self, running: bool, speed_hz: int, direction: int = 1) -> None:
        flag = 1 if running else 0
        d = 1 if direction >= 0 else -1
        await self._send_raw(f"<B:{flag},{int(speed_hz)},{d}>\n".encode("ascii"))

    async def set_gate(self, color: str, angle: float) -> None:
        await self._send_raw(f"<G:{color.lower()},{float(angle):.1f}>\n".encode("ascii"))

    async def sync_gate_config(self, gates: dict[str, Any]) -> None:
        if self._serial is None or not self._serial.is_open or self._state == "DISCONNECTED":
            return
        vals = []
        for color in ("red", "blue", "yellow"):
            g = gates.get(color)
            angle = (
                g.closed_angle
                if hasattr(g, "closed_angle")
                else (g["closed_angle"] if isinstance(g, dict) else 0.0)
            )
            vals.append(f"{float(angle):.1f}")
        await self._send_raw(f"<GC:{','.join(vals)}>\n".encode("ascii"))

    async def estop(self) -> None:
        self._state = "ESTOPPED"
        self._targets = list(self._angles)
        await self._send_raw(b"<E>\n")

    async def reset(self) -> None:
        await self._send_raw(b"<R>\n")

    def get_telemetry(self) -> ArmTelemetry:
        return ArmTelemetry(
            angles=[round(a, 1) for a in self._angles],
            targets=[round(t, 1) for t in self._targets],
            speed_dps=self._speed_dps,
            state=self._state,
            driver=self.driver_type,
            port=self._port,
            camera_available=False,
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
                while "<" in buffer and ">" in buffer:
                    start = buffer.index("<")
                    end = buffer.index(">", start)
                    frame = buffer[start + 1 : end]
                    buffer = buffer[end + 1 :]
                    self._handle_frame(frame)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("Serial read error on %s: %s", self._port, exc)
                self._last_error = str(exc)
                self._running = False
                self._state = "DISCONNECTED"
                await self._close_serial_handle()
                break

    def _handle_frame(self, frame: str) -> None:
        kind, payload = parse_serial_frame(frame)
        if kind == "TEL":
            angles, state_str = payload
            self._angles = angles
            self._state = state_str
        elif kind == "ERR":
            self._last_error = str(payload)
            logger.warning("Arduino Mega error frame: %s", payload)
