"""OpenCV HSV color detector for Red, Blue, and Yellow bottles inside a belt ROI."""

from __future__ import annotations

from dataclasses import dataclass
import threading
from typing import Literal

import cv2
import numpy as np

BottleColor = Literal["red", "blue", "yellow"]
HsvRangeList = list[list[list[int]]]  # [[[h_lo, s_lo, v_lo], [h_hi, s_hi, v_hi]], ...]

# HSV ranges in OpenCV convention (H: 0..179, S: 0..255, V: 0..255)
DEFAULT_HSV_RANGES: dict[BottleColor, HsvRangeList] = {
    "red": [
        [[0, 110, 60], [10, 255, 255]],
        [[170, 110, 60], [179, 255, 255]],
    ],
    "yellow": [
        [[20, 110, 80], [36, 255, 255]],
    ],
    "blue": [
        [[98, 110, 60], [132, 255, 255]],
    ],
}

BGR_DRAW_COLORS: dict[BottleColor, tuple[int, int, int]] = {
    "red": (77, 72, 229),     # #e5484d
    "blue": (235, 165, 60),   # crisp blue
    "yellow": (60, 169, 229), # #e5a93c
}

_MORPH_KERNEL = np.ones((5, 5), np.uint8)


def _clone_hsv_ranges(
    hsv_ranges: dict[BottleColor, HsvRangeList],
) -> dict[BottleColor, HsvRangeList]:
    return {
        color: [[list(bound) for bound in rng] for rng in ranges]
        for color, ranges in hsv_ranges.items()
    }


def _compile_hsv_ranges(
    hsv_ranges: dict[BottleColor, HsvRangeList],
) -> dict[BottleColor, list[tuple[np.ndarray, np.ndarray]]]:
    return {
        color: [
            (np.array(low, dtype=np.uint8), np.array(high, dtype=np.uint8))
            for low, high in ranges
        ]
        for color, ranges in hsv_ranges.items()
    }


def _roi_to_pixels(
    w: int,
    h: int,
    roi: tuple[float, float, float, float],
) -> tuple[int, int, int, int]:
    """Convert normalized ROI (x1, y1, x2, y2) to clamped pixel coordinates."""
    if w <= 0 or h <= 0:
        return (0, 0, 0, 0)
    x1 = max(0, min(w - 1, int(roi[0] * w)))
    y1 = max(0, min(h - 1, int(roi[1] * h)))
    x2 = max(x1 + 1, min(w, int(roi[2] * w)))
    y2 = max(y1 + 1, min(h, int(roi[3] * h)))
    return (x1, y1, x2, y2)


def apply_camera_flip(
    frame_bgr: np.ndarray,
    flip_h: bool = False,
    flip_v: bool = False,
) -> np.ndarray:
    """Flip a BGR frame horizontally and/or vertically."""
    if flip_h and flip_v:
        return cv2.flip(frame_bgr, -1)
    if flip_h:
        return cv2.flip(frame_bgr, 1)
    if flip_v:
        return cv2.flip(frame_bgr, 0)
    return frame_bgr


def sample_hsv_from_bgr(
    frame_bgr: np.ndarray,
    roi: tuple[float, float, float, float] = (0.25, 0.20, 0.75, 0.80),
) -> HsvRangeList:
    """Sample dominant bottle color from the center 50% of the ROI and return HSV range(s).

    Handles OpenCV Hue wrap-around near 0/179 (e.g. Red) automatically by returning
    two sub-ranges when the sampled hue band crosses 0/179.
    """
    h, w = frame_bgr.shape[:2]
    rx1, ry1, rx2, ry2 = _roi_to_pixels(w, h, roi)
    rw, rh = max(4, rx2 - rx1), max(4, ry2 - ry1)

    # Sample inner 50% patch centered inside ROI where the bottle sits
    sx1 = max(0, rx1 + rw // 4)
    sy1 = max(0, ry1 + rh // 4)
    sx2 = min(w, rx2 - rw // 4)
    sy2 = min(h, ry2 - rh // 4)
    patch = frame_bgr[sy1:max(sy1 + 2, sy2), sx1:max(sx1 + 2, sx2)]
    if patch.size == 0:
        raise ValueError("Not enough vivid color pixels in ROI to calibrate")

    blurred = cv2.GaussianBlur(patch, (5, 5), 0)
    hsv = cv2.cvtColor(blurred, cv2.COLOR_BGR2HSV).reshape(-1, 3)

    # Prefer colorful pixels (filter out dark/gray belt background)
    vivid = hsv[(hsv[:, 1] >= 35) & (hsv[:, 2] >= 35)]
    if len(vivid) < 10:
        raise ValueError("Not enough vivid color pixels in ROI to calibrate")
    pts = vivid

    # Circular mean for Hue in [0, 180)
    angles = pts[:, 0].astype(np.float64) * (2.0 * np.pi / 180.0)
    mean_angle = float(np.arctan2(np.mean(np.sin(angles)), np.mean(np.cos(angles))))
    if mean_angle < 0:
        mean_angle += 2.0 * np.pi
    center_h = int(round(mean_angle * 180.0 / (2.0 * np.pi))) % 180

    # Circular hue spread around center_h
    diffs = ((pts[:, 0].astype(np.int32) - center_h + 90) % 180) - 90
    h_margin = max(10, min(22, int(round(float(np.percentile(np.abs(diffs), 85)) + 6))))

    s_lo = max(30, int(round(float(np.percentile(pts[:, 1], 15)) - 35)))
    s_hi = min(255, int(round(float(np.percentile(pts[:, 1], 95)) + 35)))
    v_lo = max(30, int(round(float(np.percentile(pts[:, 2], 15)) - 40)))
    v_hi = min(255, int(round(float(np.percentile(pts[:, 2], 95)) + 45)))

    low_h = center_h - h_margin
    high_h = center_h + h_margin

    if low_h < 0:
        return [
            [[0, s_lo, v_lo], [min(179, high_h), s_hi, v_hi]],
            [[max(0, 180 + low_h), s_lo, v_lo], [179, s_hi, v_hi]],
        ]
    if high_h > 179:
        return [
            [[0, s_lo, v_lo], [min(179, high_h - 180), s_hi, v_hi]],
            [[max(0, low_h), s_lo, v_lo], [179, s_hi, v_hi]],
        ]
    return [[[low_h, s_lo, v_lo], [high_h, s_hi, v_hi]]]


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
        release_frames: int = 2,
        hsv_ranges: dict[BottleColor, HsvRangeList] | None = None,
        flip_h: bool = False,
        flip_v: bool = False,
    ) -> None:
        self._lock = threading.RLock()
        self.roi = tuple(float(v) for v in roi)  # type: ignore[assignment]
        self.min_area_pct = min_area_pct
        self.confirm_frames = confirm_frames
        self.release_frames = max(1, min(20, int(release_frames)))
        self.flip_h = bool(flip_h)
        self.flip_v = bool(flip_v)
        self.hsv_ranges: dict[BottleColor, HsvRangeList] = _clone_hsv_ranges(
            hsv_ranges if hsv_ranges is not None else DEFAULT_HSV_RANGES
        )
        self._compiled_hsv: dict[BottleColor, list[tuple[np.ndarray, np.ndarray]]] = (
            _compile_hsv_ranges(self.hsv_ranges)
        )

        self._candidate: BottleColor | None = None
        self._streak: int = 0
        self._latched_color: BottleColor | None = None
        self._empty_streak: int = 0

    def reset(self) -> None:
        with self._lock:
            self._candidate = None
            self._streak = 0
            self._latched_color = None
            self._empty_streak = 0

    def update_params(
        self,
        roi: tuple[float, float, float, float] | None = None,
        min_area_pct: float | None = None,
        confirm_frames: int | None = None,
        release_frames: int | None = None,
        hsv_ranges: dict[BottleColor, HsvRangeList] | None = None,
        flip_h: bool | None = None,
        flip_v: bool | None = None,
    ) -> None:
        with self._lock:
            if roi is not None:
                self.roi = tuple(float(v) for v in roi)  # type: ignore[assignment]
            if min_area_pct is not None:
                self.min_area_pct = max(0.5, min(50.0, float(min_area_pct)))
            if confirm_frames is not None:
                self.confirm_frames = max(1, min(30, int(confirm_frames)))
            if release_frames is not None:
                self.release_frames = max(1, min(20, int(release_frames)))
            if hsv_ranges is not None:
                cloned = _clone_hsv_ranges(hsv_ranges)
                self.hsv_ranges = cloned
                self._compiled_hsv = _compile_hsv_ranges(cloned)
            if flip_h is not None:
                self.flip_h = bool(flip_h)
            if flip_v is not None:
                self.flip_v = bool(flip_v)

    def _snapshot_params(
        self,
    ) -> tuple[
        tuple[float, float, float, float],
        float,
        int,
        int,
        dict[BottleColor, list[tuple[np.ndarray, np.ndarray]]],
        bool,
        bool,
    ]:
        with self._lock:
            return (
                self.roi,
                self.min_area_pct,
                self.confirm_frames,
                self.release_frames,
                self._compiled_hsv,
                self.flip_h,
                self.flip_v,
            )

    def flip_jpeg(self, jpeg_bytes: bytes) -> bytes:
        with self._lock:
            flip_h = self.flip_h
            flip_v = self.flip_v
        if not flip_h and not flip_v:
            return jpeg_bytes
        arr = np.frombuffer(jpeg_bytes, dtype=np.uint8)
        frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if frame is None:
            return jpeg_bytes
        flipped = apply_camera_flip(frame, flip_h, flip_v)
        ok, enc = cv2.imencode(".jpg", flipped, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
        return enc.tobytes() if ok else jpeg_bytes

    def _detect_bgr_with_snapshot(
        self,
        frame_bgr: np.ndarray,
        *,
        roi: tuple[float, float, float, float],
        min_area_pct: float,
        confirm_frames: int,
        release_frames: int,
        compiled_hsv: dict[BottleColor, list[tuple[np.ndarray, np.ndarray]]],
        update_state: bool = True,
        return_mask_color: BottleColor | None = None,
    ) -> tuple[DetectionResult, np.ndarray | None]:
        h, w = frame_bgr.shape[:2]
        x1, y1, x2, y2 = _roi_to_pixels(w, h, roi)

        roi_img = frame_bgr[y1:y2, x1:x2]
        roi_area = float((x2 - x1) * (y2 - y1))
        if roi_area <= 0:
            return DetectionResult(None, 0.0, None, None), None

        blurred = cv2.GaussianBlur(roi_img, (5, 5), 0)
        hsv = cv2.cvtColor(blurred, cv2.COLOR_BGR2HSV)

        best_color: BottleColor | None = None
        best_area = 0.0
        best_bbox: tuple[int, int, int, int] | None = None
        requested_mask: np.ndarray | None = None

        for color, ranges in compiled_hsv.items():
            mask = np.zeros(hsv.shape[:2], dtype=np.uint8)
            for low_arr, high_arr in ranges:
                mask = cv2.bitwise_or(mask, cv2.inRange(hsv, low_arr, high_arr))
            mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, _MORPH_KERNEL)
            mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, _MORPH_KERNEL)

            if return_mask_color is not None and color == return_mask_color:
                requested_mask = mask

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
        if best_color is None or area_pct < min_area_pct:
            best_color = None
            best_bbox = None
            area_pct = 0.0

        # Debounce & per-bottle latch so one bottle triggers once until it exits ROI
        confirmed_event: BottleColor | None = None
        if update_state:
            with self._lock:
                if best_color is None:
                    self._candidate = None
                    self._streak = 0
                    self._empty_streak += 1
                    if self._empty_streak >= release_frames:
                        self._latched_color = None
                else:
                    self._empty_streak = 0
                    if best_color == self._candidate:
                        self._streak += 1
                    else:
                        self._candidate = best_color
                        self._streak = 1

                    if self._streak >= confirm_frames and self._latched_color != best_color:
                        self._latched_color = best_color
                        confirmed_event = best_color

        return (
            DetectionResult(
                color=best_color,
                area_pct=round(area_pct, 1),
                bbox=best_bbox,
                confirmed_event=confirmed_event,
            ),
            requested_mask,
        )

    def detect_bgr(
        self,
        frame_bgr: np.ndarray,
        *,
        update_state: bool = True,
        return_mask_color: BottleColor | None = None,
    ) -> DetectionResult:
        roi, min_area_pct, confirm_frames, release_frames, compiled_hsv, _, _ = self._snapshot_params()
        res, _ = self._detect_bgr_with_snapshot(
            frame_bgr,
            roi=roi,
            min_area_pct=min_area_pct,
            confirm_frames=confirm_frames,
            release_frames=release_frames,
            compiled_hsv=compiled_hsv,
            update_state=update_state,
            return_mask_color=return_mask_color,
        )
        return res

    def detect_jpeg(self, jpeg_bytes: bytes) -> DetectionResult:
        """Decode, apply configured flips, and run stateful bottle detection (no overlay drawing)."""
        roi, min_area_pct, confirm_frames, release_frames, compiled_hsv, flip_h, flip_v = self._snapshot_params()
        arr = np.frombuffer(jpeg_bytes, dtype=np.uint8)
        frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if frame is None:
            return DetectionResult(None, 0.0, None, None)
        frame = apply_camera_flip(frame, flip_h, flip_v)
        res, _ = self._detect_bgr_with_snapshot(
            frame,
            roi=roi,
            min_area_pct=min_area_pct,
            confirm_frames=confirm_frames,
            release_frames=release_frames,
            compiled_hsv=compiled_hsv,
            update_state=True,
        )
        return res

    def annotate_jpeg(
        self,
        jpeg_bytes: bytes,
        status_text: str = "",
        mask_color: BottleColor | None = None,
        *,
        update_state: bool = True,
    ) -> tuple[bytes, DetectionResult]:
        roi, min_area_pct, confirm_frames, release_frames, compiled_hsv, flip_h, flip_v = self._snapshot_params()
        arr = np.frombuffer(jpeg_bytes, dtype=np.uint8)
        frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if frame is None:
            return jpeg_bytes, DetectionResult(None, 0.0, None, None)

        frame = apply_camera_flip(frame, flip_h, flip_v)
        res, mask = self._detect_bgr_with_snapshot(
            frame,
            roi=roi,
            min_area_pct=min_area_pct,
            confirm_frames=confirm_frames,
            release_frames=release_frames,
            compiled_hsv=compiled_hsv,
            update_state=update_state,
            return_mask_color=mask_color,
        )
        h, w = frame.shape[:2]
        x1, y1, x2, y2 = _roi_to_pixels(w, h, roi)

        # Optional high-contrast HSV mask preview inside ROI for visual calibration
        if mask_color is not None and mask is not None and x2 > x1 and y2 > y1:
            roi_img = frame[y1:y2, x1:x2]
            darkened = cv2.convertScaleAbs(roi_img, alpha=0.22)
            highlight = np.full_like(roi_img, BGR_DRAW_COLORS[mask_color], dtype=np.uint8)
            blended_match = cv2.addWeighted(roi_img, 0.45, highlight, 0.55, 0)
            composited = np.where(mask[:, :, None] > 0, blended_match, darkened)
            frame[y1:y2, x1:x2] = composited

        # Draw outer ROI box + subtle inner sample patch guide
        cv2.rectangle(frame, (x1, y1), (x2, y2), (166, 161, 161), 1)
        rw, rh = x2 - x1, y2 - y1
        cv2.rectangle(
            frame,
            (x1 + rw // 4, y1 + rh // 4),
            (x2 - rw // 4, y2 - rh // 4),
            (110, 110, 116),
            1,
        )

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
            cv2.rectangle(frame, (8, 8), (min(w - 8, 310), 34), (20, 20, 21), -1)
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
