import asyncio
from pathlib import Path

import cv2
import numpy as np
import pytest

from app.automation.config_store import AutomationConfig, GateTimingConfig
from app.automation.engine import AutomationEngine
from app.drivers.mock_driver import MockArmDriver
from app.vision.color_detector import BottleColorDetector


def _make_bottle_frame(bgr: tuple[int, int, int] | None) -> np.ndarray:
    frame = np.full((240, 320, 3), (20, 20, 20), dtype=np.uint8)
    if bgr is not None:
        # Draw bottle rectangle right inside the default central ROI
        cv2.rectangle(frame, (120, 70), (200, 170), bgr, -1)
    return frame


@pytest.mark.parametrize(
    ("expected", "bgr"),
    [
        ("red", (20, 20, 230)),
        ("blue", (230, 60, 20)),
        ("yellow", (20, 220, 230)),
    ],
)
def test_color_detector_identifies_and_debounces_bottle(
    expected: str, bgr: tuple[int, int, int]
) -> None:
    detector = BottleColorDetector(confirm_frames=3, min_area_pct=4.0)
    frame = _make_bottle_frame(bgr)

    # First two frames detect color but do not confirm event yet
    r1 = detector.detect_bgr(frame)
    r2 = detector.detect_bgr(frame)
    assert r1.color == expected and r1.confirmed_event is None
    assert r2.color == expected and r2.confirmed_event is None

    # Third consecutive frame confirms once
    r3 = detector.detect_bgr(frame)
    assert r3.confirmed_event == expected

    # Fourth frame stays latched (no duplicate trigger for same bottle)
    r4 = detector.detect_bgr(frame)
    assert r4.confirmed_event is None

    # Empty frames clear latch
    empty = _make_bottle_frame(None)
    for _ in range(3):
        detector.detect_bgr(empty)
    r5 = detector.detect_bgr(frame)
    assert r5.color == expected


def test_sorting_mode_opens_and_closes_gate_and_counts() -> None:
    async def _run() -> None:
        driver = MockArmDriver()
        await driver.connect()
        cfg = AutomationConfig(
            mode="sorting",
            gates={
                "red": GateTimingConfig(travel_delay_s=0.02, hold_duration_s=0.2, closed_angle=0.0, open_angle=70.0),
                "blue": GateTimingConfig(travel_delay_s=0.02, hold_duration_s=0.2),
                "yellow": GateTimingConfig(travel_delay_s=0.02, hold_duration_s=0.2),
            },
        )
        engine = AutomationEngine(get_driver=lambda: driver, get_camera=lambda: None, config=cfg)
        await engine.start()
        assert driver.belt_running is True

        await engine.handle_detected_bottle("red")
        await asyncio.sleep(0.08)
        assert driver.gates["red"] == 70.0  # Gate opened

        await asyncio.sleep(0.25)
        assert driver.gates["red"] == 0.0   # Gate closed after hold
        assert engine.counts["red"] == 1

        await engine.stop()
        assert driver.belt_running is False
        await driver.disconnect()

    asyncio.run(_run())


def test_arm_pick_mode_pauses_belt_picks_and_resumes() -> None:
    async def _run() -> None:
        driver = MockArmDriver()
        await driver.connect()
        cfg = AutomationConfig(
            mode="arm_pick",
            pick_align_delay_s=0.02,
            arm_speed_dps=180.0,
        )
        engine = AutomationEngine(get_driver=lambda: driver, get_camera=lambda: None, config=cfg)
        await engine.start()
        assert driver.belt_running is True

        await engine.handle_detected_bottle("blue")
        await asyncio.sleep(0.15)
        assert driver.belt_running is False  # Belt paused during arm pick

        # Wait for fast mock pick-and-place sequence to complete
        deadline = asyncio.get_running_loop().time() + 8.0
        while engine.counts["blue"] == 0 and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.05)

        assert engine.counts["blue"] == 1
        assert driver.belt_running is True   # Belt resumed after drop & home

        await engine.stop()
        await driver.disconnect()

    asyncio.run(_run())


def test_sample_hsv_calibration_detects_sampled_color() -> None:
    from app.vision.color_detector import sample_hsv_from_bgr

    # Synthetic deep-red bottle (wraps around Hue 0/179)
    red_frame = _make_bottle_frame((15, 18, 210))
    sampled_red = sample_hsv_from_bgr(red_frame)
    assert len(sampled_red) >= 1

    detector = BottleColorDetector(
        confirm_frames=1,
        min_area_pct=4.0,
        hsv_ranges={"red": sampled_red, "blue": [[[100, 200, 200], [120, 255, 255]]], "yellow": [[[25, 200, 200], [32, 255, 255]]]},
    )
    res = detector.detect_bgr(red_frame)
    assert res.color == "red"
    assert res.confirmed_event == "red"
