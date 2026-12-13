import aiohttp

from hub.tests.conftest import H, TOKEN


async def test_notify_requires_token(make_client):
    c = await make_client()
    body = {"source": "test", "title": "hi"}
    r = await c.post("/notify", json=body)
    assert r.status == 401
    r = await c.post("/notify", json=body, headers={"X-Hub-Token": "wrong"})
    assert r.status == 401
    r = await c.post("/notify", json=body, headers=H)
    assert r.status == 202
    assert isinstance((await r.json())["id"], str)
    r = await c.post(f"/notify?token={TOKEN}", json=body)
    assert r.status == 202


async def test_notify_validation(make_client):
    c = await make_client()
    for bad in ({"title": "no source"}, {"source": "s"}, {"source": "s", "title": "t", "priority": "x"},
                {"source": "s", "title": "t", "ttl_s": -1}, {"source": "s", "title": "t", "ttl_s": "5"},
                {"source": "s", "title": "t", "gesture": "open_gripper"}):
        r = await c.post("/notify", json=bad, headers=H)
        assert r.status == 400, bad
    r = await c.post("/notify", data="not json", headers=H)
    assert r.status == 400


async def test_face_and_motion_need_token_and_validate(make_client, stub):
    c = await make_client()
    assert (await c.post("/face", json={"expression": "happy"})).status == 401
    assert (await c.post("/motion", json={"action": "nod"})).status == 401
    assert (await c.post("/face", json={"expression": "angry"}, headers=H)).status == 400
    assert (await c.post("/face", json={"expression": "happy", "look": {"x": 2, "y": 0}},
                         headers=H)).status == 204
    assert (await c.post("/motion", json={"action": "status"}, headers=H)).status == 400
    assert (await c.post("/motion", json={"action": "__init__"}, headers=H)).status == 400
    assert (await c.post("/motion", json={"action": "set_orientation", "args": ["sideways"]},
                         headers=H)).status == 400
    assert (await c.post("/motion", json={"action": "nod", "args": {"bogus": 1}},
                         headers=H)).status == 400
    r = await c.post("/motion", json={"action": "nod", "args": {"times": 3}}, headers=H)
    assert r.status == 202
    assert stub.calls[-1] == ("nod", (), {"times": 3})


async def test_health(make_client):
    c = await make_client()
    r = await c.get("/health")
    assert r.status == 200
    j = await r.json()
    assert j["ok"] is True and j["clients"] == 0
    assert j["arm"]["dry_run"] is True and j["arm"]["connected"] is False
    assert set(j["arm"]) >= {"connected", "dry_run", "sleeping", "temps", "loads"}


async def test_static(make_client, tmp_path):
    c = await make_client()
    r = await c.get("/")  # no face/ yet: placeholder
    assert r.status == 200 and "does not exist yet" in await r.text()
    face = tmp_path / "face"
    face.mkdir()
    (face / "index.html").write_text("<p>face</p>")
    (face / "app.js").write_text("1")
    (tmp_path / "secret.txt").write_text("nope")
    assert await (await c.get("/")).text() == "<p>face</p>"
    assert (await c.get("/app.js")).status == 200
    assert (await c.get("/missing.js")).status == 404
    assert (await c.get("/../secret.txt")).status == 404
    assert (await c.get("/%2e%2e/secret.txt")).status == 404


async def test_ws_rejects_bad_token(make_client):
    c = await make_client()
    try:
        await c.ws_connect("/ws")
    except aiohttp.WSServerHandshakeError as exc:
        assert exc.status == 401
    else:
        raise AssertionError("handshake should fail")
