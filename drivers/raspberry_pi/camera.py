"""Live MJPEG camera streamer for Raspberry Pi CSI (Picamera2) or USB webcam (OpenCV)."""

from __future__ import annotations

import asyncio
import io
import logging
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable

from config import CAMERA_FPS, CAMERA_HEIGHT, CAMERA_JPEG_QUALITY, CAMERA_WIDTH

logger = logging.getLogger(__name__)


class PiCameraStreamer:
    """Captures JPEG frames on a background thread and serves async MJPEG streams."""

    def __init__(self) -> None:
        self._backend: str = "none"
        self._picam2 = None
        self._cv2 = None
        self._cap = None
        self._running = False
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._latest_frame: bytes | None = None
        self._latest_bgr = None
        self._frame_seq: int = 0

    @property
    def is_available(self) -> bool:
        return self._backend != "none" and self._running

    @property
    def backend_name(self) -> str:
        return self._backend

    def get_latest_frame(self) -> bytes | None:
        with self._lock:
            return self._latest_frame

    def get_latest_bgr(self) -> tuple[object | None, int]:
        """Return (latest_bgr_numpy_array, seq) for zero-decode on-Pi vision."""
        with self._lock:
            return self._latest_bgr, self._frame_seq

    def start(self) -> None:
        if self._try_start_picamera2() or self._try_start_opencv():
            self._running = True
            self._thread = threading.Thread(target=self._capture_loop, daemon=True)
            self._thread.start()
            logger.info("Camera started using backend: %s", self._backend)
        else:
            logger.warning("No Raspberry Pi CSI camera or USB webcam detected; camera offline.")

    def stop(self) -> None:
        self._running = False
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        if self._picam2 is not None:
            try:
                self._picam2.stop()
                self._picam2.close()
            except Exception:
                pass
            self._picam2 = None
        if self._cap is not None:
            try:
                self._cap.release()
            except Exception:
                pass
            self._cap = None
        self._backend = "none"

    def _try_start_picamera2(self) -> bool:
        try:
            from picamera2 import Picamera2  # type: ignore[import-not-found]
            from PIL import Image  # noqa: F401
        except ImportError:
            return False

        try:
            tuning = Picamera2.load_tuning_file("ov5647_noir.json")
            cam = Picamera2(tuning=tuning)
            # In libcamera/Picamera2, 'BGR888' stores pixels in [R, G, B] memory order
            # matching PIL.Image.fromarray() (whereas 'RGB888' swaps Red and Blue).
            cfg = cam.create_video_configuration(
                main={"size": (CAMERA_WIDTH, CAMERA_HEIGHT), "format": "BGR888"}
            )
            cam.configure(cfg)
            cam.start()
            self._picam2 = cam
            self._backend = "picamera2"
            return True
        except Exception as exc:
            logger.warning("Picamera2 init failed (%s); trying OpenCV fallback.", exc)
            return False

    def _try_start_opencv(self) -> bool:
        try:
            import cv2  # type: ignore[import-not-found]
        except ImportError:
            return False

        cap = cv2.VideoCapture(0)
        if not cap.isOpened():
            cap.release()
            return False

        cap.set(cv2.CAP_PROP_FRAME_WIDTH, CAMERA_WIDTH)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, CAMERA_HEIGHT)
        cap.set(cv2.CAP_PROP_FPS, CAMERA_FPS)
        self._cv2 = cv2
        self._cap = cap
        self._backend = "opencv"
        return True

    def _capture_loop(self) -> None:
        interval = 1.0 / max(1, CAMERA_FPS)
        while self._running:
            t0 = time.monotonic()
            frame_bytes, frame_bgr = self._grab_frame()
            if frame_bytes:
                with self._lock:
                    self._latest_frame = frame_bytes
                    if frame_bgr is not None:
                        self._latest_bgr = frame_bgr
                    self._frame_seq += 1
            elapsed = time.monotonic() - t0
            sleep_time = interval - elapsed
            if sleep_time > 0:
                time.sleep(sleep_time)

    def _grab_frame(self) -> tuple[bytes | None, object | None]:
        if self._backend == "picamera2" and self._picam2 is not None:
            try:
                from PIL import Image

                arr = self._picam2.capture_array()
                # Note: Picamera2 'BGR888' stores pixels in [R, G, B] memory order
                # for PIL, so reverse channels for OpenCV BGR convention.
                bgr = arr[:, :, ::-1].copy()
                buf = io.BytesIO()
                Image.fromarray(arr).save(buf, format="JPEG", quality=CAMERA_JPEG_QUALITY)
                return buf.getvalue(), bgr
            except Exception as exc:
                logger.debug("Picamera2 frame capture error: %s", exc)
                return None, None

        if self._backend == "opencv" and self._cap is not None and self._cv2 is not None:
            ok, frame = self._cap.read()
            if not ok:
                return None, None
            ok_enc, buf = self._cv2.imencode(
                ".jpg", frame, [int(self._cv2.IMWRITE_JPEG_QUALITY), CAMERA_JPEG_QUALITY]
            )
            return (buf.tobytes() if ok_enc else None), frame

        return None, None

    async def mjpeg_generator(
        self,
        is_disconnected: Callable[[], Awaitable[bool]] | None = None,
    ) -> AsyncIterator[bytes]:
        last_seq = -1
        try:
            while self._running:
                if is_disconnected is not None and await is_disconnected():
                    break

                with self._lock:
                    frame = self._latest_frame
                    seq = self._frame_seq

                if frame is not None and seq != last_seq:
                    last_seq = seq
                    yield (
                        b"--frame\r\n"
                        b"Content-Type: image/jpeg\r\n"
                        + f"Content-Length: {len(frame)}\r\n\r\n".encode("ascii")
                        + frame
                        + b"\r\n"
                    )
                await asyncio.sleep(1.0 / max(1, CAMERA_FPS))
        except (asyncio.CancelledError, GeneratorExit):
            return
