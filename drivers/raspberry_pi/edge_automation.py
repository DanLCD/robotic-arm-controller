"""Autonomous on-Raspberry-Pi bottle color classification & sorting engine.

Runs locally on the Pi directly against PiCameraStreamer + PiConveyorController
so sorting continues uninterrupted even if Ethernet/Wi-Fi or the PC disconnects.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Literal

from color_detector import (
    OPENCV_AVAILABLE,
    BottleColor,
    BottleColorDetector,
    copy_default_hsv,
    sample_hsv_from_bgr,
)
from config import CAMERA_FPS, SORTING_SERVOS, TB6600_DEFAULT_HZ

logger = logging.getLogger(__name__)

EDGE_CONFIG_PATH = Path(__file__).resolve().parent / "pi_automation_config.json"
EdgeMode = Literal["sorting", "detect_only"]


def default_edge_config() -> dict[str, Any]:
    return {
        "auto_start_on_boot": False,
        "mode": "sorting",
        "belt_speed_hz": TB6600_DEFAULT_HZ,
        "belt_invert": False,
        "roi": [0.25, 0.20, 0.75, 0.80],
        "min_area_pct": 4.0,
        "confirm_frames": 4,
        "gates": {
            "red": {"travel_delay_s": 0.5, "hold_duration_s": 1.5, "closed_angle": 0.0, "open_angle": 65.0},
            "blue": {"travel_delay_s": 1.4, "hold_duration_s": 1.5, "closed_angle": 0.0, "open_angle": 65.0},
            "yellow": {"travel_delay_s": 2.3, "hold_duration_s": 1.5, "closed_angle": 0.0, "open_angle": 65.0},
        },
        "hsv_ranges": copy_default_hsv(),
    }


class PiEdgeAutomation:
    """Autonomous color classification & conveyor sorting engine running on the Pi."""

    def __init__(
        self,
        camera: Any,
        conveyor: Any,
        *,
        config_path: Path = EDGE_CONFIG_PATH,
        on_bottle_detected: Callable[[BottleColor, float], Awaitable[None]] | None = None,
    ) -> None:
        self._camera = camera
        self._conveyor = conveyor
        self._config_path = config_path
        self._on_bottle_detected = on_bottle_detected

        self.config: dict[str, Any] = self._load_config()
        self.detector = BottleColorDetector(
            roi=tuple(self.config["roi"]),  # type: ignore[arg-type]
            min_area_pct=float(self.config["min_area_pct"]),
            confirm_frames=int(self.config["confirm_frames"]),
            hsv_ranges=self.config["hsv_ranges"],
        )

        self.running: bool = False
        self.mode: EdgeMode = self.config.get("mode", "sorting")
        self.phase: str = "Idle"
        self.last_detected_color: BottleColor | None = None
        self.counts: dict[BottleColor, int] = {"red": 0, "blue": 0, "yellow": 0}

        self._vision_task: asyncio.Task[None] | None = None
        self._gate_tasks: set[asyncio.Task[None]] = set()
        self._last_frame_seq: int = -1

    def _load_config(self) -> dict[str, Any]:
        cfg = default_edge_config()
        if not self._config_path.exists():
            return cfg
        try:
            loaded = json.loads(self._config_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                self._merge_config(cfg, loaded)
        except Exception as exc:
            logger.warning("Could not load %s (%s); using defaults.", self._config_path, exc)
        return cfg

    def _save_config(self) -> None:
        try:
            self._config_path.write_text(json.dumps(self.config, indent=2), encoding="utf-8")
        except Exception as exc:
            logger.warning("Could not save %s: %s", self._config_path, exc)

    @staticmethod
    def _merge_config(dst: dict[str, Any], patch: dict[str, Any]) -> None:
        if "auto_start_on_boot" in patch:
            dst["auto_start_on_boot"] = bool(patch["auto_start_on_boot"])
        if patch.get("mode") in ("sorting", "detect_only"):
            dst["mode"] = patch["mode"]
        if "belt_speed_hz" in patch:
            dst["belt_speed_hz"] = max(100, min(3000, int(patch["belt_speed_hz"])))
        if "belt_invert" in patch:
            dst["belt_invert"] = bool(patch["belt_invert"])
        if isinstance(patch.get("roi"), list) and len(patch["roi"]) == 4:
            dst["roi"] = [round(max(0.0, min(1.0, float(v))), 3) for v in patch["roi"]]
        if "min_area_pct" in patch:
            dst["min_area_pct"] = max(0.5, min(50.0, float(patch["min_area_pct"])))
        if "confirm_frames" in patch:
            dst["confirm_frames"] = max(1, min(20, int(patch["confirm_frames"])))
        if isinstance(patch.get("gates"), dict):
            for color in ("red", "blue", "yellow"):
                if color in patch["gates"] and isinstance(patch["gates"][color], dict):
                    g = patch["gates"][color]
                    target = dst["gates"][color]
                    for field, lo, hi in (
                        ("travel_delay_s", 0.0, 30.0),
                        ("hold_duration_s", 0.0, 15.0),
                        ("closed_angle", 0.0, 180.0),
                        ("open_angle", 0.0, 180.0),
                    ):
                        if field in g:
                            target[field] = round(max(lo, min(hi, float(g[field]))), 2)
        if isinstance(patch.get("hsv_ranges"), dict):
            for color in ("red", "blue", "yellow"):
                if color in patch["hsv_ranges"] and isinstance(patch["hsv_ranges"][color], list):
                    dst["hsv_ranges"][color] = patch["hsv_ranges"][color]

    def apply_boot_conveyor_settings(self) -> None:
        """Apply persisted belt_invert and gate closed angles to PiConveyorController."""
        self._conveyor.set_belt_invert(bool(self.config.get("belt_invert", False)))
        closed = {
            c: float(self.config["gates"][c]["closed_angle"])
            for c in SORTING_SERVOS
            if c in self.config["gates"]
        }
        if closed:
            self._conveyor.update_gate_defaults(closed)

    def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        self._merge_config(self.config, patch)
        self.detector.update_params(
            roi=tuple(self.config["roi"]),  # type: ignore[arg-type]
            min_area_pct=float(self.config["min_area_pct"]),
            confirm_frames=int(self.config["confirm_frames"]),
            hsv_ranges=self.config["hsv_ranges"],
        )
        if "belt_invert" in patch:
            self._conveyor.set_belt_invert(bool(self.config["belt_invert"]))
        if "gates" in patch:
            closed = {
                c: float(self.config["gates"][c]["closed_angle"])
                for c in SORTING_SERVOS
                if c in self.config["gates"]
            }
            if closed:
                self._conveyor.update_gate_defaults(closed)
        self._save_config()
        return self.get_state()

    def reset_counts(self) -> dict[str, Any]:
        self.counts = {"red": 0, "blue": 0, "yellow": 0}
        return self.get_state()

    def reset_colors(self) -> dict[str, Any]:
        self.config["hsv_ranges"] = copy_default_hsv()
        self.detector.update_params(hsv_ranges=self.config["hsv_ranges"])
        self.detector.reset()
        self._save_config()
        return self.get_state()

    def _get_bgr_frame(self):
        bgr, _ = self._camera.get_latest_bgr()
        if bgr is not None:
            return bgr
        raw_jpeg = self._camera.get_latest_frame()
        if raw_jpeg is not None and OPENCV_AVAILABLE:
            import cv2  # type: ignore[import-not-found]
            import numpy as np  # type: ignore[import-not-found]

            arr = np.frombuffer(raw_jpeg, dtype=np.uint8)
            return cv2.imdecode(arr, cv2.IMREAD_COLOR)
        return None

    def calibrate_color(self, color: BottleColor) -> list[list[list[int]]]:
        if color not in ("red", "blue", "yellow"):
            raise ValueError(f"Unknown color: {color}")
        if not OPENCV_AVAILABLE:
            raise RuntimeError("python3-opencv is not installed on the Pi (run ./install_pi.sh)")
        frame = self._get_bgr_frame()
        if frame is None:
            raise RuntimeError("No camera frame available on the Raspberry Pi")
        sampled = sample_hsv_from_bgr(frame, roi=tuple(self.config["roi"]))  # type: ignore[arg-type]
        self.config["hsv_ranges"][color] = sampled
        self.detector.update_params(hsv_ranges=self.config["hsv_ranges"])
        self.detector.reset()
        self._save_config()
        return sampled

    async def start(self, mode: EdgeMode | None = None) -> dict[str, Any]:
        if not OPENCV_AVAILABLE:
            raise RuntimeError("python3-opencv is not installed on the Pi (run ./install_pi.sh)")
        if mode in ("sorting", "detect_only"):
            self.mode = mode
            self.config["mode"] = mode
        else:
            self.mode = self.config.get("mode", "sorting")

        if self.running:
            return self.get_state()

        self.running = True
        self.detector.reset()
        self._last_frame_seq = -1
        self.phase = "Scanning (Pi)" if self.mode == "sorting" else "Detecting (Pi -> PC)"

        for color in ("red", "blue", "yellow"):
            self._conveyor.set_gate(color, float(self.config["gates"][color]["closed_angle"]))

        self._conveyor.set_belt(
            running=True,
            speed_hz=int(self.config["belt_speed_hz"]),
            direction=1,
        )
        self._vision_task = asyncio.create_task(self._vision_loop())
        logger.info("PiEdgeAutomation started in '%s' mode.", self.mode)
        return self.get_state()

    async def stop(self) -> dict[str, Any]:
        self.running = False
        self.phase = "Idle"

        task = self._vision_task
        self._vision_task = None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        for gt in list(self._gate_tasks):
            gt.cancel()
        if self._gate_tasks:
            await asyncio.gather(*self._gate_tasks, return_exceptions=True)
            self._gate_tasks.clear()

        self._conveyor.set_belt(
            running=False,
            speed_hz=int(self.config["belt_speed_hz"]),
            direction=1,
        )
        for color in ("red", "blue", "yellow"):
            self._conveyor.set_gate(color, float(self.config["gates"][color]["closed_angle"]))
        logger.info("PiEdgeAutomation stopped.")
        return self.get_state()

    async def estop(self) -> None:
        await self.stop()
        self._conveyor.estop()

    def _track_gate_task(self, task: asyncio.Task[None]) -> None:
        self._gate_tasks.add(task)
        task.add_done_callback(self._gate_tasks.discard)

    async def _run_sorting_gate(self, color: BottleColor) -> None:
        gate_cfg = self.config["gates"][color]
        try:
            self.phase = f"Detected {color} — waiting {gate_cfg['travel_delay_s']:.1f}s"
            await asyncio.sleep(float(gate_cfg["travel_delay_s"]))
            if not self.running:
                return
            self.phase = f"Diverting {color}"
            self._conveyor.set_gate(color, float(gate_cfg["open_angle"]))
            await asyncio.sleep(float(gate_cfg["hold_duration_s"]))
            self._conveyor.set_gate(color, float(gate_cfg["closed_angle"]))
            self.counts[color] += 1
            if self.running:
                self.phase = "Scanning (Pi)"
        except asyncio.CancelledError:
            self._conveyor.set_gate(color, float(gate_cfg["closed_angle"]))
            raise

    async def handle_detected_bottle(self, color: BottleColor, area_pct: float = 0.0) -> None:
        if not self.running:
            return
        self.last_detected_color = color
        if self.mode == "sorting":
            self._track_gate_task(asyncio.create_task(self._run_sorting_gate(color)))
        if self._on_bottle_detected is not None:
            try:
                await self._on_bottle_detected(color, area_pct)
            except Exception as exc:
                logger.debug("on_bottle_detected callback error: %s", exc)

    async def _vision_loop(self) -> None:
        interval = 1.0 / max(1, CAMERA_FPS)
        while self.running:
            bgr, seq = self._camera.get_latest_bgr()
            if bgr is not None and seq != self._last_frame_seq:
                self._last_frame_seq = seq
                res = self.detector.detect_bgr(bgr)
                if res.confirmed_event is not None:
                    await self.handle_detected_bottle(res.confirmed_event, res.area_pct)
            await asyncio.sleep(interval)

    def get_state(self) -> dict[str, Any]:
        conv = self._conveyor.get_state()
        return {
            "running": self.running,
            "mode": self.mode,
            "phase": self.phase,
            "last_detected_color": self.last_detected_color,
            "counts": dict(self.counts),
            "opencv_available": OPENCV_AVAILABLE,
            "camera_available": self._camera.is_available,
            "belt_running": conv["belt_running"],
            "belt_speed_hz": conv["belt_speed_hz"],
            "belt_direction": conv["belt_direction"],
            "belt_invert": conv["belt_invert"],
            "gates": conv["gates"],
            "config": self.config,
        }
