import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.main import app


def _recv_non_telemetry(ws, max_messages: int = 25) -> dict:
    for _ in range(max_messages):
        msg = ws.receive_json()
        if msg.get("type") != "telemetry":
            return msg
    raise AssertionError(f"Did not receive non-telemetry message within {max_messages} frames")


def test_health_and_joints_endpoints() -> None:
    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"

        joints = client.get("/api/joints")
        assert joints.status_code == 200
        data = joints.json()
        assert len(data) == 6
        assert data[0]["name"] == "Base"
        assert data[5]["name"] == "Gripper"


def test_websocket_command_and_estop_flow() -> None:
    with TestClient(app) as client:
        with client.websocket_connect("/ws/arm") as ws:
            initial = ws.receive_json()
            assert initial["type"] == "telemetry"
            assert initial["driver"] == "mock"
            assert initial["state"] == "READY"
            assert len(initial["angles"]) == 6

            # Send move command
            ws.send_json({
                "type": "set_joints",
                "angles": [120, 60, 110, 45, 90, 50],
                "speed_dps": 90,
            })

            # Trigger E-Stop
            ws.send_json({"type": "estop"})
            msg = _recv_non_telemetry(ws)
            assert msg["type"] == "status"
            assert "EMERGENCY STOP" in msg["message"]

            # Moving while E-Stopped should return an error
            ws.send_json({
                "type": "set_joints",
                "angles": [90, 90, 90, 90, 90, 30],
                "speed_dps": 45,
            })
            err = _recv_non_telemetry(ws)
            assert err["type"] == "error"
            assert "ESTOPPED" in err["message"]

            # Reset should restore READY state
            ws.send_json({"type": "reset"})
            reset_msg = _recv_non_telemetry(ws)
            assert reset_msg["type"] == "status"
            assert "READY" in reset_msg["message"]


def test_websocket_rejects_disallowed_origin_cswsh() -> None:
    with TestClient(app) as client:
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with client.websocket_connect("/ws/arm", headers={"origin": "https://evil.example"}):
                pass
        assert exc_info.value.code == 1008

        # Allowed origin succeeds
        with client.websocket_connect("/ws/arm", headers={"origin": "http://localhost:5173"}) as ws:
            initial = ws.receive_json()
            assert initial["type"] == "telemetry"


def test_control_endpoints_validate_bounds_and_finite_values() -> None:
    with TestClient(app) as client:
        assert client.post("/api/automation/gate", json={"color": "red", "angle": 999.0}).status_code == 422
        assert client.post("/api/automation/gate", json={"color": "red", "angle": -5.0}).status_code == 422
        assert client.post("/api/automation/belt", json={"running": True, "speed_hz": 50, "direction": 1}).status_code == 422
        assert client.post("/api/automation/belt", json={"running": True, "speed_hz": 1000, "direction": 0}).status_code == 422
