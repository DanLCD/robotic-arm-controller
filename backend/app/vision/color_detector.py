"""OpenCV HSV color detector for Red, Blue, and Yellow bottles inside a belt ROI."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

import cv2
import numpy as np

BottleColor = Literal["red", "blue", "yellow"]

# HSV ranges in OpenCV convention (H: 0..179, S: 0..255, V: 0..255)
DEFAULT_HSV_RANGES: dict[BottleColor, list[tuple[tuple[int, int, int], tuple[int, int, int]]]] = {
    "red": [
        ((0, 110, 60), (10, 255, 255)),
        ((170, 110, 60), (179, 255, 255)),
    ],
    "yellow": [
        ((20, 110, 80), (36, 255, 255)),
    ],
    "blue": [
        ((98, 110, 60), (132, 255, 255)),
    ],
}

BGR_DRAW_COLORS: dict[BottleColor, tuple[int, int, int]] = {
    "red": (77, 72, 229),     # #e5484d
    "blue": (235, 165, 60),   # crisp blue
    "yellow": (60, 169, 229), # #e5a93c
}


@dataclass
class DetectionResult:
    color: BottleColor | None
    area_pct: float
    bbox: tuple[int, int, int, int] | None  # (x, y, w, h) in full-frame pixels
    confirmed_event: BottleColor | None     # Fires once per bottle after debounce


class BottleColorDetector:
    """Detects dominant Red/Blue/Yellow bottle inside normalized ROI with debouncing."""

    def __init__(
        self,
        roi: tuple[float, float, float, float] = (0.25, 0.20, 0.75, 0.80),
        min_area_pct: float = 4.0,
        confirm_frames: int = 4,
    ) -> None:
        self.roi = roi
        self.min_area_pct = min_area_pct
        self.confirm_frames = confirm_frames

        self._candidate: BottleColor | None = None
        self._streak: int = 0
        self._latched_color: BottleColor | None = None
        self._empty_streak: int = 0

    def reset(self) -> None:
        self._candidate = None
        self._streak = 0
        self._latched_color = None
        self._empty_streak = 0

    def update_params(
        self,
        roi: tuple[float, float, float, float] | None = None,
        min_area_pct: float | None = None,
        confirm_frames: int | None = None,
    ) -> None:
        if roi is not None:
            self.roi = roi
        if min_area_pct is not None:
            self.min_area_pct = max(0.5, min(50.0, float(min_area_pct)))
        if confirm_frames is not None:
            self.confirm_frames = max(1, min(30, int(confirm_frames)))

    def detect_bgr(self, frame_bgr: np.ndarray) -> DetectionResult:
        h, w = frame_bgr.shape[:2]
        x1 = max(0, min(w - 1, int(self.roi[0] * w)))
        y1 = max(0, min(h - 1, int(self.roi[1] * h)))
        x2 = max(x1 + 1, min(w, int(self.roi[2] * w)))
        y2 = max(y1 + 1, min(h, int(self.roi[3] * h)))

        roi_img = frame_bgr[y1:y2, x1:x2]
        roi_area = float((x2 - x1) * (y2 - y1))
        if roi_area <= 0:
            return DetectionResult(None, 0.0, None, None)

        blurred = cv2.GaussianBlur(roi_img, (5, 5), 0)
        hsv = cv2.cvtColor(blurred, cv2.COLOR_BGR2HSV)
        kernel = np.ones((5, 5), np.uint8)

        best_color: BottleColor | None = None
        best_area = 0.0
        best_bbox: tuple[int, int, int, int] | None = None

        for color, ranges in DEFAULT_HSV_RANGES.items():
            mask = np.zeros(hsv.shape[:2], dtype=np.uint8)
            for low, high in ranges:
                mask = cv2.bitwise_or(
                    mask, cv2.inRange(hsv, np.array(low, dtype=np.uint8), np.array(high, dtype=np.uint8))
                )
            mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)
            mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)

            contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            if not contours:
                continue
            largest = max(contours, key=cv2.contourArea)
            area = float(cv2.contourArea(largest))
            if area > best_area:
                best_area = area
                best_color = color
                bx, by, bw, bh = cv2.boundingRect(largest)
                best_bbox = (x1 + bx, y1 + by, bw, bh)

        area_pct = (best_area / roi_area) * 100.0
        if best_color is None or area_pct < self.min_area_pct:
            best_color = None
            best_bbox = None
            area_pct = 0.0

        # Debounce & per-bottle latch so one bottle triggers once until it exits ROI
        confirmed_event: BottleColor | None = None
        if best_color is None:
            self._candidate = None
            self._streak = 0
            self._empty_streak += 1
            if self._empty_streak >= 3:
                self._latched_color = None
        else:
            self._empty_streak = 0
            if best_color == self._candidate:
                self._streak += 1
            else:
                self._candidate = best_color
                self._streak = 1

            if self._streak >= self.confirm_frames and self._latched_color != best_color:
                self._latched_color = best_color
                confirmed_event = best_color

        return DetectionResult(
            color=best_color,
            area_pct=round(area_pct, 1),
            bbox=best_bbox,
            confirmed_event=confirmed_event,
        )

    def annotate_jpeg(
        self,
        jpeg_bytes: bytes,
        status_text: str = "",
    ) -> tuple[bytes, DetectionResult]:
        arr = np.frombuffer(jpeg_bytes, dtype=np.uint8)
        frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if frame is None:
            return jpeg_bytes, DetectionResult(None, 0.0, None, None)

        res = self.detect_bgr(frame)
        h, w = frame.shape[:2]
        x1, y1 = int(self.roi[0] * w), int(self.roi[1] * h)
        x2, y2 = int(self.roi[2] * w), int(self.roi[3] * h)

        # Draw ROI box
        cv2.rectangle(frame, (x1, y1), (x2, y2), (166, 161, 161), 1)

        if res.color and res.bbox:
            bx, by, bw, bh = res.bbox
            bgr = BGR_DRAW_COLORS[res.color]
            cv2.rectangle(frame, (bx, by), (bx + bw, by + bh), bgr, 2)
            label = f"{res.color.upper()} {res.area_pct:.1f}%"
            cv2.putText(
                frame,
                label,
                (bx, max(18, by - 6)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.55,
                bgr,
                2,
                cv2.LINE_AA,
            )

        if status_text:
            cv2.rectangle(frame, (8, 8), (min(w - 8, 290), 34), (20, 20, 21), -1)
            cv2.putText(
                frame,
                status_text,
                (14, 26),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.5,
                (237, 237, 237),
                1,
                cv2.LINE_AA,
            )

        ok, enc = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
        return (enc.tobytes() if ok else jpeg_bytes), res
