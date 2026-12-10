from __future__ import annotations

import asyncio
import importlib
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

PI_DIR = Path(__file__).resolve().parents[2] / "drivers" / "raspberry_pi"


def _load_pi_module(name: str):
    if str(PI_DIR) not in sys.path:
        sys.path.insert(0, str(PI_DIR))
    return importlib.import_module(name)


def test_pi_conveyor_controller_estop_latch_blocks_until_reset(tmp_path: Path) -> None:
    cc_mod = _load_pi_module("conveyor_controller")

    fake_pi = MagicMock()
    fake_pi.connected = True
    ctrl = cc_mod.PiConveyorController(defaults_path=tmp_path / "pi_gate_defaults.json")
    ctrl._pi = fake_pi

    ctrl.set_belt(True, speed_hz=900, direction=1)
    assert ctrl.get_state()["belt_running"] is True

    ctrl.estop()
    assert ctrl.get_state()["belt_running"] is False

    with pytest.raises(RuntimeError, match="ESTOPPED"):
        ctrl.set_belt(True, speed_hz=900, direction=1)

    with pytest.raises(RuntimeError, match="ESTOPPED"):
        ctrl.set_gate("red", 95.0)

    ctrl.reset()
    ctrl.set_belt(True, speed_hz=900, direction=1)
    assert ctrl.get_state()["belt_running"] is True


def test_pi_servo_controller_estop_guards_config_and_updates_home() -> None:
    sc_mod = _load_pi_module("servo_controller")
    fake_pi = MagicMock()
    fake_pi.connected = True
    ctrl = sc_mod.PiServoController()

    async def _run() -> None:
        ctrl._pi = fake_pi
        ctrl._state = "READY"
        ctrl.update_joint_configs([
            {"id": i, "min_angle": 10.0, "max_angle": 170.0, "home_angle": 85.0, "inverted": False}
            for i in range(6)
        ])
        assert ctrl._home_angles == [85.0] * 6

        ctrl.estop()
        assert ctrl._state == "ESTOPPED"
        fake_pi.set_servo_pulsewidth.reset_mock()
        ctrl.set_inversions([False] * 6)
        ctrl.update_joint_configs([
            {"id": i, "min_angle": 0.0, "max_angle": 180.0, "home_angle": 90.0, "inverted": False}
            for i in range(6)
        ])
        assert not fake_pi.set_servo_pulsewidth.called

    asyncio.run(_run())


def test_bt_server_frame_parser_survives_stray_gt_and_handles_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    bt_mod = _load_pi_module("bt_server")

    controller = MagicMock()
    controller.get_telemetry.return_value = {
        "angles": [90.0] * 6,
        "targets": [90.0] * 6,
        "state": "READY",
        "camera_available": False,
    }
    conveyor = MagicMock()
    camera = MagicMock()
    srv = bt_mod.PiBluetoothServer(controller=controller, camera=camera, conveyor=conveyor)

    class FakeClientSocket:
        def __init__(self, chunks: list[bytes]) -> None:
            self._chunks = list(chunks)
            self.sent: list[bytes] = []

        def settimeout(self, _t: float) -> None:
            pass

        def recv(self, _n: int) -> bytes:
            if self._chunks:
                return self._chunks.pop(0)
            return b""

        def sendall(self, data: bytes) -> None:
            self.sent.append(data)

        def close(self) -> None:
            pass

    monkeypatch.setattr(bt_mod.select, "select", lambda r, w, e, t: (r, [], []))

    # Stray '>' before '<' previously raised ValueError and killed _accept_thread
    sock = FakeClientSocket([
        b"garbage><P><L:10,170,15,165,0,180,0,180,0,180,75,180><R>",
    ])
    srv._running = True
    srv._handle_client(sock)

    assert any(b"<PONG>" in s for s in sock.sent)
    controller.update_joint_configs.assert_called_once()
    conveyor.reset.assert_called_once()
