"""Persistent configuration store for conveyor automation, gate timings, and arm poses."""

from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.config import JointConfig, factory_joints
from app.vision.color_detector import DEFAULT_HSV_RANGES, HsvRangeList

logger = logging.getLogger(__name__)

AutomationMode = Literal["sorting", "arm_pick"]
BottleColor = Literal["red", "blue", "yellow"]
PoseColorFilter = Literal["all", "red", "blue", "yellow"]

REQUIRED_COLORS: tuple[BottleColor, ...] = ("red", "blue", "yellow")

CONFIG_PATH = Path(__file__).resolve().parents[2] / "data" / "automation_config.json"
TEMPLATE_PATH = Path(__file__).resolve().parents[2] / "data" / "automation_config.default.json"


def _validate_pose_angles(angles: list[float], field_name: str) -> list[float]:
    if len(angles) != 6:
        raise ValueError(f"{field_name} must contain exactly 6 angles, got {len(angles)}")
    for idx, val in enumerate(angles):
        fval = float(val)
        if not math.isfinite(fval) or not (0.0 <= fval <= 180.0):
            raise ValueError(
                f"{field_name}[{idx}] must be a finite angle in [0.0, 180.0], got {val!r}"
            )
    return angles


class GateTimingConfig(BaseModel):
    travel_delay_s: float = Field(default=0.8, ge=0.0, le=30.0, allow_inf_nan=False)
    hold_duration_s: float = Field(default=1.5, ge=0.0, le=15.0, allow_inf_nan=False)
    closed_angle: float = Field(default=0.0, ge=0.0, le=180.0, allow_inf_nan=False)
    open_angle: float = Field(default=65.0, ge=0.0, le=180.0, allow_inf_nan=False)


class ArmPoseStep(BaseModel):
    id: str
    name: str
    angles: list[float] = Field(..., min_length=6, max_length=6)
    color: PoseColorFilter = "all"
    delay_after_s: float = Field(default=0.0, ge=0.0, le=15.0, allow_inf_nan=False)

    @field_validator("angles")
    @classmethod
    def _check_angles(cls, v: list[float]) -> list[float]:
        return _validate_pose_angles(v, "angles")


def default_arm_sequence() -> list[ArmPoseStep]:
    return [
        ArmPoseStep(id="pick_approach", name="Pick approach", angles=[90.0, 115.0, 140.0, 45.0, 90.0, 75.0], color="all"),
        ArmPoseStep(id="pick_grasp", name="Pick grasp", angles=[90.0, 100.0, 125.0, 55.0, 90.0, 180.0], color="all"),
        ArmPoseStep(id="safe_lift", name="Safe lift", angles=[90.0, 130.0, 165.0, 20.0, 90.0, 180.0], color="all"),
        ArmPoseStep(id="drop_red", name="Drop red", angles=[45.0, 110.0, 135.0, 45.0, 90.0, 75.0], color="red"),
        ArmPoseStep(id="drop_blue", name="Drop blue", angles=[135.0, 110.0, 135.0, 45.0, 90.0, 75.0], color="blue"),
        ArmPoseStep(id="drop_yellow", name="Drop yellow", angles=[165.0, 110.0, 135.0, 45.0, 90.0, 75.0], color="yellow"),
    ]


class AutomationConfig(BaseModel):
    mode: AutomationMode = "sorting"
    belt_speed_hz: int = Field(default=800, ge=100, le=3000)
    belt_invert: bool = False
    roi: list[float] = Field(default_factory=lambda: [0.25, 0.20, 0.75, 0.80])
    camera_flip_h: bool = False
    camera_flip_v: bool = False
    min_area_pct: float = Field(default=4.0, ge=0.5, le=50.0, allow_inf_nan=False)
    confirm_frames: int = Field(default=4, ge=1, le=20)
    release_frames: int = Field(default=2, ge=1, le=20)
    pick_align_delay_s: float = Field(default=0.3, ge=0.0, le=30.0, allow_inf_nan=False)
    arm_speed_dps: float = Field(default=60.0, ge=10.0, le=180.0, allow_inf_nan=False)
    gates: dict[BottleColor, GateTimingConfig] = Field(
        default_factory=lambda: {
            "red": GateTimingConfig(travel_delay_s=0.5, hold_duration_s=1.5),
            "blue": GateTimingConfig(travel_delay_s=1.4, hold_duration_s=1.5),
            "yellow": GateTimingConfig(travel_delay_s=2.3, hold_duration_s=1.5),
        }
    )
    arm_home_pose: list[float] = Field(
        default_factory=lambda: [90.0, 130.0, 180.0, 0.0, 90.0, 75.0],
        min_length=6,
        max_length=6,
    )
    arm_sequence: list[ArmPoseStep] = Field(default_factory=default_arm_sequence)
    joints: list[JointConfig] = Field(default_factory=factory_joints)
    hsv_ranges: dict[BottleColor, HsvRangeList] = Field(
        default_factory=lambda: {
            k: [[list(bound) for bound in rng] for rng in ranges]
            for k, ranges in DEFAULT_HSV_RANGES.items()
        }
    )

    @field_validator("roi")
    @classmethod
    def _check_roi(cls, v: list[float]) -> list[float]:
        if len(v) != 4:
            raise ValueError(f"roi must have 4 values [x1, y1, x2, y2], got {len(v)}")
        if not all(math.isfinite(float(x)) for x in v):
            raise ValueError("roi values must be finite")
        x1, y1, x2, y2 = (float(x) for x in v)
        if not (0.0 <= x1 < x2 <= 1.0 and 0.0 <= y1 < y2 <= 1.0):
            raise ValueError(
                f"roi must satisfy 0.0 <= x1 < x2 <= 1.0 and 0.0 <= y1 < y2 <= 1.0, got {v}"
            )
        return v

    @field_validator("gates")
    @classmethod
    def _check_gates(
        cls, v: dict[BottleColor, GateTimingConfig]
    ) -> dict[BottleColor, GateTimingConfig]:
        missing = [c for c in REQUIRED_COLORS if c not in v]
        if missing:
            raise ValueError(f"gates missing required color key(s): {missing}")
        return v

    @field_validator("hsv_ranges")
    @classmethod
    def _check_hsv_ranges(
        cls, v: dict[BottleColor, HsvRangeList]
    ) -> dict[BottleColor, HsvRangeList]:
        missing = [c for c in REQUIRED_COLORS if c not in v]
        if missing:
            raise ValueError(f"hsv_ranges missing required color key(s): {missing}")
        for color, ranges in v.items():
            if not ranges:
                raise ValueError(f"hsv_ranges[{color!r}] must contain at least one range")
            for idx, rng in enumerate(ranges):
                if len(rng) != 2 or len(rng[0]) != 3 or len(rng[1]) != 3:
                    raise ValueError(
                        f"hsv_ranges[{color!r}][{idx}] must be [[h_lo, s_lo, v_lo], [h_hi, s_hi, v_hi]]"
                    )
                (h_lo, s_lo, v_lo), (h_hi, s_hi, v_hi) = rng
                if not (0 <= h_lo <= h_hi <= 179):
                    raise ValueError(
                        f"hsv_ranges[{color!r}][{idx}] hue bounds must satisfy 0 <= h_lo <= h_hi <= 179"
                    )
                if not (0 <= s_lo <= s_hi <= 255):
                    raise ValueError(
                        f"hsv_ranges[{color!r}][{idx}] saturation bounds must satisfy 0 <= s_lo <= s_hi <= 255"
                    )
                if not (0 <= v_lo <= v_hi <= 255):
                    raise ValueError(
                        f"hsv_ranges[{color!r}][{idx}] value bounds must satisfy 0 <= v_lo <= v_hi <= 255"
                    )
        return v

    @field_validator("joints")
    @classmethod
    def _check_joints(cls, v: list[JointConfig]) -> list[JointConfig]:
        if len(v) != 6:
            raise ValueError(f"joints must contain exactly 6 items, got {len(v)}")
        return v

    @field_validator("arm_home_pose")
    @classmethod
    def _check_arm_home_pose(cls, v: list[float]) -> list[float]:
        return _validate_pose_angles(v, "arm_home_pose")


def load_automation_config(
    path: Path | None = None,
    template_path: Path | None = None,
) -> AutomationConfig:
    if path is None:
        path = CONFIG_PATH
    if template_path is None:
        template_path = TEMPLATE_PATH
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return AutomationConfig.model_validate(data)
        except Exception as exc:
            backup_path = path.with_name(f"{path.name}.corrupt.bak")
            logger.warning(
                "Corrupted automation config at %s (%s); backing up to %s and regenerating defaults",
                path,
                exc,
                backup_path,
            )
            try:
                os.replace(path, backup_path)
            except OSError as rename_exc:
                logger.warning("Could not back up corrupted config %s: %s", path, rename_exc)

    cfg = AutomationConfig()
    if template_path.exists():
        try:
            data = json.loads(template_path.read_text(encoding="utf-8"))
            cfg = AutomationConfig.model_validate(data)
        except Exception as exc:
            logger.warning("Failed to load automation config template %s: %s", template_path, exc)

    # Auto-create the untracked local settings file from the template
    try:
        save_automation_config(cfg, path)
    except Exception:
        pass
    return cfg


_CONFIG_WRITE_LOCK = threading.Lock()


def save_automation_config(cfg: AutomationConfig, path: Path | None = None) -> None:
    if path is None:
        path = CONFIG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = cfg.model_dump_json(indent=2) + "\n"
    tmp_path = path.with_name(f"{path.name}.tmp")
    with _CONFIG_WRITE_LOCK:
        for attempt in range(3):
            try:
                tmp_path.write_text(payload, encoding="utf-8")
                os.replace(tmp_path, path)
                return
            except PermissionError:
                if attempt == 2:
                    raise
                time.sleep(0.05)
