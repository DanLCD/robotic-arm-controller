"""Tests for shared camera fan-out hub, instant cached first frame, and warm keep-alive."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from app.drivers.pi_bluetooth import PiBluetoothCameraProvider
from app.drivers.pi_edge import PiCameraStreamProvider

FAKE_JPEG_1 = b"\xff\xd8\xff\xe0frame-one\xff\xd9"
FAKE_JPEG_2 = b"\xff\xd8\xff\xe0frame-two\xff\xd9"


class StubPiCameraProvider(PiCameraStreamProvider):
    """Overrides upstream HTTP bytes with an in-memory async stream for testing."""

    def __init__(self, *, idle_grace_s: float = 0.2) -> None:
        super().__init__("http://127.0.0.1:8001", idle_grace_s=idle_grace_s)
        self.upstream_connections = 0
        self.release_second = asyncio.Event()

    async def _iter_upstream_bytes(self) -> AsyncIterator[bytes]:
        self.upstream_connections += 1
        yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + FAKE_JPEG_1 + b"\r\n"
        await self.release_second.wait()
        yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + FAKE_JPEG_2 + b"\r\n"
        # Stay open until cancelled
        while True:
            await asyncio.sleep(1.0)


def test_wifi_camera_hub_shares_one_upstream_and_replays_cached_frame() -> None:
    async def _run() -> None:
        cam = StubPiCameraProvider(idle_grace_s=0.3)
        cam.set_available(True)

        # Viewer 1 connects and receives frame 1
        s1 = cam.stream_mjpeg()
        chunk1 = await anext(s1)
        assert FAKE_JPEG_1 in chunk1
        assert cam.upstream_connections == 1
        assert cam.get_latest_frame() == FAKE_JPEG_1

        # Viewer 1 closes (simulating closing popup / opening calibration modal)
        await s1.aclose()

        # Viewer 2 opens immediately within grace period:
        # - gets cached frame 1 instantly
        # - reuses the SAME upstream connection (no reconnect!)
        s2 = cam.stream_mjpeg()
        chunk2 = await anext(s2)
        assert FAKE_JPEG_1 in chunk2
        assert cam.upstream_connections == 1

        # Next live frame arrives for Viewer 2
        cam.release_second.set()
        chunk3 = await anext(s2)
        assert FAKE_JPEG_2 in chunk3
        assert cam.get_latest_frame() == FAKE_JPEG_2

        await s2.aclose()
        await cam.close()

    asyncio.run(_run())


def test_bt_camera_provider_grace_period_avoids_c0_c1_thrashing() -> None:
    async def _run() -> None:
        toggles: list[bool] = []

        async def on_toggle(enabled: bool) -> None:
            toggles.append(enabled)

        cam = PiBluetoothCameraProvider(on_stream_toggle=on_toggle, idle_grace_s=0.15)
        cam.push_frame(FAKE_JPEG_1)

        # Viewer 1 opens -> sends <C:1>
        s1 = cam.stream_mjpeg()
        chunk1 = await anext(s1)
        assert FAKE_JPEG_1 in chunk1
        assert toggles == [True]

        # Viewer 1 closes, Viewer 2 opens 20ms later (well inside 150ms grace period)
        await s1.aclose()
        await asyncio.sleep(0.02)
        s2 = cam.stream_mjpeg()
        chunk2 = await anext(s2)
        assert FAKE_JPEG_1 in chunk2
        # Never sent <C:0> or duplicate <C:1>!
        assert toggles == [True]

        # Once all viewers close and grace period elapses, <C:0> is finally sent
        await s2.aclose()
        await asyncio.sleep(0.22)
        assert toggles == [True, False]

    asyncio.run(_run())
