"""Behaviour on its own (no HTTP), with the dry-run stub and a fake client."""

import asyncio
import json

import pytest

from hub.behaviour import Behaviour
from hub.motion_stub import StubMotionController
from hub.state import HubState


class FakeClient:
    def __init__(self):
        self.closed = False
        self.msgs = []

    async def send_str(self, data):
        self.msgs.append(json.loads(data))

    def of(self, mtype):
        return [m for m in self.msgs if m["type"] == mtype]


@pytest.fixture
async def rig():
    state, stub, client = HubState(), StubMotionController(dry_run=True), FakeClient()
    state.clients.add(client)
    b = Behaviour(state, stub, idle_sleep_s=600, fault_poll_s=0, happy_hold_s=0)
    await b.start()
    yield b, state, stub, client
    await b.stop()
    await state.close()


async def test_starts_asleep_like_the_arm(rig):
    b, state, stub, _ = rig
    assert state.sleeping is True and state.expression == "sleeping"


async def test_notification_wakes_and_gets_attention(rig):
    b, state, stub, client = rig
    await b.on_notification("cal", "Standup", priority="high")
    assert stub.call_names() == ["wake", "attention"]
    assert state.sleeping is False
    assert client.of("state")[-1] == {"type": "state", "sleeping": False}
    assert client.of("face")[-1]["expression"] == "alert"
    assert client.of("notify")[-1]["title"] == "Standup"


async def test_notification_when_awake_skips_wake_and_normal_is_surprised(rig):
    b, state, stub, client = rig
    await b.on_notification("a", "one")
    stub.clear_calls()
    await b.on_notification("b", "two", priority="normal")
    assert stub.call_names() == ["attention"]
    assert client.of("face")[-1]["expression"] == "surprised"


async def test_gesture_override_and_none(rig):
    b, state, stub, client = rig
    await b.on_notification("t", "quiet", gesture="none")
    assert stub.call_names() == []  # arm stays still, even asleep
    assert client.of("notify")  # card still shown
    await b.on_notification("t", "nod please", gesture="nod")
    assert stub.call_names() == ["wake", "nod"]


async def test_tap_face_is_happy_and_nods_once(rig):
    b, state, stub, client = rig
    await b.on_tap(0.5, 0.5)
    assert stub.calls == [("wake", (), {}), ("nod", (), {"times": 1})]
    assert client.of("face")[-1]["expression"] == "happy"


async def test_happy_returns_to_neutral(rig):
    b, state, stub, client = rig
    b.happy_hold_s = 0.05
    await b.on_tap(0.5, 0.5)
    await asyncio.sleep(0.15)
    assert client.of("face")[-1]["expression"] == "neutral"


async def test_idle_goes_to_sleep(rig):
    b, state, stub, client = rig
    b.idle_sleep_s = 0.15
    await b.on_notification("t", "wake up", ttl_s=0.05)
    assert state.sleeping is False
    await asyncio.sleep(0.1)
    assert "sleep" not in stub.call_names()
    await asyncio.sleep(0.25)
    assert stub.call_names()[-1] == "sleep"
    assert state.sleeping is True
    assert client.of("face")[-1]["expression"] == "sleeping"
    assert client.of("state")[-1]["sleeping"] is True


async def test_activity_resets_idle_timer(rig):
    b, state, stub, client = rig
    b.idle_sleep_s = 0.2
    await b.on_tap(0.5, 0.5)
    for _ in range(3):
        await asyncio.sleep(0.12)
        await b.on_tap(0.5, 0.5)
    assert "sleep" not in stub.call_names()
    await asyncio.sleep(0.3)
    assert stub.call_names()[-1] == "sleep"


async def test_motion_fault_is_sad_and_sleeps(rig):
    b, state, stub, client = rig
    await b.on_tap(0.5, 0.5)
    stub.fault = "overheat: elbow_flex 72 C"
    await b.check_fault()
    assert stub.call_names()[-1] == "sleep"
    assert client.of("face")[-1]["expression"] == "sad"
    st = client.of("state")[-1]
    assert st["sleeping"] is True and "elbow_flex" in st["text"]
    # same fault again: no repeat
    stub.clear_calls()
    await b.check_fault()
    assert stub.call_names() == []


async def test_fault_poller_runs(rig):
    b, state, stub, client = rig
    await b.stop()
    b2 = Behaviour(state, stub, idle_sleep_s=0, fault_poll_s=0.05)
    await b2.start()
    stub.fault = "overheat: shoulder_lift 71C"
    await asyncio.sleep(0.2)
    assert client.of("face")[-1]["expression"] == "sad"
    await b2.stop()


async def test_fault_is_latched_no_automatic_motion(rig):
    b, state, stub, client = rig
    await b.on_tap(0.5, 0.5)
    stub.fault = "stall: shoulder_lift"
    await b.check_fault()
    stub.clear_calls()
    await b.on_notification("claude-code", "done")       # e.g. a Stop hook every turn
    await b.on_notification("t", "nod", gesture="nod")
    await b.on_tap(0.5, 0.5)
    await b.on_idle()
    assert stub.call_names() == []
    assert client.of("notify")[-1]["title"] == "nod"      # cards still show
    assert state.expression in ("alert", "surprised")
    # fault clears → arm stays folded, face sleeping, next event wakes normally
    stub.fault = None
    await b.check_fault()
    assert b.fault_active is False and state.sleeping is True
    assert client.of("face")[-1]["expression"] == "sleeping"
    await b.on_notification("t", "back")
    assert stub.call_names() == ["wake", "attention"]


async def test_card_expiry_while_faulted_returns_to_sad(rig):
    b, state, stub, client = rig
    stub.fault = "overheat"
    await b.check_fault()
    await b.on_notification("t", "x", ttl_s=0.05)
    await asyncio.sleep(0.15)
    assert client.of("face")[-1]["expression"] == "sad"


async def test_card_expiry_while_asleep_returns_to_sleeping(rig):
    b, state, stub, client = rig
    await b.on_notification("t", "quiet", gesture="none", ttl_s=0.05)
    assert state.sleeping is True
    assert client.of("face")[-1]["expression"] == "surprised"
    await asyncio.sleep(0.15)
    assert client.of("face")[-1]["expression"] == "sleeping"


def test_loader_falls_back_on_broken_controller(tmp_path, monkeypatch):
    import sys
    from hub.motion_stub import StubMotionController, load_motion_controller
    pkg = tmp_path / "motion"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    (pkg / "controller.py").write_text("this is not python(\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    for m in ("motion", "motion.controller"):
        monkeypatch.delitem(sys.modules, m, raising=False)
    ctrl, desc = load_motion_controller(arm=False)
    assert isinstance(ctrl, StubMotionController) and "stub" in desc
    with pytest.raises(RuntimeError):
        load_motion_controller(arm=True)
    for m in ("motion", "motion.controller"):
        monkeypatch.delitem(sys.modules, m, raising=False)


async def test_stall_fault_holds_instead_of_folding(rig):
    b, state, stub, client = rig
    await b.on_tap(0.5, 0.5)
    stub.clear_calls()
    stub.fault = "stall on shoulder_lift"
    await b.check_fault()
    assert stub.call_names() == ["stop"]
    assert client.of("face")[-1]["expression"] == "sad"
