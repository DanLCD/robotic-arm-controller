"""Raspberry Pi 3B+ Edge Server — drives servos over WebSocket and streams MJPEG camera."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, StreamingResponse

from bt_server import PiBluetoothServer
from camera import PiCameraStreamer
from color_detector import OPENCV_AVAILABLE
from config import DEFAULT_SPEED_DPS, EDGE_HOST, EDGE_PORT, SERVO_CONFIGS, TELEMETRY_HZ
from conveyor_controller import PiConveyorController
from edge_automation import PiEdgeAutomation
from servo_controller import PiServoController

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

DASHBOARD_PATH = Path(__file__).resolve().parent / "dashboard.html"

controller = PiServoController(enabled=os.environ.get("ARM_SERVOS_ENABLED", "1") != "0")
conveyor = PiConveyorController()
camera = PiCameraStreamer()
clients: set[WebSocket] = set()
_broadcast_task: asyncio.Task[None] | None = None


async def _broadcast_bottle_detected(color: str, area_pct: float) -> None:
    payload = json.dumps(
        {"type": "bottle_detected", "color": color, "area_pct": round(area_pct, 1)}
    )
    dead: list[WebSocket] = []
    for ws in list(clients):
        try:
            await ws.send_text(payload)
        except Exception:
            dead.append(ws)
    for ws in dead:
        clients.discard(ws)
    bt_server.notify_bottle_detected(color)


edge_auto = PiEdgeAutomation(
    camera=camera,
    conveyor=conveyor,
    on_bottle_detected=_broadcast_bottle_detected,
)
bt_server = PiBluetoothServer(controller, camera, conveyor, edge_auto=edge_auto)


async def _broadcast_loop() -> None:
    interval = 1.0 / TELEMETRY_HZ
    while True:
        if clients:
            payload = json.dumps(controller.get_telemetry(camera.is_available))
            dead: list[WebSocket] = []
            for ws in list(clients):
                try:
                    await ws.send_text(payload)
                except Exception:
                    dead.append(ws)
            for ws in dead:
                clients.discard(ws)
        await asyncio.sleep(interval)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _broadcast_task
    await controller.start()
    conveyor.start()
    edge_auto.apply_boot_conveyor_settings()
    camera.start()
    if os.environ.get("ARM_BT_ENABLED", "1") != "0":
        bt_server.start()
    if edge_auto.config.get("auto_start_on_boot") and OPENCV_AVAILABLE:
        try:
            await edge_auto.start("sorting")
        except Exception as exc:
            logger.warning("Auto-start on boot failed: %s", exc)
    _broadcast_task = asyncio.create_task(_broadcast_loop())
    try:
        yield
    finally:
        if _broadcast_task is not None:
            _broadcast_task.cancel()
            try:
                await _broadcast_task
            except asyncio.CancelledError:
                pass
        await edge_auto.stop()
        bt_server.stop()
        camera.stop()
        conveyor.stop()
        await controller.stop()


app = FastAPI(title="Robotic Arm — Raspberry Pi 3B+ Edge Node", lifespan=lifespan)


@app.get("/", response_class=HTMLResponse)
async def dashboard() -> HTMLResponse:
    if DASHBOARD_PATH.exists():
        return HTMLResponse(DASHBOARD_PATH.read_text(encoding="utf-8"))
    return HTMLResponse("<h1>Robotic Arm Edge Node</h1>")


@app.get("/health")
async def health() -> dict:
    return {
        "status": "ok",
        "hardware": controller.hardware_mode,
        "arm_pwm_enabled": controller.pwm_enabled,
        "opencv_available": OPENCV_AVAILABLE,
        "edge_automation_running": edge_auto.running,
        "camera_available": camera.is_available,
        "camera_backend": camera.backend_name,
        "bluetooth_listening": bt_server.is_available,
        "bluetooth_client_connected": bt_server.client_connected,
        "pins": [
            {
                "joint": f"J{c.joint_id}",
                "name": c.name,
                "bcm_gpio": c.bcm_gpio,
                "physical_pin": c.physical_pin,
                "inverted": c.inverted,
            }
            for c in SERVO_CONFIGS
        ],
    }


@app.get("/camera/mjpeg")
async def camera_mjpeg(
    request: Request,
    annotated: bool = Query(default=False),
    mask_color: str | None = Query(default=None),
) -> StreamingResponse:
    if not camera.is_available:
        raise HTTPException(status_code=503, detail="Camera is not available on this Raspberry Pi")

    if not annotated and mask_color is None:
        stream_gen = camera.mjpeg_generator(is_disconnected=request.is_disconnected)
    else:
        async def _annotated_gen():
            last_seq = -1
            interval = 1.0 / 8.0
            try:
                while camera.is_available:
                    if await request.is_disconnected():
                        break
                    bgr, seq = camera.get_latest_bgr()
                    if bgr is not None and seq != last_seq:
                        last_seq = seq
                        status_label = f"Mask: {mask_color}" if mask_color else f"Pi | {edge_auto.phase}"
                        jpg = edge_auto.detector.annotate_bgr(
                            bgr,
                            status_text=status_label,
                            mask_color=mask_color if mask_color in ("red", "blue", "yellow") else None,  # type: ignore[arg-type]
                        )
                        if jpg:
                            yield (
                                b"--frame\r\n"
                                b"Content-Type: image/jpeg\r\n"
                                + f"Content-Length: {len(jpg)}\r\n\r\n".encode("ascii")
                                + jpg
                                + b"\r\n"
                            )
                    await asyncio.sleep(interval)
            except (asyncio.CancelledError, GeneratorExit):
                return

        stream_gen = _annotated_gen()

    return StreamingResponse(
        stream_gen,
        media_type="multipart/x-mixed-replace; boundary=frame",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/automation/state")
async def get_edge_automation_state() -> dict[str, Any]:
    return edge_auto.get_state()


@app.put("/automation/config")
async def update_edge_automation_config(payload: dict[str, Any]) -> dict[str, Any]:
    return edge_auto.update_config(payload)


@app.post("/automation/start")
async def start_edge_automation(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    mode = payload.get("mode") if isinstance(payload, dict) else None
    try:
        return await edge_auto.start(mode)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/automation/stop")
async def stop_edge_automation() -> dict[str, Any]:
    return await edge_auto.stop()


@app.post("/automation/reset-counts")
async def reset_edge_automation_counts() -> dict[str, Any]:
    return edge_auto.reset_counts()


@app.post("/automation/calibrate-color/{color}")
async def calibrate_edge_color(color: str) -> dict[str, Any]:
    try:
        ranges = edge_auto.calibrate_color(color)  # type: ignore[arg-type]
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"color": color, "hsv_ranges": ranges, "state": edge_auto.get_state()}


@app.post("/automation/reset-colors")
async def reset_edge_colors() -> dict[str, Any]:
    return edge_auto.reset_colors()


@app.post("/automation/belt")
async def control_edge_belt(payload: dict[str, Any]) -> dict[str, Any]:
    conveyor.set_belt(
        running=bool(payload.get("running", False)),
        speed_hz=payload.get("speed_hz"),
        direction=int(payload.get("direction", 1)),
    )
    return edge_auto.get_state()


@app.post("/automation/gate")
async def control_edge_gate(payload: dict[str, Any]) -> dict[str, Any]:
    try:
        conveyor.set_gate(str(payload["color"]), float(payload["angle"]))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return edge_auto.get_state()


@app.websocket("/ws/arm")
async def arm_ws(websocket: WebSocket) -> None:
    await websocket.accept()
    clients.add(websocket)
    try:
        await websocket.send_text(json.dumps(controller.get_telemetry(camera.is_available)))
        while True:
            raw = await websocket.receive_text()
            try:
                msg = json.loads(raw)
                cmd = msg.get("type")
                if cmd == "set_joints":
                    controller.set_joints(
                        msg["angles"],
                        float(msg.get("speed_dps", DEFAULT_SPEED_DPS)),
                    )
                elif cmd == "home":
                    controller.home()
                elif cmd == "estop":
                    controller.estop()
                    await edge_auto.estop()
                elif cmd == "reset":
                    controller.reset()
                elif cmd == "set_belt":
                    conveyor.set_belt(
                        running=bool(msg.get("running", False)),
                        speed_hz=msg.get("speed_hz"),
                        direction=int(msg.get("direction", 1)),
                    )
                elif cmd == "set_belt_invert":
                    conveyor.set_belt_invert(bool(msg.get("inverted", False)))
                    edge_auto.update_config({"belt_invert": bool(msg.get("inverted", False))})
                elif cmd == "set_gate":
                    conveyor.set_gate(str(msg["color"]), float(msg["angle"]))
                elif cmd == "set_gate_config":
                    conveyor.update_gate_defaults(msg["gates"])
                elif cmd == "set_joint_config":
                    controller.update_joint_configs(msg["joints"])
                elif cmd == "set_arm_pwm":
                    controller.set_pwm_enabled(bool(msg.get("enabled", True)))
                else:
                    await websocket.send_text(
                        json.dumps({"type": "error", "message": f"Unknown command: {cmd}"})
                    )
            except Exception as exc:
                await websocket.send_text(json.dumps({"type": "error", "message": str(exc)}))
    except WebSocketDisconnect:
        pass
    finally:
        clients.discard(websocket)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("server:app", host=EDGE_HOST, port=EDGE_PORT, reload=False)
