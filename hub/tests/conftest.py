import asyncio

import pytest

from hub.config import HubConfig
from hub.motion_stub import StubMotionController
from hub.server import create_app

TOKEN = "test-token"
H = {"X-Hub-Token": TOKEN}


@pytest.fixture
def stub():
    return StubMotionController(dry_run=True)


@pytest.fixture
def make_client(aiohttp_client, stub, tmp_path):
    async def _make(idle_sleep_s=600.0, fault_poll_s=0.0, happy_hold_s=0.0, face_dir=None):
        cfg = HubConfig(token=TOKEN, idle_sleep_s=idle_sleep_s, fault_poll_s=fault_poll_s,
                        happy_hold_s=happy_hold_s, face_dir=face_dir or tmp_path / "face",
                        certs_dir=tmp_path / "certs")
        return await aiohttp_client(create_app(cfg, stub))
    return _make


async def recv_until(ws, mtype, timeout=2.0):
    """Read frames until one of `mtype` arrives; return it."""
    async def _loop():
        while True:
            msg = await ws.receive_json()
            if msg.get("type") == mtype:
                return msg
    return await asyncio.wait_for(_loop(), timeout)


async def drain(ws, n, timeout=2.0):
    return [await asyncio.wait_for(ws.receive_json(), timeout) for _ in range(n)]
