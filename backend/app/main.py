import asyncio
import json
import logging
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, TypeAdapter, ValidationError

from app.automation.config_store import AutomationConfig, BottleColor, GateTimingConfig
from app.automation.engine import AutomationEngine
from app.config import (
    DEFAULT_JOINTS,
    JointConfig,
    apply_joint_configs,
    factory_joints,
    settings,
)
from app.drivers.base import ArmDriver, CameraStreamProvider
from app.drivers.hybrid_mega_pi import HybridMegaPiDriver
from app.drivers.mock_driver import MockArmDriver
from app.drivers.pi_bluetooth import PiBluetoothDriver
from app.drivers.pi_edge import PiEdgeDriver
from app.drivers.serial_mega import SerialMegaDriver, list_serial_ports
from app.models import (
    DriverType,
    EstopCommand,
    HomeCommand,
    ResetCommand,
    SerialPortInfo,
    SetJointsCommand,
    StatusMessage,
    SwitchDriverCommand,
)

logger = logging.getLogger(__name__)

CommandUnion = (
    SetJointsCommand
    | HomeCommand
    | EstopCommand
    | ResetCommand
    | SwitchDriverCommand
)
command_adapter: TypeAdapter[CommandUnion] = TypeAdapter(CommandUnion)


class ArmManager:
    """Coordinates the active ArmDriver and broadcasts telemetry to WebSocket clients."""

    def __init__(self) -> None:
        self.driver: ArmDriver = MockArmDriver()
        self.clients: set[WebSocket] = set()
        self._broadcast_task: asyncio.Task[None] | None = None
        self._driver_lock = asyncio.Lock()

    async def start(self) -> None:
        await self.driver.connect()
        self._broadcast_task = asyncio.create_task(self._broadcast_loop())

    async def stop(self) -> None:
        if self._broadcast_task is not None:
            self._broadcast_task.cancel()
            try:
                await self._broadcast_task
            except asyncio.CancelledError:
                pass
            self._broadcast_task = None
        await self.driver.disconnect()

    async def switch_driver(
        self,
        driver_type: DriverType,
        port: str | None = None,
        pi_url: str | None = None,
        pi_port: str | None = None,
    ) -> None:
        async with self._driver_lock:
            new_driver: ArmDriver
            if driver_type == "mock":
                new_driver = MockArmDriver()
            elif driver_type == "serial":
                if not port:
                    raise ValueError("Serial port must be specified for 'serial' driver")
                new_driver = SerialMegaDriver(port=port, baudrate=settings.serial_baud)
            elif driver_type == "pi_edge":
                new_driver = PiEdgeDriver(pi_url=pi_url)
            elif driver_type == "pi_bluetooth":
                if not port:
                    raise ValueError("Bluetooth COM port must be specified for 'pi_bluetooth' driver")
                new_driver = PiBluetoothDriver(port=port, baudrate=settings.serial_baud)
            elif driver_type == "mega_pi_wifi":
                if not port:
                    raise ValueError("Arduino Mega COM port must be specified for 'mega_pi_wifi' driver")
                new_driver = HybridMegaPiDriver(
                    driver_type="mega_pi_wifi",
                    mega_port=port,
                    pi_url=pi_url,
                    baudrate=settings.serial_baud,
                )
            elif driver_type == "mega_pi_bt":
                if not port:
                    raise ValueError("Arduino Mega COM port must be specified for 'mega_pi_bt' driver")
                if not pi_port:
                    raise ValueError("Raspberry Pi Bluetooth COM port must be specified for 'mega_pi_bt' driver")
                new_driver = HybridMegaPiDriver(
                    driver_type="mega_pi_bt",
                    mega_port=port,
                    pi_port=pi_port,
                    baudrate=settings.serial_baud,
                )
            else:
                raise ValueError(f"Unsupported driver type: {driver_type}")

            # Release the previous driver (and any OS COM port handle) BEFORE opening the new one
            old_driver = self.driver
            await old_driver.disconnect()
            self.driver = new_driver
            await new_driver.connect()
            try:
                await new_driver.sync_gate_config(automation.config.gates)
            except Exception:
                pass

    async def handle_command(self, raw_data: str) -> StatusMessage | None:
        try:
            payload: Any = json.loads(raw_data)
            cmd = command_adapter.validate_python(payload)
        except (json.JSONDecodeError, ValidationError) as exc:
            return StatusMessage(type="error", message=f"Invalid command: {exc}")

        try:
            if isinstance(cmd, SetJointsCommand):
                await self.driver.set_joints(cmd.angles, cmd.speed_dps)
                return None
            if isinstance(cmd, HomeCommand):
                await self.driver.home()
                return StatusMessage(type="status", message="Moving to Home pose", driver=self.driver.driver_type)
            if isinstance(cmd, EstopCommand):
                await automation.stop()
                await self.driver.estop()
                return StatusMessage(type="status", message="EMERGENCY STOP ACTIVATED", driver=self.driver.driver_type)
            if isinstance(cmd, ResetCommand):
                await self.driver.reset()
                return StatusMessage(type="status", message="Arm reset to READY", driver=self.driver.driver_type)
            if isinstance(cmd, SwitchDriverCommand):
                await self.switch_driver(
                    cmd.driver,
                    port=cmd.port,
                    pi_url=cmd.pi_url,
                    pi_port=cmd.pi_port,
                )
                return StatusMessage(
                    type="status",
                    message=f"Switched to {cmd.driver} driver",
                    driver=self.driver.driver_type,
                )
        except Exception as exc:
            return StatusMessage(type="error", message=str(exc), driver=self.driver.driver_type)
        return None

    async def _broadcast_loop(self) -> None:
        interval = 1.0 / settings.telemetry_hz
        while True:
            if self.clients:
                telemetry_json = self.driver.get_telemetry().model_dump_json()
                dead_clients: list[WebSocket] = []
                for ws in list(self.clients):
                    try:
                        await ws.send_text(telemetry_json)
                    except Exception:
                        dead_clients.append(ws)
                for ws in dead_clients:
                    self.clients.discard(ws)
            await asyncio.sleep(interval)


manager = ArmManager()


def _get_active_camera() -> CameraStreamProvider | None:
    cam = getattr(manager.driver, "camera", None)
    return cam if isinstance(cam, CameraStreamProvider) else None


automation = AutomationEngine(
    get_driver=lambda: manager.driver,
    get_camera=_get_active_camera,
)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    apply_joint_configs(automation.config.joints)
    await manager.start()
    try:
        yield
    finally:
        await automation.stop()
        await manager.stop()


app = FastAPI(title=settings.app_name, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "driver": manager.driver.driver_type}


@app.get("/api/joints", response_model=list[JointConfig])
async def get_joints() -> list[JointConfig]:
    return DEFAULT_JOINTS


@app.get("/api/ports", response_model=list[SerialPortInfo])
async def get_ports() -> list[SerialPortInfo]:
    return list_serial_ports()


class BeltRequest(BaseModel):
    running: bool
    speed_hz: int | None = None
    direction: int = 1


class GateRequest(BaseModel):
    color: BottleColor
    angle: float


class SystemSettingsPayload(BaseModel):
    joints: list[JointConfig]
    gates: dict[BottleColor, GateTimingConfig]
    belt_speed_hz: int
    belt_invert: bool = False
    camera_roi: list[float] | None = None
    camera_flip_h: bool = False
    camera_flip_v: bool = False


@app.get("/api/settings")
async def get_system_settings() -> dict[str, Any]:
    return {
        "joints": [j.model_dump() for j in DEFAULT_JOINTS],
        "gates": {k: v.model_dump() for k, v in automation.config.gates.items()},
        "belt_speed_hz": automation.config.belt_speed_hz,
        "belt_invert": automation.config.belt_invert,
        "camera_roi": list(automation.config.roi),
        "camera_flip_h": automation.config.camera_flip_h,
        "camera_flip_v": automation.config.camera_flip_v,
    }


@app.put("/api/settings")
async def update_system_settings(payload: SystemSettingsPayload) -> dict[str, Any]:
    if not (100 <= payload.belt_speed_hz <= 3000):
        raise HTTPException(status_code=400, detail="belt_speed_hz must be between 100 and 3000")
    try:
        apply_joint_configs(payload.joints)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    next_roi = list(automation.config.roi)
    if payload.camera_roi is not None:
        if len(payload.camera_roi) != 4:
            raise HTTPException(status_code=400, detail="camera_roi must have 4 values [x1, y1, x2, y2]")
        x1 = max(0.0, min(0.95, round(float(payload.camera_roi[0]), 3)))
        y1 = max(0.0, min(0.95, round(float(payload.camera_roi[1]), 3)))
        x2 = max(x1 + 0.05, min(1.0, round(float(payload.camera_roi[2]), 3)))
        y2 = max(y1 + 0.05, min(1.0, round(float(payload.camera_roi[3]), 3)))
        next_roi = [x1, y1, x2, y2]

    updated_cfg = automation.config.model_copy(
        update={
            "joints": [j.model_copy() for j in DEFAULT_JOINTS],
            "gates": payload.gates,
            "belt_speed_hz": payload.belt_speed_hz,
            "belt_invert": payload.belt_invert,
            "roi": next_roi,
            "camera_flip_h": payload.camera_flip_h,
            "camera_flip_v": payload.camera_flip_v,
        }
    )
    automation.update_config(updated_cfg)

    try:
        await manager.driver.sync_joint_config(DEFAULT_JOINTS)
        await manager.driver.sync_gate_config(updated_cfg.gates)
    except Exception as exc:
        logger.warning("Could not sync settings to active driver: %s", exc)

    if not automation.running:
        for color in ("red", "blue", "yellow"):
            try:
                await automation.set_gate(color, updated_cfg.gates[color].closed_angle)
            except Exception:
                pass

    return await get_system_settings()


@app.post("/api/settings/reset")
async def reset_system_settings() -> dict[str, Any]:
    defaults = AutomationConfig(joints=factory_joints())
    apply_joint_configs(defaults.joints)
    updated_cfg = automation.config.model_copy(
        update={
            "joints": [j.model_copy() for j in DEFAULT_JOINTS],
            "gates": defaults.gates,
            "belt_speed_hz": defaults.belt_speed_hz,
            "belt_invert": defaults.belt_invert,
            "roi": list(defaults.roi),
            "camera_flip_h": defaults.camera_flip_h,
            "camera_flip_v": defaults.camera_flip_v,
        }
    )
    automation.update_config(updated_cfg)
    try:
        await manager.driver.sync_joint_config(DEFAULT_JOINTS)
        await manager.driver.sync_gate_config(defaults.gates)
    except Exception:
        pass
    return await get_system_settings()


@app.get("/api/automation/state")
async def get_automation_state() -> dict[str, Any]:
    return automation.get_state()


@app.put("/api/automation/config")
async def update_automation_config(cfg: AutomationConfig) -> dict[str, Any]:
    automation.update_config(cfg)
    return automation.get_state()


@app.post("/api/automation/start")
async def start_automation() -> dict[str, Any]:
    await automation.start()
    return automation.get_state()


@app.post("/api/automation/stop")
async def stop_automation() -> dict[str, Any]:
    await automation.stop()
    return automation.get_state()


@app.post("/api/automation/reset-counts")
async def reset_automation_counts() -> dict[str, Any]:
    automation.reset_counts()
    return automation.get_state()


@app.post("/api/automation/belt")
async def control_belt(req: BeltRequest) -> dict[str, Any]:
    try:
        await automation.set_belt(req.running, req.speed_hz, req.direction)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return automation.get_state()


@app.post("/api/automation/gate")
async def control_gate(req: GateRequest) -> dict[str, Any]:
    try:
        await automation.set_gate(req.color, req.angle)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return automation.get_state()


@app.post("/api/automation/teach/{pose_name}")
async def teach_automation_pose(pose_name: str) -> dict[str, Any]:
    try:
        pose = automation.teach_pose(pose_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"pose_name": pose_name, "angles": pose, "state": automation.get_state()}


@app.post("/api/automation/test-pose/{pose_name}")
async def test_automation_pose(pose_name: str) -> dict[str, Any]:
    try:
        angles = await automation.test_pose(pose_name)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"status": "moving", "pose_name": pose_name, "angles": angles}


@app.post("/api/automation/calibrate-color/{color}")
async def calibrate_color(color: BottleColor) -> dict[str, Any]:
    try:
        ranges = await automation.calibrate_color(color)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"color": color, "hsv_ranges": ranges, "state": automation.get_state()}


@app.post("/api/automation/reset-colors")
async def reset_colors() -> dict[str, Any]:
    automation.reset_color_calibration()
    return automation.get_state()


@app.get("/api/camera/status")
async def get_camera_status() -> dict[str, Any]:
    cam = _get_active_camera()
    if cam is not None:
        return {
            "available": cam.is_available(),
            "stream_url": cam.get_stream_url(),
        }
    return {"available": False, "stream_url": None}


@app.get("/api/camera/stream")
async def get_camera_stream(
    request: Request,
    annotated: bool = Query(default=False),
    mask_color: BottleColor | None = Query(default=None),
) -> StreamingResponse:
    cam = _get_active_camera()
    if cam is None or not cam.is_available():
        raise HTTPException(status_code=503, detail="Raspberry Pi camera stream is not available")

    async def _guarded_stream():
        stream = cam.stream_mjpeg()
        buf = b""
        try:
            async for chunk in stream:
                if await request.is_disconnected():
                    break
                needs_flip = automation.config.camera_flip_h or automation.config.camera_flip_v
                if not annotated and mask_color is None and not needs_flip:
                    yield chunk
                    continue

                buf += chunk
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
                    if not annotated and mask_color is None:
                        out_jpeg = await asyncio.to_thread(
                            automation.detector.flip_jpeg, jpeg_bytes
                        )
                    else:
                        status_label = (
                            f"Mask: {mask_color}"
                            if mask_color
                            else f"{automation.config.mode} | {automation.phase}"
                        )
                        out_jpeg, _ = await asyncio.to_thread(
                            automation.detector.annotate_jpeg,
                            jpeg_bytes,
                            status_label,
                            mask_color,
                            update_state=False,
                        )
                    yield (
                        b"--frame\r\n"
                        b"Content-Type: image/jpeg\r\n"
                        + f"Content-Length: {len(out_jpeg)}\r\n\r\n".encode("ascii")
                        + out_jpeg
                        + b"\r\n"
                    )
        except (asyncio.CancelledError, GeneratorExit):
            return
        finally:
            try:
                await stream.aclose()
            except Exception:
                pass

    return StreamingResponse(
        _guarded_stream(),
        media_type="multipart/x-mixed-replace; boundary=frame",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@app.websocket("/ws/arm")
async def arm_websocket(websocket: WebSocket) -> None:
    await websocket.accept()
    manager.clients.add(websocket)
    try:
        await websocket.send_text(manager.driver.get_telemetry().model_dump_json())
        while True:
            raw_msg = await websocket.receive_text()
            response = await manager.handle_command(raw_msg)
            if response is not None:
                await websocket.send_text(response.model_dump_json())
    except WebSocketDisconnect:
        pass
    finally:
        manager.clients.discard(websocket)
