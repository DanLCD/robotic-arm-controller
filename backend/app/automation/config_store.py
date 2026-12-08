"""Persistent configuration store for conveyor automation, gate timings, and arm poses."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from app.config import JointConfig, factory_joints
from app.vision.color_detector import DEFAULT_HSV_RANGES, HsvRangeList

AutomationMode = Literal["sorting", "arm_pick"]
BottleColor = Literal["red", "blue", "yellow"]

CONFIG_PATH = Path(__file__).resolve().parents[2] / "data" / "automation_config.json"


class GateTimingConfig(BaseModel):
    travel_delay_s: float = Field(default=0.8, ge=0.0, le=30.0)
    hold_duration_s: float = Field(default=1.5, ge=0.0, le=15.0)
    closed_angle: float = Field(default=0.0, ge=0.0, le=180.0)
    open_angle: float = Field(default=65.0, ge=0.0, le=180.0)


class ArmPickPoses(BaseModel):
    pick_approach: list[float] = Field(default_factory=lambda: [90.0, 115.0, 140.0, 45.0, 90.0, 75.0])
    pick_grasp: list[float] = Field(default_factory=lambda: [90.0, 100.0, 125.0, 55.0, 90.0, 75.0])
    safe_lift: list[float] = Field(default_factory=lambda: [90.0, 130.0, 165.0, 20.0, 90.0, 180.0])
    drop_red: list[float] = Field(default_factory=lambda: [45.0, 110.0, 135.0, 45.0, 90.0, 180.0])
    drop_blue: list[float] = Field(default_factory=lambda: [135.0, 110.0, 135.0, 45.0, 90.0, 180.0])
    drop_yellow: list[float] = Field(default_factory=lambda: [165.0, 110.0, 135.0, 45.0, 90.0, 180.0])


class AutomationConfig(BaseModel):
    mode: AutomationMode = "sorting"
    run_on_pi: bool = False
    auto_start_on_pi_boot: bool = False
    belt_invert: bool = False
    belt_speed_hz: int = Field(default=800, ge=100, le=3000)
    roi: list[float] = Field(default_factory=lambda: [0.25, 0.20, 0.75, 0.80])
    min_area_pct: float = Field(default=4.0, ge=0.5, le=50.0)
    confirm_frames: int = Field(default=4, ge=1, le=20)
    pick_align_delay_s: float = Field(default=0.3, ge=0.0, le=10.0)
    arm_speed_dps: float = Field(default=60.0, ge=10.0, le=180.0)
    grasp_angle: float = Field(default=180.0, ge=75.0, le=180.0)
    release_angle: float = Field(default=75.0, ge=75.0, le=180.0)
    gates: dict[BottleColor, GateTimingConfig] = Field(
        default_factory=lambda: {
            "red": GateTimingConfig(travel_delay_s=0.5, hold_duration_s=1.5),
            "blue": GateTimingConfig(travel_delay_s=1.4, hold_duration_s=1.5),
            "yellow": GateTimingConfig(travel_delay_s=2.3, hold_duration_s=1.5),
        }
    )
    arm_poses: ArmPickPoses = Field(default_factory=ArmPickPoses)
    joints: list[JointConfig] = Field(default_factory=factory_joints)
    hsv_ranges: dict[BottleColor, HsvRangeList] = Field(
        default_factory=lambda: {
            k: [[list(bound) for bound in rng] for rng in ranges]
            for k, ranges in DEFAULT_HSV_RANGES.items()
        }
    )


def load_automation_config(path: Path = CONFIG_PATH) -> AutomationConfig:
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return AutomationConfig.model_validate(data)
        except Exception:
            pass
    return AutomationConfig()


def save_automation_config(cfg: AutomationConfig, path: Path = CONFIG_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(cfg.model_dump_json(indent=2), encoding="utf-8")
