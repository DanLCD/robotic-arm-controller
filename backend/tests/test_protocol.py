import pytest

from app.drivers.base import clamp_angles, clamp_speed
from app.drivers.serial_mega import encode_move_frame, parse_serial_frame


def test_clamp_angles_respects_mechanical_limits() -> None:
    raw = [-20.0, -5.0, 200.0, 90.0, 250.0, 30.0]
    clamped = clamp_angles(raw)
    assert clamped == [0.0, 0.0, 180.0, 90.0, 180.0, 75.0]


def test_clamp_angles_rejects_wrong_length() -> None:
    with pytest.raises(ValueError, match="Expected 6 joint angles"):
        clamp_angles([90.0, 90.0])


def test_clamp_speed_bounds() -> None:
    assert clamp_speed(1.0) == 5.0
    assert clamp_speed(500.0) == 180.0
    assert clamp_speed(60.0) == 60.0


def test_encode_move_frame() -> None:
    frame = encode_move_frame([90, 45, 120, 90, 90, 90], 60)
    assert frame == b"<M:90.0,45.0,120.0,90.0,90.0,90.0,60.0>\n"


def test_parse_serial_telemetry_frame() -> None:
    kind, payload = parse_serial_frame("TEL:90.0,45.0,120.0,90.0,90.0,30.0,MOVING")
    assert kind == "TEL"
    angles, state = payload
    assert angles == [90.0, 45.0, 120.0, 90.0, 90.0, 30.0]
    assert state == "MOVING"


def test_parse_serial_control_frames() -> None:
    assert parse_serial_frame("<OK:M>") == ("OK", "M")
    assert parse_serial_frame("<ERR:ESTOPPED>") == ("ERR", "ESTOPPED")
    assert parse_serial_frame("<PONG>") == ("PONG", None)
    assert parse_serial_frame("TEL:1,2,3,READY")[0] == "ERR"


def test_serial_write_timeout_closes_port_and_disconnects() -> None:
    import asyncio
    import serial
    from app.drivers.serial_mega import SerialMegaDriver

    class FailingSerial:
        def __init__(self) -> None:
            self.is_open = True
            self.closed = False

        def write(self, _data: bytes) -> int:
            raise serial.SerialTimeoutException("Write timeout")

        def close(self) -> None:
            self.is_open = False
            self.closed = True

    driver = SerialMegaDriver(port="COM99")
    fake = FailingSerial()
    driver._serial = fake  # type: ignore[assignment]
    driver._running = True
    driver._state = "READY"

    with pytest.raises(RuntimeError, match="port closed"):
        asyncio.run(driver.set_joints([90, 90, 90, 90, 90, 90], 45))

    assert fake.closed is True
    assert driver._serial is None
    assert driver.get_telemetry().state == "DISCONNECTED"


def test_normalize_pi_urls() -> None:
    from app.drivers.pi_edge import normalize_pi_urls

    assert normalize_pi_urls("192.168.1.50:8001") == (
        "http://192.168.1.50:8001",
        "ws://192.168.1.50:8001/ws/arm",
    )
    assert normalize_pi_urls("http://raspberrypi.local:8001/") == (
        "http://raspberrypi.local:8001",
        "ws://raspberrypi.local:8001/ws/arm",
    )
    assert normalize_pi_urls("wss://arm.example.com/ws/arm") == (
        "https://arm.example.com",
        "wss://arm.example.com/ws/arm",
    )


def test_parse_bt_frames_telemetry_and_camera() -> None:
    import base64
    from app.drivers.pi_bluetooth import parse_bt_frame

    kind, payload = parse_bt_frame("<TEL:90.0,130.0,180.0,0.0,90.0,75.0,READY,1>")
    assert kind == "TEL"
    angles, state, cam_avail = payload
    assert angles == [90.0, 130.0, 180.0, 0.0, 90.0, 75.0]
    assert state == "READY"
    assert cam_avail is True

    fake_jpeg = b"\xff\xd8\xff\xe0test-jpeg\xff\xd9"
    b64 = base64.b64encode(fake_jpeg).decode("ascii")
    img_kind, img_bytes = parse_bt_frame(f"<IMG:{b64}>")
    assert img_kind == "IMG"
    assert img_bytes == fake_jpeg


def test_clamp_angles_rejects_nan_and_inf() -> None:
    with pytest.raises(ValueError, match="finite"):
        clamp_angles([float("nan"), 90, 90, 90, 90, 90])
    with pytest.raises(ValueError, match="finite"):
        clamp_angles([90, float("inf"), 90, 90, 90, 90])


def test_normalize_pi_urls_rejects_malformed_url() -> None:
    from app.drivers.pi_edge import normalize_pi_urls

    with pytest.raises(ValueError):
        normalize_pi_urls("http://")
    with pytest.raises(ValueError):
        normalize_pi_urls("ftp://192.168.1.50:8001")


def test_estop_while_disconnected_does_not_corrupt_driver_state() -> None:
    import asyncio
    from app.drivers.serial_mega import SerialMegaDriver

    async def _run() -> None:
        mega = SerialMegaDriver(port="COM99")
        with pytest.raises(RuntimeError):
            await mega.estop()
        tel = mega.get_telemetry()
        assert tel.state == "DISCONNECTED"

    asyncio.run(_run())
