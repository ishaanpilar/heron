# Protocol: hub ↔ face app ↔ motion

The contract between the three software parts. Change it here first, then in code.

```
iPhone Safari (face/)  ◄── wss://<mac>.local:8443/ws ──►  hub (hub/, Python asyncio, aiohttp)
                                                          │   POST https://<mac>.local:8443/notify
anything (Shortcuts, scripts, Claude Code hooks) ─────────┘
                                                          │ in-process calls
                                                          ▼
                                                 motion/ (MotionController) ──USB serial──► SO-101
```

- One hub process owns the serial port. While the hub runs the real arm, the `so101-follower` MCP server must not run.
- Everything is served over **HTTPS/WSS**. iOS Safari needs a secure page for the mic (later) and for Screen
  Wake Lock. The certificate comes from mkcert (`certs/`, gitignored). See `hub/README.md`.
- Port 8443. Bind to 0.0.0.0. Auth: every `/notify` call and the WS handshake carry the token from `.env`
  `HUB_TOKEN`, as header `X-Hub-Token` or query `?token=`.

## WebSocket `/ws` (JSON text frames, one object each, always with `"type"`)

### hub → face

| type | fields | meaning |
|---|---|---|
| `face` | `expression`: `neutral` \| `happy` \| `thinking` \| `listening` \| `sleeping` \| `surprised` \| `alert` \| `sad`; optional `look`: `{x, y}` in −1..1 (eye gaze; +x = right, +y = up) | set the expression and gaze. The face animates to it (blinks/saccades stay automatic) |
| `notify` | `id` (str), `source` (str, e.g. `calendar`), `title`, `body`, `priority`: `low` \| `normal` \| `high`, `ttl_s` (number, default 12), optional `icon` (emoji) | show a notification card over the face. The face reacts (`alert` for high). Cards stack, newest on top, max 3 visible |
| `dismiss` | `id` | remove a card |
| `orientation` | `value`: `portrait` \| `landscape_left` \| `landscape_right` | the arm has rotated the phone. iOS rotation lock is ON, so the app rotates its own layout by CSS |
| `state` | `sleeping` (bool), optional `text` (small status line) | coarse state, e.g. dim the screen when asleep |
| `speak` | `text`, optional `audio_url` | reserved for phase 4 (voice). The face just animates the mouth for ~len(text)/15 s |
| `pong` | `t` | reply to ping |

### face → hub

| type | fields | meaning |
|---|---|---|
| `hello` | `w`, `h` (CSS px), `ua` | sent on connect. The hub replies with the current `face` + `orientation` + active cards |
| `tap` | `x`, `y` (0..1 of screen), optional `card_id` | the user tapped. On a card it means dismiss; on the face it means "wake / attention" |
| `ping` | `t` | keepalive every 10 s. The face reconnects with backoff if no `pong` |

## HTTP

| method | path | body / reply |
|---|---|---|
| POST | `/notify` | `{source, title, body?, priority?="normal", ttl_s?=12, icon?, gesture?}` → `202 {"id": "..."}`. `gesture` overrides the default motion (`none` to keep the arm still) |
| POST | `/face` | `{expression, look?}` → 204 (debug / scripts) |
| POST | `/motion` | `{action, args?}` → 202. `action` is a MotionController method name from the list below (debug / scripts) |
| GET | `/health` | `{ok, clients, arm: {connected, dry_run, sleeping, temps?, loads?}}` |
| GET | `/` | the face app (static files from `face/`) |

## MotionController API (motion/, in-process, used by the hub)

Every call returns immediately. Moves queue up and run on the controller's own thread. A newer
**priority** move (`stop`, `sleep`) clears the queue. All methods are safe to call in dry-run.

| method | does |
|---|---|
| `wake()` | from the sleep fold, rise to `home` (the tower pose) |
| `sleep()` | return to `home`, then fold to the sleep pose; torque stays on |
| `home()` | the tower pose: upper arm + forearm vertical, phone faces the user |
| `set_orientation(value)` | `portrait` / `landscape_left` / `landscape_right` via wrist_roll |
| `look_at(yaw_deg, pitch_deg)` | yaw via shoulder_pan, pitch via tilt (motor 6) and then wrist_flex. Small, clamped |
| `nod(times=2)`, `shake(times=2)` | gestures; they return to the previous pose |
| `tilt_curious(side=1)` | a head-tilt via wrist_roll ±12°, held 1.5 s |
| `attention()` | the notification gesture: perk up (a small pitch up), a short tilt, settle |
| `idle(enabled)` | a slow breathing sway when nothing else is queued |
| `stop()` | clear the queue and hold the current position |
| `status()` | dict: `connected`, `dry_run`, `sleeping`, `pose`, `temps`, `loads`, `fault` |

The joints keep their LeRobot names, except that **motor 6 (`gripper`) is called `tilt` in all new code**.
It carries the MagSafe head now, so nothing may ever send it an "open gripper" command.

## Default behaviour (hub/behaviour.py)

- A notification arrives → if asleep, `wake()`. Show the card, set the face to `alert` (high) or `surprised`
  (normal), then `attention()`. When the card expires, the face goes back to `neutral`.
- The user taps the face → `happy` + `nod(1)`.
- No events for `IDLE_SLEEP_S` (default 600 s) → `sleep()` and a `sleeping` face.
- A motion fault (watchdog: temperature/load/stall) → face `sad`, a status line, and the arm goes to `sleep()`.

## Proposed: notes from the hub build (2026-12-13, not yet agreed)

The hub implements the contract above. These are the gaps it had to fill; the hub already behaves as
written here, so agree or change them, then fold them into the sections above.

1. **Token for the face app.** The page itself (`GET /`, static files) is served without a token. The phone
   opens `https://<mac>.local:8443/?token=<HUB_TOKEN>`; the app reads `token` from `location.search`
   (keep it in `localStorage` so the Home Screen app still has it) and connects to `/ws?token=...`.
2. **`/face` and `/motion` need the token too** (they move the arm). `/health` stays open.
3. **`/notify` `gesture`** is one of `attention` (default) \| `nod` \| `shake` \| `tilt_curious` \| `none`.
   `none` keeps the arm fully still, so it does not `wake()` a sleeping arm either.
4. **`/motion` `args`** is a list (positional) or an object (keyword args). `status` is not an action
   (use `/health`). `sleep` / `wake` / `home` / `set_orientation` also update hub state (face, `state`,
   `orientation`) so the face stays in step.
5. **Sync after `hello`** sends `face`, `orientation`, `state`, then one `notify` per active card, oldest
   first, with `ttl_s` = the time that card has left.
6. **Tap on the face while asleep** wakes first, then `happy` + `nod(1)`. `happy` returns to `neutral` after 3 s.
   Tap with `card_id` only dismisses (no nod). A dismissed or expired card puts the face back to `neutral`
   only when no other card is left.
7. **Start-up state** comes from `status()["sleeping"]` (the real arm starts folded → face `sleeping`).
8. **`/health`** adds `face`, `orientation`, `cards` and `arm.fault` (plus `arm.stub` with the stub).
9. **Motion events.** The hub polls `status()["fault"]` every `FAULT_POLL_S` (1 s) and reacts once per new
   fault value. `orientation` is broadcast when the move is *queued*, not when it finishes. Suggest
   MotionController gains an optional `on_event(callback)` (`move_done`, `fault`, `fault_cleared`) so the
   hub can stop polling and send `orientation` when the roll is done.
10. **Fault → `sleep()`.** Folding after a *stall* means moving a joint that just stalled. The hub follows
    motion/controller.py: a fault whose text contains `stall` → `stop()` (hold); any other fault →
    `sleep()`. Either way the face goes `sad` with a status line, and the hub makes no automatic move
    (wake, attention, nod, idle sleep) until `status()["fault"]` clears. Cards still show. Explicit
    `/motion` calls are not blocked (MotionController itself refuses all but sleep while faulted).

## Proposed: clarifications from the face app (2026-12-13, not yet agreed)

The face app (face/) already does what is described below. The hub should match it, or this section
should be changed. Details are in face/README.md.

1. **`landscape_left` / `landscape_right`, physically.** `landscape_left` means the phone is turned 90°
   counter-clockwise as the user sees it facing the screen: its top edge (Dynamic Island) points to the
   user's left. The face then rotates its content by CSS `rotate(90deg)`. `landscape_right` is the
   mirror case: clockwise, top edge to the right, `rotate(-90deg)`. motion/ must map these to the
   matching `wrist_roll` signs.
2. **`tap` coordinates** are 0..1 in the upright content frame, as the user sees it (x left→right,
   y top→bottom). Unlike `look`, y points down. They are not raw physical-screen coordinates, so they
   mean the same thing in every orientation.
3. **Hello reply.** The face accepts the reply as separate `face`, `orientation` and `notify` (and
   optionally `state`) messages. It also accepts one bundled
   `{type:"sync", face, orientation, state, cards:[…]}`.
   - Cards the face has but the hub does not re-send within 3 s of connecting are dropped.
   - When the hub re-sends a card, `ttl_s` should be the time that card has **left**, not its original
     ttl.
4. **A `notify` with an id that already exists** updates that card in place, moves it to the top and
   restarts its ttl. It never makes a duplicate.
5. **Expression ownership.** The face does not change its expression on `notify` by itself. It only
   glances at the card and perks up. The hub sends the `face` message (alert/surprised), as in
   "Default behaviour".
6. **More than 3 cards.** A 4th card hides the oldest without dismissing it. The hidden card's ttl keeps
   running, and it shows again if a newer card leaves first. The hub never has to dismiss a card just
   to make room.
7. **Keepalive.** With no `pong` or any other frame for 25 s, the face reconnects. Backoff is 1, 2, 4,
   8, then 10 s, with jitter.
8. **Static serving.** The hub should serve `face/` with `Cache-Control: no-cache`, because iOS Home
   Screen apps cache hard. `.js` must be served as `text/javascript`, because the app uses ES modules.

## Proposed: voice (phase 4, 2026-12-13, not yet agreed)

Ishaan decided on 2026-12-13 that **all audio runs on the Mac**. The Mac's mic listens and its speakers talk.
The phone only shows the face, so this needs no HTTPS and no iOS audio permission. The hub runs it in-process
(`hub/voice/`, started with `python -m hub --voice`).

```
Mac mic → VAD (webrtcvad) → utterance ─┬─ idle: local whisper.cpp → wake word ("<name>")? ──┐
                                       └─ listening: ─────────────────────────────────────┴→ OpenAI STT (gpt-transcribe)
   → Claude (streaming, tools: face / gesture / orientation / look / sleep / show_card)
   → sentences → OpenAI TTS (pcm 24 kHz) → Mac speakers   (mic ignored while speaking: half-duplex)
                                         └→ mouth levels → face
```

1. **States.** `idle` (waiting for the wake word) → `listening` → `thinking` → `speaking` → `listening`
   again for `FOLLOW_UP_S` (default 8 s, no wake word needed) → `idle`. The face shows `listening` and
   `thinking`. While `speaking` the face keeps whatever expression the brain chose.
2. **Wake.** The wake word is the bot's name (`BOT_NAME` in `.env`). "Juno, turn sideways" runs at once.
   "Juno" on its own opens the listening window.
3. **Tap on the face** (no `card_id`) wakes the arm if needed and opens the listening window, instead of
   `happy` + `nod(1)`, when voice is on. A tap while speaking stops the speech. Without `--voice` a tap does
   what "Default behaviour" says.
4. **New hub → face message `mouth {level}`** (0..1, about 25 per second while audio plays). The face drives
   the mouth from it and closes the mouth on its own if no `mouth` arrives for 0.2 s. `speak {text}` stays
   for scripted lines without audio.
5. **New HTTP `POST /chat`** `{text}` → 202 (token required). It runs the text as if spoken: brain, then
   voice. It is for testing and iOS Shortcuts.
6. **Brain tools never get raw joints.** They call `Behaviour`, so the fault latch applies (no motion while
   a fault is latched; the tool result says so). Face and orientation stay in step.
7. **Quiet hours** (`QUIET_HOURS=23:00-08:00` in `.env`): notifications show their card but don't wake or
   move the arm. Voice still answers if spoken to.
