"""Live MJPEG camera streamer for Raspberry Pi CSI (Picamera2) or USB webcam (OpenCV)."""

from __future__ import annotations

import asyncio
import io
import logging
import os
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable

from config import CAMERA_FPS, CAMERA_HEIGHT, CAMERA_JPEG_QUALITY, CAMERA_WIDTH

try:
    from PIL import Image  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover
    Image = None  # type: ignore[assignment]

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
        self._capture_lock = threading.Lock()
        self._viewer_cond = threading.Condition(self._lock)
        self._viewer_count: int = 0
        self._async_waiters: set[tuple[asyncio.AbstractEventLoop, asyncio.Event]] = set()
        self._latest_frame: bytes | None = None
        self._frame_seq: int = 0

    @property
    def is_available(self) -> bool:
        return self._backend != "none" and self._running

    @property
    def backend_name(self) -> str:
        return self._backend

    def add_viewer(self) -> None:
        with self._viewer_cond:
            self._viewer_count += 1
            if self._viewer_count == 1:
                self._viewer_cond.notify_all()

    def remove_viewer(self) -> None:
        with self._viewer_cond:
            self._viewer_count = max(0, self._viewer_count - 1)

    def _notify_async_waiters(self) -> None:
        with self._lock:
            waiters = list(self._async_waiters)
        for loop, ev in waiters:
            try:
                loop.call_soon_threadsafe(ev.set)
            except RuntimeError:
                pass

    def get_latest_frame(self) -> bytes | None:
        with self._lock:
            has_viewers = self._viewer_count > 0
            frame = self._latest_frame
        if has_viewers and frame is not None:
            return frame
        if not self.is_available:
            return frame
        # On-demand capture when no continuous viewer is running (or first frame not ready yet)
        grabbed = self._grab_jpeg()
        if grabbed is not None:
            with self._lock:
                self._latest_frame = grabbed
                self._frame_seq += 1
            self._notify_async_waiters()
            return grabbed
        return frame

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
        with self._viewer_cond:
            self._viewer_cond.notify_all()
        self._notify_async_waiters()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        with self._capture_lock:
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
        if Image is None:
            return False
        try:
            from picamera2 import Picamera2  # type: ignore[import-not-found]
        except ImportError:
            return False

        cam = None
        try:
            tuning_file = os.environ.get("CAMERA_TUNING_FILE", "").strip()
            if tuning_file:
                tuning = Picamera2.load_tuning_file(tuning_file)
                cam = Picamera2(tuning=tuning)
                logger.info("Picamera2 using explicit tuning file: %s", tuning_file)
            else:
                tuning = None
                try:
                    cam_info = Picamera2.global_camera_info()
                    if cam_info and "ov5647" in str(cam_info[0].get("Model", "")).lower():
                        tuning = Picamera2.load_tuning_file("ov5647_noir.json")
                        logger.info("Auto-detected ov5647 sensor; loaded ov5647_noir.json tuning.")
                except Exception:
                    tuning = None
                cam = Picamera2(tuning=tuning) if tuning is not None else Picamera2()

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
            if cam is not None:
                try:
                    cam.close()
                except Exception:
                    pass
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
            with self._viewer_cond:
                while self._running and self._viewer_count <= 0:
                    self._viewer_cond.wait(timeout=0.5)
                if not self._running:
                    break

            t0 = time.monotonic()
            frame_bytes = self._grab_jpeg()
            if frame_bytes:
                with self._lock:
                    self._latest_frame = frame_bytes
                    self._frame_seq += 1
                self._notify_async_waiters()
            elapsed = time.monotonic() - t0
            sleep_time = interval - elapsed
            if sleep_time > 0:
                time.sleep(sleep_time)

    def _grab_jpeg(self) -> bytes | None:
        with self._capture_lock:
            if self._backend == "picamera2" and self._picam2 is not None and Image is not None:
                try:
                    arr = self._picam2.capture_array()
                    buf = io.BytesIO()
                    Image.fromarray(arr).save(buf, format="JPEG", quality=CAMERA_JPEG_QUALITY)
                    return buf.getvalue()
                except Exception as exc:
                    logger.debug("Picamera2 frame capture error: %s", exc)
                    return None

            if self._backend == "opencv" and self._cap is not None and self._cv2 is not None:
                ok, frame = self._cap.read()
                if not ok:
                    return None
                ok_enc, buf = self._cv2.imencode(
                    ".jpg", frame, [int(self._cv2.IMWRITE_JPEG_QUALITY), CAMERA_JPEG_QUALITY]
                )
                return buf.tobytes() if ok_enc else None

            return None

    async def mjpeg_generator(
        self,
        is_disconnected: Callable[[], Awaitable[bool]] | None = None,
    ) -> AsyncIterator[bytes]:
        loop = asyncio.get_running_loop()
        frame_event = asyncio.Event()
        waiter = (loop, frame_event)
        self.add_viewer()
        with self._lock:
            self._async_waiters.add(waiter)
        last_seq = -1
        try:
            while self._running:
                if is_disconnected is not None and await is_disconnected():
                    break

                frame_event.clear()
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
                    continue

                try:
                    await asyncio.wait_for(frame_event.wait(), timeout=0.5)
                except asyncio.TimeoutError:
                    pass
        except (asyncio.CancelledError, GeneratorExit):
            return
        finally:
            with self._lock:
                self._async_waiters.discard(waiter)
            self.remove_viewer()
