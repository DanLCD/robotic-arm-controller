"""Bluetooth Classic RFCOMM (SPP) server for Raspberry Pi 3B+.

Uses Python's built-in AF_BLUETOOTH socket on Linux (zero extra packages).
Windows/Linux PCs pair once and connect over the standard Bluetooth COM / rfcomm port
using the same framed ASCII protocol (<M:...>, <H>, <E>, <R>, <P>) plus on-demand
low-bandwidth JPEG camera frames (<IMG:<base64>>) when the PC camera window is open.
"""

from __future__ import annotations

import base64
import io
import logging
import select
import socket
import threading
import time
from typing import TYPE_CHECKING

from config import DEFAULT_SPEED_DPS, SERVO_CONFIGS, TELEMETRY_HZ

try:
    from PIL import Image  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    Image = None  # type: ignore[assignment]

if TYPE_CHECKING:
    from camera import PiCameraStreamer
    from conveyor_controller import PiConveyorController
    from servo_controller import PiServoController

logger = logging.getLogger(__name__)

BT_RFCOMM_CHANNEL = 1
BT_CAMERA_FPS = 3.5
BT_CAMERA_SIZE = (240, 180)
BT_CAMERA_QUALITY = 45
BT_SEND_TIMEOUT_SEC = 3.0
BT_CLIENT_TIMEOUT_SEC = 8.0  # Drop zombified client if no heartbeat/command arrives for 8s
BT_MAX_RX_BUFFER = 4096


def _downscale_jpeg_for_bt(jpeg_bytes: bytes) -> bytes:
    """Downscale a JPEG frame to 240x180 compact JPEG so Classic BT SPP never saturates."""
    if Image is None:
        return jpeg_bytes
    try:
        with Image.open(io.BytesIO(jpeg_bytes)) as img:
            img = img.resize(BT_CAMERA_SIZE)
            out = io.BytesIO()
            img.save(out, format="JPEG", quality=BT_CAMERA_QUALITY)
            return out.getvalue()
    except Exception:
        return jpeg_bytes


class PiBluetoothServer:
    """Accepts one Bluetooth SPP client at a time with automatic listener recovery."""

    def __init__(
        self,
        controller: PiServoController,
        camera: PiCameraStreamer,
        conveyor: PiConveyorController | None = None,
        channel: int = BT_RFCOMM_CHANNEL,
    ) -> None:
        self._controller = controller
        self._camera = camera
        self._conveyor = conveyor
        self._channel = channel
        self._running = False
        self._server_sock: socket.socket | None = None
        self._client_sock: socket.socket | None = None
        self._accept_thread: threading.Thread | None = None
        self._client_connected = False

    @property
    def is_available(self) -> bool:
        return (
            self._running
            and self._server_sock is not None
            and self._accept_thread is not None
            and self._accept_thread.is_alive()
        )

    @property
    def client_connected(self) -> bool:
        return self._client_connected

    def _bind_listener(self) -> socket.socket | None:
        try:
            sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("00:00:00:00:00:00", self._channel))
            sock.listen(1)
            sock.settimeout(1.0)
            return sock
        except OSError as exc:
            logger.warning(
                "Could not bind Bluetooth RFCOMM channel %d (%s). "
                "Run ./bluetooth_setup.sh if you want Bluetooth support.",
                self._channel,
                exc,
            )
            return None

    def start(self) -> None:
        if not hasattr(socket, "AF_BLUETOOTH") or not hasattr(socket, "BTPROTO_RFCOMM"):
            logger.info("AF_BLUETOOTH RFCOMM not available on this OS; Bluetooth server disabled.")
            return

        self._server_sock = self._bind_listener()
        self._running = True
        self._accept_thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._accept_thread.start()
        if self._server_sock is not None:
            logger.info("Bluetooth SPP (RFCOMM channel %d) listening for connections.", self._channel)
        else:
            logger.warning(
                "Bluetooth RFCOMM channel %d initial bind failed; accept loop will retry every 2s.",
                self._channel,
            )

    def stop(self) -> None:
        self._running = False
        client_sock = self._client_sock
        if client_sock is not None:
            try:
                client_sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                client_sock.close()
            except OSError:
                pass
            self._client_sock = None
        if self._server_sock is not None:
            try:
                self._server_sock.close()
            except OSError:
                pass
            self._server_sock = None
        if self._accept_thread is not None:
            self._accept_thread.join(timeout=2.0)
            self._accept_thread = None

    def _accept_loop(self) -> None:
        while self._running:
            if self._server_sock is None:
                time.sleep(2.0)
                self._server_sock = self._bind_listener()
                if self._server_sock is not None:
                    logger.info("Bluetooth RFCOMM listener recovered on channel %d.", self._channel)
                continue

            try:
                client_sock, addr = self._server_sock.accept()
            except socket.timeout:
                continue
            except OSError as exc:
                if not self._running:
                    break
                logger.warning("Bluetooth accept error (%s); re-binding RFCOMM listener...", exc)
                try:
                    self._server_sock.close()
                except OSError:
                    pass
                self._server_sock = None
                continue

            logger.info("Bluetooth client connected from %s", addr)
            self._client_sock = client_sock
            self._client_connected = True
            try:
                self._handle_client(client_sock)
            except Exception as exc:
                logger.exception("Unhandled error in Bluetooth client session (%s): %s", addr, exc)
            finally:
                self._client_connected = False
                self._client_sock = None
                try:
                    client_sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    client_sock.close()
                except OSError:
                    pass
                logger.info("Bluetooth client disconnected (%s); ready for reconnect.", addr)

    def _handle_client(self, client_sock: socket.socket) -> None:
        # Use a generous write timeout (3s) while polling reads via select()
        # so multi-KB JPEG frames never trigger false 50ms sendall timeouts.
        client_sock.settimeout(BT_SEND_TIMEOUT_SEC)
        rx_buf = ""
        # On-demand camera streaming: starts OFF until PC sends <C:1> when opening Camera panel
        cam_stream_enabled = False
        last_tel = 0.0
        last_cam = 0.0
        last_rx = time.monotonic()
        tel_interval = 1.0 / TELEMETRY_HZ
        cam_interval = 1.0 / BT_CAMERA_FPS

        def send_line(text: str) -> None:
            client_sock.sendall((text + "\n").encode("ascii"))

        try:
            send_line("<OK:BT_BOOT>")
        except OSError:
            return

        try:
            while self._running:
                # 1. Non-blocking read check via select (does not shorten sendall timeout)
                try:
                    readable, _, errored = select.select([client_sock], [], [client_sock], 0.03)
                except (OSError, ValueError):
                    return

                if errored:
                    return

                if readable:
                    try:
                        chunk = client_sock.recv(1024)
                        if not chunk:
                            return
                        last_rx = time.monotonic()
                        rx_buf += chunk.decode("ascii", errors="ignore")
                        if len(rx_buf) > BT_MAX_RX_BUFFER:
                            rx_buf = rx_buf[-BT_MAX_RX_BUFFER:]
                        while True:
                            start = rx_buf.find("<")
                            if start == -1:
                                rx_buf = ""
                                break
                            if start > 0:
                                rx_buf = rx_buf[start:]
                            end = rx_buf.find(">", 1)
                            if end == -1:
                                break
                            frame = rx_buf[1:end].strip()
                            rx_buf = rx_buf[end + 1 :]
                            new_cam_enabled = self._process_frame(
                                frame, send_line, cam_stream_enabled
                            )
                            if new_cam_enabled != cam_stream_enabled:
                                if new_cam_enabled:
                                    self._camera.add_viewer()
                                else:
                                    self._camera.remove_viewer()
                                cam_stream_enabled = new_cam_enabled
                    except OSError:
                        return

                now = time.monotonic()

                # Drop zombified / half-open client if no heartbeat (<P>) or command arrives
                if now - last_rx > BT_CLIENT_TIMEOUT_SEC:
                    logger.warning(
                        "Bluetooth client silent for %.1fs; closing zombified link to allow reconnect.",
                        now - last_rx,
                    )
                    return

                # 2. Emit 20 Hz telemetry
                if now - last_tel >= tel_interval:
                    last_tel = now
                    tel = self._controller.get_telemetry(self._camera.is_available)
                    angles_csv = ",".join(f"{a:.1f}" for a in tel["angles"])
                    cam_flag = 1 if tel["camera_available"] else 0
                    try:
                        send_line(f"<TEL:{angles_csv},{tel['state']},{cam_flag}>")
                    except OSError:
                        return

                # 3. Emit throttled Bluetooth JPEG camera frame ONLY while PC camera panel is open
                if cam_stream_enabled and self._camera.is_available and (now - last_cam >= cam_interval):
                    last_cam = now
                    raw_jpeg = self._camera.get_latest_frame()
                    if raw_jpeg:
                        compact = _downscale_jpeg_for_bt(raw_jpeg)
                        b64 = base64.b64encode(compact).decode("ascii")
                        try:
                            send_line(f"<IMG:{b64}>")
                        except OSError:
                            return
        finally:
            if cam_stream_enabled:
                self._camera.remove_viewer()

    def _process_frame(
        self,
        frame: str,
        send_line,
        cam_stream_enabled: bool,
    ) -> bool:
        try:
            if frame.startswith("M:"):
                parts = [float(p) for p in frame[2:].split(",")]
                if len(parts) < len(SERVO_CONFIGS):
                    send_line("<ERR:BAD_ARG_COUNT>")
                    return cam_stream_enabled
                angles = parts[: len(SERVO_CONFIGS)]
                spd = parts[len(SERVO_CONFIGS)] if len(parts) > len(SERVO_CONFIGS) else DEFAULT_SPEED_DPS
                self._controller.set_joints(angles, spd)
                send_line("<OK:M>")
            elif frame == "H":
                self._controller.home()
                send_line("<OK:H>")
            elif frame == "E":
                self._controller.estop()
                if self._conveyor is not None:
                    self._conveyor.estop()
                send_line("<OK:E>")
            elif frame == "R":
                self._controller.reset()
                if self._conveyor is not None:
                    self._conveyor.reset()
                send_line("<OK:R>")
            elif frame.startswith("B:") and self._conveyor is not None:
                # <B:run(0/1),speed_hz,dir(1/-1)>
                parts = frame[2:].split(",")
                running = parts[0].strip() == "1"
                spd = int(float(parts[1])) if len(parts) > 1 else None
                direction = int(parts[2]) if len(parts) > 2 else 1
                self._conveyor.set_belt(running=running, speed_hz=spd, direction=direction)
                send_line("<OK:B>")
            elif frame.startswith("GC:") and self._conveyor is not None:
                # <GC:red_closed,blue_closed,yellow_closed> persist Pi boot closed gate angles
                parts = [float(p) for p in frame[3:].split(",")]
                if len(parts) == 3:
                    self._conveyor.update_gate_defaults(
                        {"red": parts[0], "blue": parts[1], "yellow": parts[2]}
                    )
                    send_line("<OK:GC>")
                else:
                    send_line("<ERR:BAD_GC_COUNT>")
            elif frame.startswith("G:") and self._conveyor is not None:
                # <G:red|blue|yellow,angle>
                color, angle_str = frame[2:].split(",", 1)
                self._conveyor.set_gate(color.strip(), float(angle_str))
                send_line("<OK:G>")
            elif frame.startswith("I:"):
                # <I:0,1,1,1,0,0> per-joint inversion flags
                flags = [p.strip() == "1" for p in frame[2:].split(",")]
                self._controller.set_inversions(flags)
                send_line("<OK:I>")
            elif frame.startswith("L:"):
                # <L:lo0,hi0,...,lo5,hi5> per-joint min/max angle limits
                parts = [float(p) for p in frame[2:].split(",")]
                if len(parts) != len(SERVO_CONFIGS) * 2:
                    send_line("<ERR:BAD_ARG_COUNT>")
                    return cam_stream_enabled
                joints = [
                    {"min_angle": parts[i * 2], "max_angle": parts[i * 2 + 1]}
                    for i in range(len(SERVO_CONFIGS))
                ]
                self._controller.update_joint_configs(joints)
                send_line("<OK:L>")
            elif frame.startswith("AP:"):
                # <AP:0|1> enable/disable 6 arm servo PWM outputs (0 when Mega drives arm)
                enabled = frame[3:].strip() != "0"
                self._controller.set_pwm_enabled(enabled)
                send_line("<OK:AP>")
            elif frame == "P":
                send_line("<PONG>")
            elif frame == "C:1":
                cam_stream_enabled = True
                send_line("<OK:C1>")
            elif frame == "C:0":
                cam_stream_enabled = False
                send_line("<OK:C0>")
            else:
                send_line("<ERR:UNKNOWN_CMD>")
        except Exception as exc:
            send_line(f"<ERR:{exc}>")
        return cam_stream_enabled
