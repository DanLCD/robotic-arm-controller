"""Dual-mode conveyor belt & robotic arm bottle-sorting automation engine."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from app.automation.config_store import (
    AutomationConfig,
    BottleColor,
    load_automation_config,
    save_automation_config,
)
from app.drivers.base import ArmDriver, CameraStreamProvider
from app.vision.color_detector import (
    DEFAULT_HSV_RANGES,
    BottleColorDetector,
    sample_hsv_from_bgr,
)

logger = logging.getLogger(__name__)


class AutomationEngine:
    """Orchestrates conveyor belt, 3 sorting gates, vision detection, and arm pick-and-place."""

    def __init__(
        self,
        get_driver: Callable[[], ArmDriver],
        get_camera: Callable[[], CameraStreamProvider | None],
        config: AutomationConfig | None = None,
    ) -> None:
        self._get_driver = get_driver
        self._get_camera = get_camera
        self.config: AutomationConfig = config or load_automation_config()
        self.detector = BottleColorDetector(
            roi=tuple(self.config.roi),  # type: ignore[arg-type]
            min_area_pct=self.config.min_area_pct,
            confirm_frames=self.config.confirm_frames,
            hsv_ranges=self.config.hsv_ranges,
        )

        self.running: bool = False
        self.phase: str = "Idle"
        self.last_detected_color: BottleColor | None = None
        self.counts: dict[BottleColor, int] = {"red": 0, "blue": 0, "yellow": 0}
        self.belt_running: bool = False
        self.belt_direction: int = 1
        self.gates: dict[BottleColor, float] = {
            c: self.config.gates[c].closed_angle for c in ("red", "blue", "yellow")
        }

        self._vision_task: asyncio.Task[None] | None = None
        self._edge_poll_task: asyncio.Task[None] | None = None
        self._active_tasks: set[asyncio.Task[None]] = set()
        self._arm_busy: bool = False
        self._running_on_pi: bool = False
        self.edge_online: bool = True

    def _build_edge_config_payload(self) -> dict[str, Any]:
        return {
            "auto_start_on_boot": self.config.auto_start_on_pi_boot,
            "mode": "sorting" if self.config.mode == "sorting" else "detect_only",
            "belt_speed_hz": self.config.belt_speed_hz,
            "belt_invert": self.config.belt_invert,
            "roi": list(self.config.roi),
            "min_area_pct": self.config.min_area_pct,
            "confirm_frames": self.config.confirm_frames,
            "gates": {k: v.model_dump() for k, v in self.config.gates.items()},
            "hsv_ranges": self.config.hsv_ranges,
        }

    def get_state(self) -> dict[str, Any]:
        driver = self._get_driver()
        return {
            "running": self.running,
            "mode": self.config.mode,
            "phase": self.phase,
            "last_detected_color": self.last_detected_color,
            "counts": dict(self.counts),
            "belt_running": self.belt_running,
            "belt_speed_hz": self.config.belt_speed_hz,
            "belt_direction": self.belt_direction,
            "gates": dict(self.gates),
            "edge_supported": driver.supports_edge_automation,
            "edge_online": self.edge_online,
            "edge_dashboard_url": driver.edge_dashboard_url,
            "config": self.config.model_dump(),
        }

    def update_config(self, new_cfg: AutomationConfig) -> AutomationConfig:
        self.config = new_cfg
        self.detector.update_params(
            roi=tuple(new_cfg.roi),  # type: ignore[arg-type]
            min_area_pct=new_cfg.min_area_pct,
            confirm_frames=new_cfg.confirm_frames,
            hsv_ranges=new_cfg.hsv_ranges,
        )
        save_automation_config(new_cfg)
        return self.config

    async def capture_single_jpeg(self, timeout_s: float = 5.0) -> bytes:
        cam = self._get_camera()
        if cam is None or not cam.is_available():
            raise RuntimeError("Camera is offline; connect Raspberry Pi camera first")

        cached = cam.get_latest_frame(max_age_s=2.0)
        if cached is not None:
            return cached

        stream = cam.stream_mjpeg()
        buf = b""
        deadline = asyncio.get_running_loop().time() + timeout_s
        try:
            while True:
                remaining = deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    break
                try:
                    chunk = await asyncio.wait_for(anext(stream), timeout=remaining)
                except (TimeoutError, StopAsyncIteration):
                    break
                buf += chunk
                soi = buf.find(b"\xff\xd8")
                if soi != -1:
                    eoi = buf.find(b"\xff\xd9", soi + 2)
                    if eoi != -1:
                        return buf[soi : eoi + 2]
        finally:
            try:
                await stream.aclose()
            except Exception:
                pass
        raise RuntimeError("Timed out waiting for a camera frame")

    async def calibrate_color(self, color: BottleColor) -> list[list[list[int]]]:
        import cv2
        import numpy as np

        jpeg = await self.capture_single_jpeg()
        arr = np.frombuffer(jpeg, dtype=np.uint8)
        frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if frame is None:
            raise RuntimeError("Could not decode camera frame")

        sampled = sample_hsv_from_bgr(frame, roi=tuple(self.config.roi))  # type: ignore[arg-type]
        self.config.hsv_ranges[color] = sampled
        self.detector.update_params(hsv_ranges=self.config.hsv_ranges)
        self.detector.reset()
        save_automation_config(self.config)
        return sampled

    def reset_color_calibration(self) -> None:
        self.config.hsv_ranges = {
            k: [[list(bound) for bound in rng] for rng in ranges]
            for k, ranges in DEFAULT_HSV_RANGES.items()
        }
        self.detector.update_params(hsv_ranges=self.config.hsv_ranges)
        self.detector.reset()
        save_automation_config(self.config)

    def teach_pose(self, pose_name: str) -> list[float]:
        if not hasattr(self.config.arm_poses, pose_name):
            raise ValueError(f"Unknown pose name: {pose_name}")
        tel = self._get_driver().get_telemetry()
        pose = [round(a, 1) for a in tel.angles]
        setattr(self.config.arm_poses, pose_name, pose)
        save_automation_config(self.config)
        return pose

    async def test_pose(self, pose_name: str) -> None:
        if not hasattr(self.config.arm_poses, pose_name):
            raise ValueError(f"Unknown pose name: {pose_name}")
        pose: list[float] = getattr(self.config.arm_poses, pose_name)
        await self._get_driver().set_joints(pose, self.config.arm_speed_dps)

    def reset_counts(self) -> None:
        self.counts = {"red": 0, "blue": 0, "yellow": 0}

    async def sync_edge_config_if_supported(self) -> None:
        driver = self._get_driver()
        if driver.supports_edge_automation:
            try:
                await driver.sync_edge_automation_config(self._build_edge_config_payload())
                self.edge_online = True
            except Exception as exc:
                logger.debug("Could not sync automation config to Pi: %s", exc)

    async def _edge_poll_loop(self) -> None:
        while self.running and self._running_on_pi:
            driver = self._get_driver()
            if not driver.supports_edge_automation:
                await asyncio.sleep(1.0)
                continue
            try:
                pi_state = await driver.get_edge_automation_state()
                if isinstance(pi_state, dict):
                    self.edge_online = True
                    if isinstance(pi_state.get("counts"), dict):
                        for c in ("red", "blue", "yellow"):
                            if c in pi_state["counts"]:
                                self.counts[c] = int(pi_state["counts"][c])
                    if isinstance(pi_state.get("phase"), str):
                        self.phase = pi_state["phase"]
                    if "belt_running" in pi_state:
                        self.belt_running = bool(pi_state["belt_running"])
                    if isinstance(pi_state.get("gates"), dict):
                        for c in ("red", "blue", "yellow"):
                            if c in pi_state["gates"]:
                                self.gates[c] = float(pi_state["gates"][c])
                    if pi_state.get("running") is False:
                        self.running = False
                        self._running_on_pi = False
                        break
            except asyncio.CancelledError:
                raise
            except Exception:
                self.edge_online = False
                self.phase = "Pi unreachable (sorting continues on Pi)"
            await asyncio.sleep(1.0)

    async def set_belt(
        self, running: bool, speed_hz: int | None = None, direction: int = 1
    ) -> None:
        spd = speed_hz if speed_hz is not None else self.config.belt_speed_hz
        self.belt_running = running
        self.belt_direction = 1 if direction >= 0 else -1
        if speed_hz is not None:
            self.config.belt_speed_hz = max(100, min(3000, int(speed_hz)))
        await self._get_driver().set_belt(running, spd, self.belt_direction)

    async def set_gate(self, color: BottleColor, angle: float) -> None:
        clamped = round(max(0.0, min(180.0, float(angle))), 1)
        self.gates[color] = clamped
        await self._get_driver().set_gate(color, clamped)

    async def start(self) -> None:
        if self.running:
            return
        driver = self._get_driver()
        self.running = True
        self._arm_busy = False
        self.detector.reset()

        if self.config.run_on_pi and driver.supports_edge_automation:
            edge_mode = "sorting" if self.config.mode == "sorting" else "detect_only"
            try:
                await driver.sync_edge_automation_config(self._build_edge_config_payload())
                pi_state = await driver.start_edge_automation(edge_mode)
                self._running_on_pi = True
                self.edge_online = True
                self.belt_running = True
                if isinstance(pi_state, dict) and isinstance(pi_state.get("phase"), str):
                    self.phase = pi_state["phase"]
                else:
                    self.phase = "Scanning (Pi)" if edge_mode == "sorting" else "Scanning (Pi -> Arm)"
                if edge_mode == "detect_only":
                    driver.set_bottle_detected_callback(self.handle_detected_bottle)
                else:
                    self._edge_poll_task = asyncio.create_task(self._edge_poll_loop())
                return
            except Exception:
                self.running = False
                self._running_on_pi = False
                self.phase = "Idle"
                raise

        self._running_on_pi = False
        self.phase = "Scanning"

        # Ensure all gates start closed
        for color in ("red", "blue", "yellow"):
            await self.set_gate(color, self.config.gates[color].closed_angle)

        await self.set_belt(True, self.config.belt_speed_hz, 1)
        self._vision_task = asyncio.create_task(self._vision_loop())

    async def stop(self) -> None:
        was_on_pi = self._running_on_pi
        self.running = False
        self._running_on_pi = False
        self._arm_busy = False
        self.phase = "Idle"

        driver = self._get_driver()
        driver.set_bottle_detected_callback(None)

        for attr in ("_vision_task", "_edge_poll_task"):
            task = getattr(self, attr)
            setattr(self, attr, None)
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

        for task in list(self._active_tasks):
            task.cancel()
        if self._active_tasks:
            await asyncio.gather(*self._active_tasks, return_exceptions=True)
            self._active_tasks.clear()

        if was_on_pi and driver.supports_edge_automation:
            try:
                await driver.stop_edge_automation()
                self.belt_running = False
                return
            except Exception:
                pass

        try:
            await self.set_belt(False, self.config.belt_speed_hz, 1)
        except Exception:
            pass
        for color in ("red", "blue", "yellow"):
            try:
                await self.set_gate(color, self.config.gates[color].closed_angle)
            except Exception:
                pass

    async def handle_detected_bottle(self, color: BottleColor) -> None:
        if not self.running:
            return
        self.last_detected_color = color
        if self.config.mode == "sorting":
            task = asyncio.create_task(self._run_sorting_gate(color))
            self._track_task(task)
        elif self.config.mode == "arm_pick" and not self._arm_busy:
            task = asyncio.create_task(self._run_arm_pick(color))
            self._track_task(task)

    def _track_task(self, task: asyncio.Task[None]) -> None:
        self._active_tasks.add(task)
        task.add_done_callback(self._active_tasks.discard)

    async def _run_sorting_gate(self, color: BottleColor) -> None:
        gate_cfg = self.config.gates[color]
        try:
            self.phase = f"Tracking {color}"
            if gate_cfg.travel_delay_s > 0:
                await asyncio.sleep(gate_cfg.travel_delay_s)
            if not self.running:
                return
            self.phase = f"Diverting {color}"
            await self.set_gate(color, gate_cfg.open_angle)
            await asyncio.sleep(gate_cfg.hold_duration_s)
            await self.set_gate(color, gate_cfg.closed_angle)
            self.counts[color] += 1
            if self.running:
                self.phase = "Scanning"
        except asyncio.CancelledError:
            try:
                await self.set_gate(color, gate_cfg.closed_angle)
            except Exception:
                pass
            raise

    async def _move_and_wait(self, angles: list[float], timeout_s: float = 6.0) -> None:
        driver = self._get_driver()
        await driver.set_joints(angles, self.config.arm_speed_dps)
        await asyncio.sleep(0.08)
        deadline = asyncio.get_running_loop().time() + timeout_s
        while self.running and asyncio.get_running_loop().time() < deadline:
            tel = driver.get_telemetry()
            if tel.state == "ESTOPPED":
                raise RuntimeError("Arm ESTOPPED during automation sequence")
            if tel.state == "READY":
                return
            await asyncio.sleep(0.05)

    async def _run_arm_pick(self, color: BottleColor) -> None:
        self._arm_busy = True
        poses = self.config.arm_poses
        drop_pose: list[float] = getattr(poses, f"drop_{color}")
        grasp = self.config.grasp_angle
        release = self.config.release_angle

        try:
            self.phase = f"Aligning {color}"
            if self.config.pick_align_delay_s > 0:
                await asyncio.sleep(self.config.pick_align_delay_s)
            if not self.running:
                return

            await self.set_belt(False, self.config.belt_speed_hz, 1)

            self.phase = f"Picking {color}"
            await self._move_and_wait([*poses.pick_approach[:5], release])
            await self._move_and_wait([*poses.pick_grasp[:5], release])
            await self._move_and_wait([*poses.pick_grasp[:5], grasp])
            await asyncio.sleep(0.3)

            self.phase = f"Moving {color} to bin"
            await self._move_and_wait([*poses.safe_lift[:5], grasp])
            await self._move_and_wait([*drop_pose[:5], grasp])
            await self._move_and_wait([*drop_pose[:5], release])
            await asyncio.sleep(0.25)

            self.phase = "Returning home"
            await self._get_driver().home()
            await asyncio.sleep(0.1)
            deadline = asyncio.get_running_loop().time() + 6.0
            while self.running and asyncio.get_running_loop().time() < deadline:
                if self._get_driver().get_telemetry().state == "READY":
                    break
                await asyncio.sleep(0.05)

            self.counts[color] += 1
            if self.running:
                self.detector.reset()
                self.phase = "Scanning"
                await self.set_belt(True, self.config.belt_speed_hz, 1)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Arm pick sequence aborted: %s", exc)
            self.phase = f"Stopped: {exc}"
            self.running = False
        finally:
            self._arm_busy = False

    async def _vision_loop(self) -> None:
        """Consumes live MJPEG stream from active camera when automation is running."""
        while self.running:
            cam = self._get_camera()
            if cam is None or not cam.is_available():
                await asyncio.sleep(0.5)
                continue

            stream = cam.stream_mjpeg()
            buf = b""
            try:
                async for chunk in stream:
                    if not self.running:
                        break
                    buf += chunk
                    # Extract complete JPEG frames delimited by SOI (FFD8) .. EOI (FFD9)
                    while True:
                        soi = buf.find(b"\xff\xd8")
                        if soi == -1:
                            buf = b""
                            break
                        eoi = buf.find(b"\xff\xd9", soi + 2)
                        if eoi == -1:
                            buf = buf[soi:]
                            break
                        jpeg_bytes = buf[soi : eoi + 2]
                        buf = buf[eoi + 2 :]
                        _, res = self.detector.annotate_jpeg(jpeg_bytes)
                        if res.confirmed_event is not None:
                            await self.handle_detected_bottle(res.confirmed_event)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug("Vision loop stream reconnecting: %s", exc)
                await asyncio.sleep(0.5)
            finally:
                try:
                    await stream.aclose()
                except Exception:
                    pass
