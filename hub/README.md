# hub

The Mac-side server. It serves the face app (`face/`) to the iPhone, pushes `face` / `notify` /
`orientation` / `state` messages over WebSocket, takes notifications over HTTP, and drives the arm
through `motion.controller.MotionController`. The contract is [docs/PROTOCOL.md](../docs/PROTOCOL.md).

**Dry-run is the default.** The arm only moves with `--arm`. Without `motion/controller.py` (or if it
fails to build in dry-run) the hub uses `hub/motion_stub.py`, which only logs the calls.

| file | what |
|---|---|
| `server.py` | aiohttp routes: `/`, static `face/`, `/ws`, `/notify`, `/face`, `/motion`, `/health` |
| `state.py` | face, orientation, sleeping, cards (TTL expiry), clients, broadcast, sync after `hello` |
| `behaviour.py` | the "Default behaviour" rules: notification → wake + card + face + `attention()`; tap → happy + `nod(1)`; idle → sleep; fault → sad + sleep |
| `motion_stub.py` | dry-run MotionController stand-in + `load_motion_controller()` |
| `voice/` | talking (`--voice`): Mac mic → VAD → wake word (local whisper.cpp) → OpenAI STT → Claude with body tools → OpenAI TTS → Mac speakers; `mouth` levels to the face |
| `notify.py` | `python -m hub.notify` CLI (stdlib only) |
| `sources/` | notification sources (Claude Code hook, iOS Shortcuts, ideas): see `sources/README.md` |
| `tests/` | pytest suite (stub motion only, never the real arm) |

## Setup

```bash
cd "~/Root/LeRobot Phone Holder"
uv pip install --python .venv/bin/python -r hub/requirements.txt
cp .env.example .env
.venv/bin/python -c "import secrets; print(secrets.token_urlsafe(24))"   # paste as HUB_TOKEN in .env
```

`.env` keys: `HUB_TOKEN` (required in practice; without it the hub makes a one-off token and prints it),
`IDLE_SLEEP_S` (default 600), `FAULT_POLL_S` (default 1), `HUB_URL` (for `hub.notify` and the hooks).

## Voice (`--voice`)

Decided 2026-12-13: **all audio is on the Mac**. Its mic listens and its speakers talk; the phone only shows the face.

```bash
# .env: ANTHROPIC_API_KEY (or run `ant auth login` once) and OPENAI_API_KEY. See .env.example for the rest.
.venv/bin/python -m hub --voice            # dry-run arm, listening on the Mac mic
.venv/bin/python -m hub --voice --no-mic   # no mic: talk with POST /chat {text} and taps
```

- Say **"Juno, …"** (`BOT_NAME`), or say "Juno" and wait for "Yes?", or tap the face. After each reply it keeps
  listening for 8 s without the name.
- A tap while it's talking stops it. While it talks the mic is ignored (the Mac would hear itself).
- The wake word is checked **locally** (whisper.cpp, `~/.cache/whisper-cpp/ggml-base.bin`). Audio only goes to
  OpenAI after the name is heard, or in the listening window.
- The brain is `claude-opus-5-5` at low effort, with server-side refusal fallbacks on. Its tools are
  set_face, gesture, set_orientation, look, go_to_sleep and show_card, all through `behaviour.py`. So the
  fault latch applies, and it can never send raw joints or tilt values. Personality: `voice/persona.md`.
- **OpenAI's `gpt-4o-mini-tts` is announced to shut down 2027-01-06.** The named replacement is a realtime
  model, which needs a different client (not built yet). `TTS_BACKEND=say` keeps it talking with the Mac's own voice.

## Certificates (optional now)

With the mic on the Mac, plain HTTP is enough: set the iPhone's Auto-Lock to Never so the face stays on.
HTTPS only adds Safari's Wake Lock. To use it anyway:

the hub serves HTTPS/WSS on 8443 with a certificate from [mkcert](https://github.com/FiloSottile/mkcert).

1. `brew install mkcert` (you do this; the scripts never install anything).
2. `scripts/make_cert.sh` → writes `certs/cert.pem` + `certs/key.pem` (gitignored) for
   `<LocalHostName>.local`, `localhost`, `127.0.0.1`, `::1` and the current LAN IP.
   It does **not** run `mkcert -install`. Run that yourself only if Mac browsers should trust the cert too.
3. Trust the mkcert root CA on the iPhone (once):
   1. AirDrop `$(mkcert -CAROOT)/rootCA.pem` to the iPhone. Never share `rootCA-key.pem`.
   2. Settings → *Profile Downloaded* → Install.
   3. Settings → General → About → Certificate Trust Settings → turn on full trust for the mkcert CA.

Without `certs/` the hub falls back to plain HTTP on **8080** with a loud warning. That is for local
testing only: no `wss://`, no Wake Lock on the phone.

## Run

```bash
scripts/run_hub.sh                 # dry-run; HTTPS :8443 if certs/ exists, else HTTP :8080
scripts/run_hub.sh --port 9443     # other port
scripts/run_hub.sh --http          # force plain HTTP
scripts/run_hub.sh --idle-sleep 30 # quick idle test
scripts/run_hub.sh --arm           # REAL arm (see below)
.venv/bin/python -m hub --help
```

`--arm` passes `dry_run=False` to `MotionController`. Before you use it: stop the `so101-follower` MCP
server (one owner of the serial port), support the arm before power-on, and follow the arm safety rules in
`CLAUDE.md`. With `--arm` there is no fallback to the stub: if the controller can't start, the hub exits.

## Phone

1. Mac and iPhone on the same Wi-Fi. Certs made and trusted (above).
2. Safari: `https://<LocalHostName>.local:8443/?token=<HUB_TOKEN>` (the hub logs the exact URLs at start).
3. Share → Add to Home Screen, open it from there (full screen).
4. Turn iOS rotation lock ON: the arm rotates the phone and the hub tells the app (`orientation`).
5. Settings → Display & Brightness → Auto-Lock: the app asks for Wake Lock, but Never is the safe setting
   while it's on the charger mount.

## curl examples

```bash
T=$(grep ^HUB_TOKEN .env | cut -d= -f2)
H=https://localhost:8443      # or http://localhost:8080 without certs; -k accepts the local cert

curl -k $H/health
curl -k -X POST $H/notify -H "X-Hub-Token: $T" -H 'Content-Type: application/json' \
  -d '{"source":"test","title":"Standup in 5","body":"Room 2","priority":"high","icon":"📅"}'
curl -k -X POST "$H/notify?token=$T" -d '{"source":"test","title":"Quiet one","gesture":"none"}'
curl -k -X POST $H/face   -H "X-Hub-Token: $T" -d '{"expression":"thinking","look":{"x":0.3,"y":0.1}}'
curl -k -X POST $H/motion -H "X-Hub-Token: $T" -d '{"action":"set_orientation","args":["landscape_left"]}'
curl -k -X POST $H/motion -H "X-Hub-Token: $T" -d '{"action":"nod","args":{"times":1}}'
curl -k -X POST $H/motion -H "X-Hub-Token: $T" -d '{"action":"sleep"}'

.venv/bin/python -m hub.notify "title" "body" --source test --priority high
```

Notes on the HTTP API (details beyond PROTOCOL.md):

- `/notify`, `/face`, `/motion` and the `/ws` handshake need the token. `/health` and the static files don't.
- `/notify` `gesture`: `attention` (default), `nod`, `shake`, `tilt_curious`, or `none`. `none` keeps the
  arm completely still, so it does **not** wake a sleeping arm either; the card and face still show.
- `/motion` `args`: a list (positional) or an object (keyword args). `status` is not an action: use `/health`.
  `sleep`, `wake`, `home` and `set_orientation` also update the hub state the face sees.
- Errors are `400 {"error": ...}` / `401 {"error": ...}`.

## Tests

```bash
.venv/bin/python -m pytest hub/tests -v
```

They use the stub controller only, and fake clients or aiohttp's test server on a random local port.
