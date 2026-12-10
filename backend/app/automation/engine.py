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
    apply_camera_flip,
    sample_hsv_from_bgr,
)

logger = logging.getLogger(__name__)

_MAX_MJPEG_BUFFER_BYTES = 2 * 1024 * 1024  # 2 MB cap on MJPEG framing buffer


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
            release_frames=self.config.release_frames,
            hsv_ranges=self.config.hsv_ranges,
            flip_h=self.config.camera_flip_h,
            flip_v=self.config.camera_flip_v,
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

        self._lifecycle_lock = asyncio.Lock()
        self._gate_open_count: dict[BottleColor, int] = {"red": 0, "blue": 0, "yellow": 0}
        self._vision_task: asyncio.Task[None] | None = None
        self._arm_worker_task: asyncio.Task[None] | None = None
        self._active_tasks: set[asyncio.Task[None]] = set()
        self._arm_queue: list[dict[str, Any]] = []
        self._arm_busy: bool = False

    def get_state(self) -> dict[str, Any]:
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
            "arm_queue_length": len(self._arm_queue),
            "config": self.config.model_dump(),
        }

    def update_config(self, new_cfg: AutomationConfig) -> AutomationConfig:
        if self.running and new_cfg.mode != self.config.mode:
            raise ValueError("Stop automation before switching mode")
        self.config = new_cfg
        self.detector.update_params(
            roi=tuple(new_cfg.roi),  # type: ignore[arg-type]
            min_area_pct=new_cfg.min_area_pct,
            confirm_frames=new_cfg.confirm_frames,
            release_frames=new_cfg.release_frames,
            hsv_ranges=new_cfg.hsv_ranges,
            flip_h=new_cfg.camera_flip_h,
            flip_v=new_cfg.camera_flip_v,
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
        buf = bytearray()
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
                buf.extend(chunk)
                soi = buf.find(b"\xff\xd8")
                if soi != -1:
                    if soi > 0:
                        del buf[:soi]
                    eoi = buf.find(b"\xff\xd9", 2)
                    if eoi != -1:
                        return bytes(buf[: eoi + 2])
                elif len(buf) > _MAX_MJPEG_BUFFER_BYTES:
                    buf.clear()
                if len(buf) > _MAX_MJPEG_BUFFER_BYTES:
                    buf.clear()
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

        frame = apply_camera_flip(frame, self.config.camera_flip_h, self.config.camera_flip_v)
        sampled = sample_hsv_from_bgr(frame, roi=tuple(self.config.roi))  # type: ignore[arg-type]
        self.config.hsv_ranges[color] = sampled
        self.detector.update_params(hsv_ranges=self.config.hsv_ranges)
        self.detector.reset()
        await asyncio.to_thread(save_automation_config, self.config)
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
        tel = self._get_driver().get_telemetry()
        pose = [round(a, 1) for a in tel.angles]
        if pose_name == "arm_home":
            self.config.arm_home_pose = list(pose)
            save_automation_config(self.config)
            return pose
        matched = False
        for step in self.config.arm_sequence:
            if step.id == pose_name:
                step.angles = list(pose)
                matched = True
                break
        if not matched:
            raise ValueError(f"Unknown pose id: {pose_name}")
        save_automation_config(self.config)
        return pose

    async def test_pose(self, pose_name: str) -> list[float]:
        if pose_name == "arm_home":
            pose = list(self.config.arm_home_pose)
            await self._get_driver().set_joints(pose, self.config.arm_speed_dps)
            return pose
        pose_found: list[float] | None = None
        for step in self.config.arm_sequence:
            if step.id == pose_name:
                pose_found = list(step.angles)
                break
        if pose_found is None:
            raise ValueError(f"Unknown pose id: {pose_name}")
        await self._get_driver().set_joints(pose_found, self.config.arm_speed_dps)
        return pose_found

    def reset_counts(self) -> None:
        self.counts = {"red": 0, "blue": 0, "yellow": 0}

    @property
    def default_belt_direction(self) -> int:
        return -1 if self.config.belt_invert else 1

    async def set_belt(
        self, running: bool, speed_hz: int | None = None, direction: int = 1
    ) -> None:
        raw_spd = speed_hz if speed_hz is not None else self.config.belt_speed_hz
        clamped_spd = max(100, min(3000, int(raw_spd)))
        norm_dir = 1 if direction >= 0 else -1
        await self._get_driver().set_belt(running, clamped_spd, norm_dir)
        self.belt_running = running
        self.belt_direction = norm_dir
        if speed_hz is not None:
            self.config.belt_speed_hz = clamped_spd

    async def set_gate(self, color: BottleColor, angle: float) -> None:
        clamped = round(max(0.0, min(180.0, float(angle))), 1)
        await self._get_driver().set_gate(color, clamped)
        self.gates[color] = clamped

    async def start(self) -> None:
        async with self._lifecycle_lock:
            if self.running:
                return
            self.running = True
            self._arm_busy = False
            self._arm_queue.clear()
            self._gate_open_count = {"red": 0, "blue": 0, "yellow": 0}
            self.detector.reset()
            self.phase = "Scanning"

            try:
                # Ensure all gates start closed
                for color in ("red", "blue", "yellow"):
                    await self.set_gate(color, self.config.gates[color].closed_angle)

                # In robotic arm mode, move to the automation Home pose and wait until reached before starting belt
                if self.config.mode == "arm_pick":
                    self.phase = "Moving to Home"
                    await self._move_and_wait(list(self.config.arm_home_pose))
                    self.phase = "Scanning"

                await self.set_belt(True, self.config.belt_speed_hz, self.default_belt_direction)
                if self.config.mode == "arm_pick":
                    self._arm_worker_task = asyncio.create_task(self._arm_queue_loop())
                self._vision_task = asyncio.create_task(self._vision_loop())
            except Exception:
                self.running = False
                self.phase = "Idle"
                try:
                    await self.set_belt(False, self.config.belt_speed_hz, self.default_belt_direction)
                except Exception:
                    pass
                raise

    async def stop(self) -> None:
        async with self._lifecycle_lock:
            self.running = False
            self._arm_busy = False
            self._arm_queue.clear()
            self._gate_open_count = {"red": 0, "blue": 0, "yellow": 0}
            self.phase = "Idle"

            for attr in ("_vision_task", "_arm_worker_task"):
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

            try:
                await self.set_belt(False, self.config.belt_speed_hz, self.default_belt_direction)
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
        elif self.config.mode == "arm_pick":
            self._arm_queue.append(
                {"color": color, "remaining_s": float(self.config.pick_align_delay_s)}
            )
            if self._arm_worker_task is None or self._arm_worker_task.done():
                self._arm_worker_task = asyncio.create_task(self._arm_queue_loop())

    def _on_task_done(self, task: asyncio.Task[None]) -> None:
        self._active_tasks.discard(task)
        if not task.cancelled():
            exc = task.exception()
            if exc is not None:
                logger.warning("Automation background task failed: %s", exc)

    def _track_task(self, task: asyncio.Task[None]) -> None:
        self._active_tasks.add(task)
        task.add_done_callback(self._on_task_done)

    async def _run_sorting_gate(self, color: BottleColor) -> None:
        gate_cfg = self.config.gates[color]
        opened = False
        try:
            self.phase = f"Tracking {color}"
            if gate_cfg.travel_delay_s > 0:
                await asyncio.sleep(gate_cfg.travel_delay_s)
            if not self.running:
                return
            self.phase = f"Diverting {color}"
            self._gate_open_count[color] = self._gate_open_count.get(color, 0) + 1
            opened = True
            await self.set_gate(color, gate_cfg.open_angle)
            await asyncio.sleep(gate_cfg.hold_duration_s)
            self._gate_open_count[color] = max(0, self._gate_open_count.get(color, 1) - 1)
            opened = False
            if self._gate_open_count[color] == 0:
                await self.set_gate(color, gate_cfg.closed_angle)
            if not self.running:
                return
            self.counts[color] += 1
            self.phase = "Scanning"
        except asyncio.CancelledError:
            if opened:
                self._gate_open_count[color] = max(0, self._gate_open_count.get(color, 1) - 1)
                if self._gate_open_count[color] == 0:
                    try:
                        await self.set_gate(color, gate_cfg.closed_angle)
                    except Exception:
                        pass
            raise

    async def _move_and_wait(self, angles: list[float], timeout_s: float | None = None) -> None:
        driver = self._get_driver()
        speed = float(self.config.arm_speed_dps)
        effective_timeout = (
            timeout_s
            if timeout_s is not None
            else max(8.0, 200.0 / max(speed, 10.0) + 4.0)
        )
        await driver.set_joints(angles, speed)
        await asyncio.sleep(0.08)
        deadline = asyncio.get_running_loop().time() + effective_timeout
        while self.running and asyncio.get_running_loop().time() < deadline:
            tel = driver.get_telemetry()
            if tel.state in ("ESTOPPED", "DISCONNECTED", "ERROR"):
                raise RuntimeError(f"Arm entered {tel.state} during automation sequence")
            if tel.state == "READY":
                return
            await asyncio.sleep(0.05)
        if self.running:
            raise TimeoutError(
                f"Timed out after {effective_timeout:.1f}s waiting for arm move to complete"
            )

    async def _arm_queue_loop(self) -> None:
        """Pause-aware bottle queue for Robotic Arm mode.

        Each detected bottle enters with remaining_s = pick_align_delay_s.
        Timers tick down ONLY while the belt is moving, so all queued bottles
        preserve their exact belt spacing while the belt pauses for an active pick.
        """
        loop = asyncio.get_running_loop()
        last_t = loop.time()
        try:
            while self.running:
                await asyncio.sleep(0.03)
                now = loop.time()
                dt = max(0.0, now - last_t)
                last_t = now

                if not self._arm_queue:
                    continue

                if self.belt_running and not self._arm_busy:
                    for item in self._arm_queue:
                        item["remaining_s"] = max(0.0, float(item["remaining_s"]) - dt)

                    front = self._arm_queue[0]
                    if front["remaining_s"] <= 0.0:
                        self._arm_queue.pop(0)
                        await self._run_arm_pick(front["color"])
                        # Reset clock after pick so belt-stop duration never subtracts from queued bottles
                        last_t = loop.time()
                    else:
                        q_suffix = f", +{len(self._arm_queue) - 1} queued" if len(self._arm_queue) > 1 else ""
                        self.phase = f"Waiting {front['remaining_s']:.1f}s ({front['color']}{q_suffix})"
        except asyncio.CancelledError:
            raise

    async def _run_arm_pick(self, color: BottleColor) -> None:
        self._arm_busy = True

        try:
            if not self.running:
                return

            await self.set_belt(False, self.config.belt_speed_hz, self.default_belt_direction)

            steps = [
                s for s in self.config.arm_sequence
                if s.color == "all" or s.color == color
            ]
            for step in steps:
                if not self.running:
                    return
                self.phase = f"{step.name} ({color})"
                await self._move_and_wait(list(step.angles))
                if step.delay_after_s > 0 and self.running:
                    self.phase = f"Holding {step.delay_after_s:.1f}s ({step.name})"
                    await asyncio.sleep(step.delay_after_s)

            if not self.running:
                return
            self.phase = "Returning home"
            await self._move_and_wait(list(self.config.arm_home_pose))

            if not self.running:
                return
            self.counts[color] += 1
            if not self._arm_queue:
                self.detector.reset()
            self.phase = "Scanning"
            await self.set_belt(True, self.config.belt_speed_hz, self.default_belt_direction)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Arm pick sequence aborted: %s", exc)
            self.phase = f"Stopped: {exc}"
            self.running = False
            self._arm_queue.clear()
            try:
                await self.set_belt(False, self.config.belt_speed_hz, self.default_belt_direction)
            except Exception:
                pass
            vision_task = self._vision_task
            self._vision_task = None
            if vision_task is not None and not vision_task.done():
                vision_task.cancel()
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
            buf = bytearray()
            try:
                async for chunk in stream:
                    if not self.running:
                        break
                    buf.extend(chunk)
                    # Extract complete JPEG frames delimited by SOI (FFD8) .. EOI (FFD9),
                    # skipping stale intermediate frames if multiple are buffered.
                    latest_jpeg: bytes | None = None
                    while True:
                        soi = buf.find(b"\xff\xd8")
                        if soi == -1:
                            buf.clear()
                            break
                        if soi > 0:
                            del buf[:soi]
                        eoi = buf.find(b"\xff\xd9", 2)
                        if eoi == -1:
                            if len(buf) > _MAX_MJPEG_BUFFER_BYTES:
                                buf.clear()
                            break
                        latest_jpeg = bytes(buf[: eoi + 2])
                        del buf[: eoi + 2]

                    if latest_jpeg is not None:
                        res = await asyncio.to_thread(self.detector.detect_jpeg, latest_jpeg)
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
