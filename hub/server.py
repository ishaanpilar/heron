"""aiohttp app: static face app, WS /ws, POST /notify /face /motion, GET /health."""

from __future__ import annotations

import hmac
import json
import logging
import ssl
from pathlib import Path
from typing import Any

from aiohttp import WSMsgType, web

from .behaviour import GESTURES, Behaviour
from .config import HubConfig
from .state import DEFAULT_TTL_S, EXPRESSIONS, MAX_TTL_S, PRIORITIES, HubState

log = logging.getLogger("hub.server")

CFG = web.AppKey("cfg", HubConfig)
STATE = web.AppKey("state", HubState)
BEHAVIOUR = web.AppKey("behaviour", Behaviour)
MOTION = web.AppKey("motion", object)
VOICE = web.AppKey("voice", object)

PLACEHOLDER_HTML = """<!doctype html><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>hub</title><body style="background:#000;color:#ccc;font:16px -apple-system,sans-serif;padding:2em">
<p>The hub is running, but <code>face/index.html</code> does not exist yet.</p></body>"""


# -- helpers ------------------------------------------------------------------------
def _token_ok(request: web.Request) -> bool:
    expected = request.app[CFG].token
    given = request.headers.get("X-Hub-Token") or request.query.get("token") or ""
    return hmac.compare_digest(given.encode(), expected.encode())


def _require_token(request: web.Request) -> None:
    if not _token_ok(request):
        raise web.HTTPUnauthorized(
            text=json.dumps({"error": "bad or missing token"}), content_type="application/json"
        )


def _bad(msg: str) -> web.HTTPBadRequest:
    return web.HTTPBadRequest(text=json.dumps({"error": msg}), content_type="application/json")


async def _json_body(request: web.Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise _bad(f"body is not JSON: {exc}") from exc
    if not isinstance(body, dict):
        raise _bad("body must be a JSON object")
    return body


def _opt_str(body: dict, key: str, default: str | None = None, max_len: int = 500) -> str | None:
    val = body.get(key, default)
    if val is None:
        return None
    if not isinstance(val, str):
        raise _bad(f"{key} must be a string")
    return val[:max_len]


def _parse_look(raw: Any) -> dict[str, float] | None:
    if raw is None:
        return None
    try:
        x, y = float(raw["x"]), float(raw["y"])
    except (TypeError, KeyError, ValueError) as exc:
        raise _bad("look must be {x, y} numbers in -1..1") from exc
    return {"x": max(-1.0, min(1.0, x)), "y": max(-1.0, min(1.0, y))}


# -- handlers -----------------------------------------------------------------------
async def notify(request: web.Request) -> web.Response:
    _require_token(request)
    body = await _json_body(request)
    source = _opt_str(body, "source", max_len=64)
    title = _opt_str(body, "title", max_len=200)
    if not source or not title:
        raise _bad("source and title are required strings")
    text = _opt_str(body, "body", "", max_len=1000) or ""
    priority = body.get("priority", "normal")
    if priority not in PRIORITIES:
        raise _bad(f"priority must be one of {PRIORITIES}")
    ttl = body.get("ttl_s", DEFAULT_TTL_S)
    if isinstance(ttl, bool) or not isinstance(ttl, (int, float)) or not 0 < ttl <= MAX_TTL_S:
        raise _bad(f"ttl_s must be a number in (0, {MAX_TTL_S:.0f}]")
    icon = _opt_str(body, "icon", max_len=16)
    gesture = body.get("gesture")
    if gesture is not None and gesture not in GESTURES:
        raise _bad(f"gesture must be one of {GESTURES}")
    card = await request.app[BEHAVIOUR].on_notification(
        source=source, title=title, body=text, priority=priority,
        ttl_s=float(ttl), icon=icon, gesture=gesture,
    )
    log.info("notify %s [%s/%s] %s", card.id, source, priority, title)
    return web.json_response({"id": card.id}, status=202)


async def face(request: web.Request) -> web.Response:
    _require_token(request)
    body = await _json_body(request)
    expression = body.get("expression")
    if expression not in EXPRESSIONS:
        raise _bad(f"expression must be one of {EXPRESSIONS}")
    await request.app[BEHAVIOUR].set_face(expression, _parse_look(body.get("look")))
    return web.Response(status=204)


async def motion(request: web.Request) -> web.Response:
    _require_token(request)
    body = await _json_body(request)
    action = body.get("action")
    if not isinstance(action, str):
        raise _bad("action is required")
    try:
        await request.app[BEHAVIOUR].motion_action(action, body.get("args"))
    except (ValueError, TypeError) as exc:
        raise _bad(str(exc)) from exc
    return web.json_response({"ok": True, "action": action}, status=202)


async def chat(request: web.Request) -> web.Response:
    """POST /chat {text}: run text as if Ishaan had said it (testing, iOS Shortcuts)."""
    _require_token(request)
    voice = request.app.get(VOICE)
    if voice is None:
        raise web.HTTPServiceUnavailable(text=json.dumps({"error": "voice is off (start with --voice)"}),
                                         content_type="application/json")
    body = await _json_body(request)
    text = _opt_str(body, "text", max_len=2000)
    if not text or not text.strip():
        raise _bad("text is required")
    await voice.on_text(text)
    return web.json_response({"ok": True}, status=202)


async def health(request: web.Request) -> web.Response:
    st: dict[str, Any] = {}
    try:
        st = dict(request.app[MOTION].status() or {})
    except Exception as exc:  # noqa: BLE001
        st = {"fault": f"status() failed: {exc!r}"}
    arm = {k: st.get(k) for k in ("connected", "dry_run", "sleeping", "temps", "loads", "fault")}
    if st.get("stub"):
        arm["stub"] = True
    state = request.app[STATE]
    return web.json_response({
        "ok": True,
        "clients": len(state.clients),
        "arm": arm,
        "face": state.expression,
        "orientation": state.orientation,
        "cards": len(state.cards),
        "voice": request.app[BEHAVIOUR].voice_mode if request.app.get(VOICE) is not None else None,
    })


async def ws_handler(request: web.Request) -> web.StreamResponse:
    if not _token_ok(request):
        # Reject the handshake itself, before upgrading.
        raise web.HTTPUnauthorized(text="bad or missing token")
    state, behaviour = request.app[STATE], request.app[BEHAVIOUR]
    ws = web.WebSocketResponse(heartbeat=30.0, max_msg_size=64 * 1024)
    await ws.prepare(request)
    state.clients.add(ws)
    peer = request.remote
    log.info("ws connect %s (%d clients)", peer, len(state.clients))
    try:
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                if msg.type == WSMsgType.ERROR:
                    log.info("ws error %s: %r", peer, ws.exception())
                continue
            try:
                data = json.loads(msg.data)
                mtype = data.get("type") if isinstance(data, dict) else None
            except json.JSONDecodeError:
                log.info("ws %s: non-JSON frame ignored", peer)
                continue
            if mtype == "hello":
                log.info("ws hello %s w=%s h=%s ua=%.60s", peer, data.get("w"), data.get("h"),
                         data.get("ua"))
                await state.sync(ws)
            elif mtype == "ping":
                await state.send(ws, {"type": "pong", "t": data.get("t")})
            elif mtype == "tap":
                card_id = data.get("card_id")
                await behaviour.on_tap(data.get("x"), data.get("y"),
                                       card_id if isinstance(card_id, str) else None)
            else:
                log.info("ws %s: unknown message type %r ignored", peer, mtype)
    finally:
        state.clients.discard(ws)
        log.info("ws disconnect %s (%d clients)", peer, len(state.clients))
    return ws


async def static_handler(request: web.Request) -> web.StreamResponse:
    face_dir: Path = request.app[CFG].face_dir.resolve()
    rel = request.match_info.get("path", "") or "index.html"
    if rel.endswith("/"):
        rel += "index.html"
    target = (face_dir / rel).resolve()
    if not target.is_relative_to(face_dir):
        raise web.HTTPNotFound()
    if target.is_dir():
        target = target / "index.html"
    if not target.is_file():
        if rel == "index.html":
            return web.Response(text=PLACEHOLDER_HTML, content_type="text/html")
        raise web.HTTPNotFound()
    resp = web.FileResponse(target)
    resp.headers["Cache-Control"] = "no-cache"  # the face app changes often in development
    return resp


# -- app ------------------------------------------------------------------------------
def create_app(cfg: HubConfig, motion_controller: Any, voice_factory: Any = None) -> web.Application:
    """voice_factory(behaviour) -> VoiceSession, or None for no voice."""
    app = web.Application()
    state = HubState()
    app[CFG] = cfg
    app[STATE] = state
    app[MOTION] = motion_controller
    app[BEHAVIOUR] = Behaviour(
        state, motion_controller,
        idle_sleep_s=cfg.idle_sleep_s, fault_poll_s=cfg.fault_poll_s, happy_hold_s=cfg.happy_hold_s,
        quiet_hours=cfg.quiet_hours,
    )

    async def on_startup(app: web.Application) -> None:
        await app[BEHAVIOUR].start()
        if voice_factory is not None:
            voice = voice_factory(app[BEHAVIOUR])
            app[VOICE] = voice
            app[BEHAVIOUR].voice = voice
            await voice.start()

    async def on_shutdown(app: web.Application) -> None:
        for ws in list(app[STATE].clients):
            await ws.close(code=1001, message=b"hub shutting down")

    async def on_cleanup(app: web.Application) -> None:
        if app.get(VOICE) is not None:
            await app[VOICE].stop()
        await app[BEHAVIOUR].stop()
        await app[STATE].close()

    app.on_startup.append(on_startup)
    app.on_shutdown.append(on_shutdown)
    app.on_cleanup.append(on_cleanup)

    app.router.add_get("/ws", ws_handler)
    app.router.add_get("/health", health)
    app.router.add_post("/notify", notify)
    app.router.add_post("/face", face)
    app.router.add_post("/motion", motion)
    app.router.add_post("/chat", chat)
    app.router.add_get("/", static_handler)
    app.router.add_get("/{path:.+}", static_handler)  # last: catch-all for face/ files
    return app


def ssl_context(certs_dir: Path) -> ssl.SSLContext | None:
    cert, key = certs_dir / "cert.pem", certs_dir / "key.pem"
    if not (cert.is_file() and key.is_file()):
        return None
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.load_cert_chain(cert, key)
    return ctx
