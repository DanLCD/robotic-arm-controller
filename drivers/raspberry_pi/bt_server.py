"""Bluetooth Classic RFCOMM (SPP) server for Raspberry Pi 3B+.

Uses Python's built-in AF_BLUETOOTH socket on Linux (zero extra packages).
Windows/Linux PCs pair once and connect over the standard Bluetooth COM / rfcomm port
using the same framed ASCII protocol (<M:...>, <H>, <E>, <R>, <P>) plus optional
low-bandwidth JPEG camera frames (<IMG:<base64>>) over Bluetooth.
"""

from __future__ import annotations

import base64
import io
import logging
import socket
import threading
import time
from typing import TYPE_CHECKING

from config import DEFAULT_SPEED_DPS, SERVO_CONFIGS, TELEMETRY_HZ

if TYPE_CHECKING:
    from camera import PiCameraStreamer
    from servo_controller import PiServoController

logger = logging.getLogger(__name__)

BT_RFCOMM_CHANNEL = 1
BT_CAMERA_FPS = 6.0
BT_CAMERA_SIZE = (320, 240)
BT_CAMERA_QUALITY = 50


def _downscale_jpeg_for_bt(jpeg_bytes: bytes) -> bytes:
    """Downscale a JPEG frame to 320x240 low-quality for smooth Classic BT SPP streaming."""
    try:
        from PIL import Image

        with Image.open(io.BytesIO(jpeg_bytes)) as img:
            img = img.resize(BT_CAMERA_SIZE)
            out = io.BytesIO()
            img.save(out, format="JPEG", quality=BT_CAMERA_QUALITY)
            return out.getvalue()
    except Exception:
        return jpeg_bytes


class PiBluetoothServer:
    """Accepts one Bluetooth SPP client at a time and bridges commands, telemetry, and camera."""

    def __init__(
        self,
        controller: PiServoController,
        camera: PiCameraStreamer,
        channel: int = BT_RFCOMM_CHANNEL,
    ) -> None:
        self._controller = controller
        self._camera = camera
        self._channel = channel
        self._running = False
        self._server_sock: socket.socket | None = None
        self._accept_thread: threading.Thread | None = None
        self._client_connected = False

    @property
    def is_available(self) -> bool:
        return self._running and self._server_sock is not None

    @property
    def client_connected(self) -> bool:
        return self._client_connected

    def start(self) -> None:
        if not hasattr(socket, "AF_BLUETOOTH") or not hasattr(socket, "BTPROTO_RFCOMM"):
            logger.info("AF_BLUETOOTH RFCOMM not available on this OS; Bluetooth server disabled.")
            return

        try:
            sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("00:00:00:00:00:00", self._channel))
            sock.listen(1)
            sock.settimeout(1.0)
        except OSError as exc:
            logger.warning(
                "Could not start Bluetooth RFCOMM server on channel %d (%s). "
                "Run ./bluetooth_setup.sh if you want Bluetooth support.",
                self._channel,
                exc,
            )
            return

        self._server_sock = sock
        self._running = True
        self._accept_thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._accept_thread.start()
        logger.info("Bluetooth SPP (RFCOMM channel %d) listening for connections.", self._channel)

    def stop(self) -> None:
        self._running = False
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
        while self._running and self._server_sock is not None:
            try:
                client_sock, addr = self._server_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break

            logger.info("Bluetooth client connected from %s", addr)
            self._client_connected = True
            try:
                self._handle_client(client_sock)
            finally:
                self._client_connected = False
                try:
                    client_sock.close()
                except OSError:
                    pass
                logger.info("Bluetooth client disconnected (%s)", addr)

    def _handle_client(self, client_sock: socket.socket) -> None:
        client_sock.settimeout(0.05)
        rx_buf = ""
        cam_stream_enabled = True
        last_tel = 0.0
        last_cam = 0.0
        tel_interval = 1.0 / TELEMETRY_HZ
        cam_interval = 1.0 / BT_CAMERA_FPS

        def send_line(text: str) -> None:
            client_sock.sendall((text + "\n").encode("ascii"))

        try:
            send_line("<OK:BT_BOOT>")
        except OSError:
            return

        while self._running:
            # 1. Read incoming ASCII frames
            try:
                chunk = client_sock.recv(1024)
                if not chunk:
                    return
                rx_buf += chunk.decode("ascii", errors="ignore")
                while "<" in rx_buf and ">" in rx_buf:
                    start = rx_buf.index("<")
                    end = rx_buf.index(">", start)
                    frame = rx_buf[start + 1 : end].strip()
                    rx_buf = rx_buf[end + 1 :]
                    cam_stream_enabled = self._process_frame(
                        frame, send_line, cam_stream_enabled
                    )
            except socket.timeout:
                pass
            except OSError:
                return

            now = time.monotonic()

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

            # 3. Emit throttled Bluetooth JPEG camera frame when available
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
                send_line("<OK:E>")
            elif frame == "R":
                self._controller.reset()
                send_line("<OK:R>")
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
