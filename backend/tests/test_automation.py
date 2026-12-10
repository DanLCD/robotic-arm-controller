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

    ok, enc = cv2.imencode(".jpg", red_frame)
    assert ok
    masked_jpeg, masked_res = detector.annotate_jpeg(enc.tobytes(), status_text="Mask: red", mask_color="red")
    assert masked_jpeg.startswith(b"\xff\xd8")
    assert masked_res.color == "red"


def test_settings_api_updates_limits_home_inversion_gates_and_belt() -> None:
    from fastapi.testclient import TestClient
    from app.drivers.base import clamp_angles
    from app.main import app

    with TestClient(app) as client:
        orig = client.get("/api/settings").json()
        assert len(orig["joints"]) == 6
        assert orig["belt_speed_hz"] >= 100

        modified = {
            "joints": [dict(j) for j in orig["joints"]],
            "gates": {k: dict(v) for k, v in orig["gates"].items()},
            "belt_speed_hz": 1250,
        }
        modified["joints"][1]["min_angle"] = 20.0
        modified["joints"][1]["max_angle"] = 160.0
        modified["joints"][1]["home_angle"] = 100.0
        modified["joints"][1]["inverted"] = False
        modified["gates"]["red"]["open_angle"] = 85.0
        modified["gates"]["red"]["closed_angle"] = 5.0

        put_res = client.put("/api/settings", json=modified)
        assert put_res.status_code == 200
        saved = put_res.json()
        assert saved["belt_speed_hz"] == 1250
        assert saved["joints"][1]["min_angle"] == 20.0
        assert saved["joints"][1]["inverted"] is False
        assert saved["gates"]["red"]["open_angle"] == 85.0
        assert saved["gates"]["red"]["closed_angle"] == 5.0

        # Enable Reverse default belt direction and verify Automation starts in Reverse (-1)
        rev_payload = {
            "joints": [dict(j) for j in saved["joints"]],
            "gates": saved["gates"],
            "belt_speed_hz": saved["belt_speed_hz"],
            "belt_invert": True,
        }
        rev_res = client.put("/api/settings", json=rev_payload)
        assert rev_res.status_code == 200
        assert rev_res.json()["belt_invert"] is True

        # Starting automation must use the saved custom closed_angle (5.0°) and Reverse (-1)
        start_state = client.post("/api/automation/start").json()
        assert start_state["gates"]["red"] == 5.0
        assert start_state["belt_direction"] == -1
        assert start_state["config"]["gates"]["red"]["open_angle"] == 85.0
        client.post("/api/automation/stop")

        # Verify live clamp_angles enforces updated J1 limits
        clamped = clamp_angles([90, 5, 90, 90, 90, 90])
        assert clamped[1] == 20.0

        # Invalid min > max should be rejected (422 from Pydantic model_validator)
        bad = {
            "joints": [dict(j) for j in saved["joints"]],
            "gates": saved["gates"],
            "belt_speed_hz": 800,
        }
        bad["joints"][0]["min_angle"] = 150.0
        bad["joints"][0]["max_angle"] = 30.0
        assert client.put("/api/settings", json=bad).status_code == 422

        # Reset restores factory defaults cleanly
        reset_res = client.post("/api/settings/reset")
        assert reset_res.status_code == 200
        reset_data = reset_res.json()
        assert reset_data["joints"][1]["min_angle"] == 0.0
        assert reset_data["joints"][1]["inverted"] is True
        assert reset_data["belt_speed_hz"] == 800
        assert reset_data["belt_invert"] is False


def test_arm_sequence_custom_order_delay_teach_and_color_filter() -> None:
    import time
    from app.automation.config_store import ArmPoseStep

    async def _run() -> None:
        recorded_moves: list[list[float]] = []

        class RecordingMockDriver(MockArmDriver):
            async def set_joints(self, angles: list[float], speed_dps: float) -> None:
                recorded_moves.append(list(angles))
                await super().set_joints(angles, speed_dps)

        driver = RecordingMockDriver()
        await driver.connect()

        seq = [
            ArmPoseStep(id="step_a", name="Hover", angles=[80.0, 120.0, 150.0, 30.0, 90.0, 75.0], color="all"),
            ArmPoseStep(id="step_red", name="Red bin", angles=[40.0, 110.0, 130.0, 45.0, 90.0, 75.0], color="red"),
            ArmPoseStep(id="step_blue", name="Blue bin", angles=[140.0, 110.0, 130.0, 45.0, 90.0, 75.0], color="blue"),
        ]
        cfg = AutomationConfig(
            mode="arm_pick",
            pick_align_delay_s=0.15,
            arm_speed_dps=180.0,
            arm_sequence=seq,
        )
        engine = AutomationEngine(get_driver=lambda: driver, get_camera=lambda: None, config=cfg)

        # Teach special arm_home pose
        await driver.set_joints([95.0, 128.0, 170.0, 10.0, 90.0, 75.0], 180.0)
        await asyncio.sleep(0.35)
        taught_home = engine.teach_pose("arm_home")
        assert taught_home[0] == 95.0
        assert engine.config.arm_home_pose[0] == 95.0

        # Test special arm_home pose
        recorded_moves.clear()
        await engine.test_pose("arm_home")
        assert recorded_moves[-1][0] == 95.0

        # Teach custom pose updates step_a angles
        await driver.set_joints([85.0, 125.0, 145.0, 35.0, 90.0, 80.0], 180.0)
        await asyncio.sleep(0.35)
        taught = engine.teach_pose("step_a")
        assert taught[0] == 85.0
        assert engine.config.arm_sequence[0].angles[0] == 85.0

        # Test custom pose moves to step_blue
        recorded_moves.clear()
        await engine.test_pose("step_blue")
        assert recorded_moves[-1] == [140.0, 110.0, 130.0, 45.0, 90.0, 75.0]

        # start() immediately moves to custom arm_home_pose
        recorded_moves.clear()
        await engine.start()
        assert recorded_moves[0][0] == 95.0

        # Run arm_pick for 'blue': respects pick_align_delay_s, executes step_a -> step_blue -> arm_home_pose
        recorded_moves.clear()
        t0 = time.monotonic()
        await engine.handle_detected_bottle("blue")
        # Wait until sequence completes
        for _ in range(80):
            if engine.counts["blue"] == 1:
                break
            await asyncio.sleep(0.05)
        elapsed = time.monotonic() - t0
        assert engine.counts["blue"] == 1
        assert elapsed >= 0.14  # respected pick_align_delay_s
        # Sequence plays step_a -> step_blue -> arm_home_pose (skipping step_red, NOT replaying home first)
        assert recorded_moves[0][0] == 85.0
        assert recorded_moves[1] == [140.0, 110.0, 130.0, 45.0, 90.0, 75.0]
        assert recorded_moves[2][0] == 95.0
        assert [40.0, 110.0, 130.0, 45.0, 90.0, 75.0] not in recorded_moves

        await engine.stop()
        await driver.disconnect()

    asyncio.run(_run())


def test_camera_flip_and_roi_settings_apply_to_detection_and_feed() -> None:
    from fastapi.testclient import TestClient
    from app.main import app

    # Place a red bottle on the LEFT side (x = 10..90 of 320px)
    frame = np.full((240, 320, 3), (20, 20, 20), dtype=np.uint8)
    cv2.rectangle(frame, (10, 60), (90, 180), (20, 20, 230), -1)
    ok, enc = cv2.imencode(".jpg", frame)
    assert ok
    raw_jpeg = enc.tobytes()

    # ROI on the RIGHT side (0.65..0.98): without flip_h, bottle is NOT detected
    det_normal = BottleColorDetector(roi=(0.65, 0.2, 0.98, 0.8), confirm_frames=1, flip_h=False)
    _, res_normal = det_normal.annotate_jpeg(raw_jpeg)
    assert res_normal.color is None

    # With flip_h=True, the left-side bottle mirrors into the right-side ROI and IS detected!
    det_flipped = BottleColorDetector(roi=(0.65, 0.2, 0.98, 0.8), confirm_frames=1, flip_h=True)
    _, res_flipped = det_flipped.annotate_jpeg(raw_jpeg)
    assert res_flipped.color == "red"

    # flip_jpeg() mirrors pixel content horizontally
    flipped_bytes = det_flipped.flip_jpeg(raw_jpeg)
    decoded = cv2.imdecode(np.frombuffer(flipped_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
    assert decoded is not None
    # Right side (x=270, y=120) should now be bright red (R > 180, B < 60)
    b, g, r = decoded[120, 270]
    assert int(r) > 180 and int(b) < 60

    # Verify /api/settings persists camera_roi, camera_flip_h, camera_flip_v and resets cleanly
    with TestClient(app) as client:
        cur = client.get("/api/settings").json()
        payload = {
            **cur,
            "camera_roi": [0.1, 0.15, 0.6, 0.85],
            "camera_flip_h": True,
            "camera_flip_v": True,
        }
        res = client.put("/api/settings", json=payload)
        assert res.status_code == 200
        saved = res.json()
        assert saved["camera_roi"] == [0.1, 0.15, 0.6, 0.85]
        assert saved["camera_flip_h"] is True
        assert saved["camera_flip_v"] is True

        reset = client.post("/api/settings/reset").json()
        assert reset["camera_roi"] == [0.25, 0.2, 0.75, 0.8]
        assert reset["camera_flip_h"] is False
        assert reset["camera_flip_v"] is False


def test_load_automation_config_bootstraps_untracked_file_from_template(tmp_path: Path) -> None:
    from app.automation.config_store import load_automation_config, save_automation_config

    template = tmp_path / "automation_config.default.json"
    local = tmp_path / "automation_config.json"

    tpl_cfg = AutomationConfig(belt_speed_hz=1150, belt_invert=True)
    save_automation_config(tpl_cfg, template)
    assert not local.exists()

    loaded = load_automation_config(path=local, template_path=template)
    assert local.exists()
    assert loaded.belt_speed_hz == 1150
    assert loaded.belt_invert is True

    # Modifying local config does not touch template
    save_automation_config(loaded.model_copy(update={"belt_speed_hz": 1400}), local)
    assert load_automation_config(path=local, template_path=template).belt_speed_hz == 1400
    assert AutomationConfig.model_validate_json(template.read_text(encoding="utf-8")).belt_speed_hz == 1150


def test_preview_annotate_does_not_steal_detection_latch_from_sorting() -> None:
    """Regression: /api/camera/stream?annotated=1 must not consume confirmed_event before AutomationEngine."""
    det = BottleColorDetector(confirm_frames=3, min_area_pct=4.0)
    frame = _make_bottle_frame((20, 20, 230))  # red bottle
    ok, enc = cv2.imencode(".jpg", frame)
    assert ok
    raw_jpeg = enc.tobytes()

    # Simulate UI preview calling annotate_jpeg(update_state=False) many times first
    for _ in range(10):
        _, preview_res = det.annotate_jpeg(raw_jpeg, status_text="sorting | Scanning", update_state=False)
        assert preview_res.color == "red"
        assert preview_res.confirmed_event is None

    # AutomationEngine's detect_jpeg() must still confirm the bottle on the 3rd frame!
    assert det.detect_jpeg(raw_jpeg).confirmed_event is None
    assert det.detect_jpeg(raw_jpeg).confirmed_event is None
    assert det.detect_jpeg(raw_jpeg).confirmed_event == "red"


def test_arm_pick_queues_multiple_bottles_and_pauses_timers_while_belt_stopped() -> None:
    from app.automation.config_store import ArmPoseStep

    async def _run() -> None:
        driver = MockArmDriver()
        await driver.connect()

        seq = [
            ArmPoseStep(id="red_drop", name="Red", angles=[45.0, 110.0, 135.0, 45.0, 90.0, 75.0], color="red"),
            ArmPoseStep(id="blue_drop", name="Blue", angles=[135.0, 110.0, 135.0, 45.0, 90.0, 75.0], color="blue"),
        ]
        cfg = AutomationConfig(
            mode="arm_pick",
            pick_align_delay_s=0.25,
            arm_speed_dps=180.0,
            arm_sequence=seq,
        )
        engine = AutomationEngine(get_driver=lambda: driver, get_camera=lambda: None, config=cfg)
        await engine.start()

        # Bottle #1 (red) detected at t=0
        await engine.handle_detected_bottle("red")
        await asyncio.sleep(0.10)
        # Bottle #2 (blue) detected while Bottle #1 is still traveling on the belt
        await engine.handle_detected_bottle("blue")
        assert engine.get_state()["arm_queue_length"] == 2

        # Wait for BOTH bottles to be picked sequentially
        for _ in range(120):
            if engine.counts["red"] == 1 and engine.counts["blue"] == 1:
                break
            await asyncio.sleep(0.05)

        assert engine.counts["red"] == 1
        assert engine.counts["blue"] == 1
        assert engine.get_state()["arm_queue_length"] == 0
        assert driver.belt_running is True

        await engine.stop()
        await driver.disconnect()

    asyncio.run(_run())


def test_arm_sequence_respects_custom_speed_and_per_pose_delay() -> None:
    import time
    from app.automation.config_store import ArmPoseStep

    async def _run() -> None:
        recorded_speeds: list[float] = []

        class SpeedRecordingMock(MockArmDriver):
            async def set_joints(self, angles: list[float], speed_dps: float) -> None:
                recorded_speeds.append(speed_dps)
                await super().set_joints(angles, speed_dps)

        driver = SpeedRecordingMock()
        await driver.connect()

        seq = [
            ArmPoseStep(id="p1", name="Step 1", angles=[90.0, 130.0, 180.0, 0.0, 90.0, 80.0], color="all", delay_after_s=0.18),
            ArmPoseStep(id="p2", name="Step 2", angles=[90.0, 130.0, 180.0, 0.0, 90.0, 75.0], color="all"),  # defaults to 0.0
        ]
        assert seq[1].delay_after_s == 0.0

        cfg = AutomationConfig(
            mode="arm_pick",
            pick_align_delay_s=0.0,
            arm_speed_dps=125.0,
            arm_sequence=seq,
        )
        engine = AutomationEngine(get_driver=lambda: driver, get_camera=lambda: None, config=cfg)
        await engine.start()
        recorded_speeds.clear()

        t0 = time.monotonic()
        await engine.handle_detected_bottle("red")
        for _ in range(80):
            if engine.counts["red"] == 1:
                break
            await asyncio.sleep(0.05)
        elapsed = time.monotonic() - t0

        assert engine.counts["red"] == 1
        assert elapsed >= 0.17  # respected p1's delay_after_s=0.18s
        assert recorded_speeds and all(s == 125.0 for s in recorded_speeds)

        await engine.stop()
        await driver.disconnect()

    asyncio.run(_run())


def test_corrupted_automation_config_is_backed_up_and_recovered(tmp_path, monkeypatch) -> None:
    from app.automation import config_store

    cfg_path = tmp_path / "automation_config.json"
    cfg_path.write_text("{corrupt json", encoding="utf-8")
    monkeypatch.setattr(config_store, "CONFIG_PATH", cfg_path)

    loaded = config_store.load_automation_config()
    assert isinstance(loaded, AutomationConfig)
    assert (tmp_path / "automation_config.json.corrupt.bak").exists()
    assert cfg_path.exists()


def test_sample_hsv_rejects_dark_achromatic_roi() -> None:
    from app.vision.color_detector import sample_hsv_from_bgr

    dark = np.zeros((120, 160, 3), dtype=np.uint8)
    with pytest.raises(ValueError, match="vivid"):
        sample_hsv_from_bgr(dark, (0.2, 0.2, 0.8, 0.8))


def test_automation_config_validates_roi_and_required_gate_keys() -> None:
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        AutomationConfig(roi=[0.8, 0.2, 0.2, 0.8])
    with pytest.raises(ValidationError):
        AutomationConfig(gates={"red": {"open_angle": 90, "close_angle": 0, "travel_delay_s": 1.0, "hold_duration_s": 1.0}})


def test_overlapping_same_color_sorting_gates_stay_open_until_both_clear() -> None:
    async def _run() -> None:
        gate_events: list[tuple[str, float]] = []

        class GateRecordingMock(MockArmDriver):
            async def set_gate(self, color: str, angle: float) -> None:
                gate_events.append((color, angle))
                await super().set_gate(color, angle)

        driver = GateRecordingMock()
        await driver.connect()
        cfg = AutomationConfig(mode="sorting")
        cfg.gates["red"].travel_delay_s = 0.02
        cfg.gates["red"].hold_duration_s = 0.12

        engine = AutomationEngine(get_driver=lambda: driver, get_camera=lambda: None, config=cfg)
        await engine.start()
        gate_events.clear()

        await engine.handle_detected_bottle("red")
        await asyncio.sleep(0.06)
        await engine.handle_detected_bottle("red")

        for _ in range(40):
            if engine.counts["red"] == 2:
                break
            await asyncio.sleep(0.03)

        assert engine.counts["red"] == 2
        close_events = [a for _, a in gate_events if a == cfg.gates["red"].closed_angle]
        # Gate should only close once after BOTH overlapping bottles have cleared
        assert len(close_events) == 1

        await engine.stop()
        await driver.disconnect()

    asyncio.run(_run())


def test_set_belt_clamps_speed_hz_before_sending_to_driver() -> None:
    async def _run() -> None:
        recorded: list[int] = []

        class BeltRecordingMock(MockArmDriver):
            async def set_belt(self, running: bool, speed_hz: int = 800, direction: int = 1) -> None:
                recorded.append(speed_hz)
                await super().set_belt(running, speed_hz=speed_hz, direction=direction)

        driver = BeltRecordingMock()
        await driver.connect()
        engine = AutomationEngine(get_driver=lambda: driver, get_camera=lambda: None, config=AutomationConfig())

        await engine.set_belt(True, speed_hz=99999, direction=1)
        assert recorded[-1] == 3000
        await engine.set_belt(True, speed_hz=5, direction=1)
        assert recorded[-1] == 100

        await driver.disconnect()

    asyncio.run(_run())


def test_color_detector_concurrent_detect_annotate_and_update_is_thread_safe() -> None:
    import concurrent.futures

    detector = BottleColorDetector()
    ok, buf = cv2.imencode(".jpg", _make_bottle_frame((20, 20, 230)))
    assert ok
    frame = buf.tobytes()

    def worker(i: int) -> None:
        if i % 3 == 0:
            detector.update_params(roi=(0.2, 0.2, 0.8, 0.8), flip_h=(i % 2 == 0))
        elif i % 3 == 1:
            detector.detect_jpeg(frame)
        else:
            detector.annotate_jpeg(frame, mask_color="red")

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(worker, range(30)))
