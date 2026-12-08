"""Raspberry Pi 3B+ Edge Server — drives servos over WebSocket and streams MJPEG camera."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse

from bt_server import PiBluetoothServer
from camera import PiCameraStreamer
from config import DEFAULT_SPEED_DPS, EDGE_HOST, EDGE_PORT, SERVO_CONFIGS, TELEMETRY_HZ
from conveyor_controller import PiConveyorController
from servo_controller import PiServoController

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

CAMERA_ONLY = os.environ.get("CAMERA_ONLY", "0") == "1"

controller = PiServoController(
    enabled=(not CAMERA_ONLY) and (os.environ.get("ARM_SERVOS_ENABLED", "1") != "0")
)
conveyor = PiConveyorController()
camera = PiCameraStreamer()
bt_server = PiBluetoothServer(controller, camera, conveyor)
clients: set[WebSocket] = set()
_broadcast_task: asyncio.Task[None] | None = None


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
    if CAMERA_ONLY:
        logger.info("Starting Raspberry Pi in minimal CAMERA_ONLY mode (zero pigpio/actuator load).")
        camera.start()
        if os.environ.get("ARM_BT_ENABLED", "0") == "1":
            bt_server.start()
    else:
        await controller.start()
        conveyor.start()
        camera.start()
        if os.environ.get("ARM_BT_ENABLED", "1") != "0":
            bt_server.start()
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
        bt_server.stop()
        camera.stop()
        if not CAMERA_ONLY:
            conveyor.stop()
            await controller.stop()


app = FastAPI(title="Robotic Arm — Raspberry Pi 3B+ Edge Node", lifespan=lifespan)


@app.get("/health")
async def health() -> dict:
    return {
        "status": "ok",
        "mode": "camera_only" if CAMERA_ONLY else "full",
        "hardware": "camera_only" if CAMERA_ONLY else controller.hardware_mode,
        "arm_pwm_enabled": False if CAMERA_ONLY else controller.pwm_enabled,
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
async def camera_mjpeg(request: Request) -> StreamingResponse:
    if not camera.is_available:
        raise HTTPException(status_code=503, detail="Camera is not available on this Raspberry Pi")
    return StreamingResponse(
        camera.mjpeg_generator(is_disconnected=request.is_disconnected),
        media_type="multipart/x-mixed-replace; boundary=frame",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )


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
                    conveyor.estop()
                elif cmd == "reset":
                    controller.reset()
                elif cmd == "set_belt":
                    conveyor.set_belt(
                        running=bool(msg.get("running", False)),
                        speed_hz=msg.get("speed_hz"),
                        direction=int(msg.get("direction", 1)),
                    )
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
