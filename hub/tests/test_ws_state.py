import asyncio

from hub.tests.conftest import H, TOKEN, drain, recv_until


async def test_hello_gets_state_sync(make_client):
    c = await make_client()
    r = await c.post("/notify", json={"source": "cal", "title": "Standup", "ttl_s": 30,
                                      "icon": "📅", "priority": "high"}, headers=H)
    card_id = (await r.json())["id"]
    ws = await c.ws_connect(f"/ws?token={TOKEN}")
    await ws.send_json({"type": "hello", "w": 390, "h": 844, "ua": "test"})
    face, orient, state, card = await drain(ws, 4)
    assert face == {"type": "face", "expression": "alert"}
    assert orient == {"type": "orientation", "value": "portrait"}
    assert state == {"type": "state", "sleeping": False}
    assert card["type"] == "notify" and card["id"] == card_id and card["icon"] == "📅"
    assert 0 < card["ttl_s"] <= 30
    await ws.send_json({"type": "ping", "t": 123})
    assert await recv_until(ws, "pong") == {"type": "pong", "t": 123}
    await ws.close()


async def test_ws_header_token_and_broadcast(make_client):
    c = await make_client()
    ws = await c.ws_connect("/ws", headers=H)
    await c.post("/face", json={"expression": "thinking", "look": {"x": 0.5, "y": -0.2}}, headers=H)
    msg = await recv_until(ws, "face")
    assert msg == {"type": "face", "expression": "thinking", "look": {"x": 0.5, "y": -0.2}}
    h = await (await c.get("/health")).json()
    assert h["clients"] == 1
    await ws.close()


async def test_card_ttl_expiry(make_client):
    c = await make_client()
    ws = await c.ws_connect("/ws", headers=H)
    r = await c.post("/notify", json={"source": "t", "title": "short", "ttl_s": 0.2}, headers=H)
    card_id = (await r.json())["id"]
    note = await recv_until(ws, "notify")
    assert note["id"] == card_id and note["ttl_s"] == 0.2
    assert (await (await c.get("/health")).json())["cards"] == 1
    dismiss = await recv_until(ws, "dismiss", timeout=2)
    assert dismiss == {"type": "dismiss", "id": card_id}
    # last card gone → face back to neutral
    assert (await recv_until(ws, "face"))["expression"] == "neutral"
    assert (await (await c.get("/health")).json())["cards"] == 0
    await ws.close()


async def test_tap_on_card_dismisses(make_client):
    c = await make_client()
    ws = await c.ws_connect("/ws", headers=H)
    r = await c.post("/notify", json={"source": "t", "title": "x", "ttl_s": 60}, headers=H)
    card_id = (await r.json())["id"]
    await recv_until(ws, "notify")
    await ws.send_json({"type": "tap", "x": 0.5, "y": 0.2, "card_id": card_id})
    assert (await recv_until(ws, "dismiss"))["id"] == card_id
    await ws.close()


async def test_orientation_broadcast_from_motion(make_client, stub):
    c = await make_client()
    ws = await c.ws_connect("/ws", headers=H)
    r = await c.post("/motion", json={"action": "set_orientation", "args": ["landscape_left"]},
                     headers=H)
    assert r.status == 202
    assert await recv_until(ws, "orientation") == {"type": "orientation", "value": "landscape_left"}
    assert stub.orientation == "landscape_left"
    await ws.close()
