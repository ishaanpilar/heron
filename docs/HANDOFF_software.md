# Handoff: electronics, firmware and software behaviour

Written 2026-12-13 for a new Claude Code session. Ishaan runs it; another session works on the mechanical head
in parallel (`cad/`, `stl/`, `docs/BUILD.md`). **Don't edit those files here.** If the software needs something
from the head (tilt limits, cable route, a mount for a board), write it down and Ishaan will pass it on.

Read first: [CLAUDE.md](../CLAUDE.md) (safety rules for the arm), [BRIEF.md](BRIEF.md), [PROTOCOL.md](PROTOCOL.md).

## What the project is

An SO-101 follower arm (6 × Feetech STS3215, 5 V 6 A supply, USB serial bus board) holds Ishaan's iPhone 18 Pro
(211 g) on a MagSafe charger. Motor 6 used to be the gripper; it now tilts the phone head and is called `tilt`.
The phone runs a face web app. A desk companion: it shows notifications, looks at him, nods, rotates
portrait ↔ landscape and folds away to sleep. Voice conversation comes later.

## The stack as built (all dry-run tested, never run on the real arm)

```
iPhone Safari: face/ (PWA)  ◄── wss://<mac>.local:8443/ws ──►  hub/ (Python, aiohttp)  ◄── POST /notify
                                                                │  in-process
                                                                ▼
                                                       motion/MotionController ──USB serial──► SO-101
```

| Part | What it is | Status |
|---|---|---|
| `motion/` | `config.py` (port, joints, speed/temp/load limits), `arm.py` (`SimArm` and `RealArm` on LeRobot `SOFollower`), `controller.py` (`MotionController`: queue thread, eased moves, stall detection, temp/load watchdog, fault latch), `poses.json` (sleep/home/orientation, with `verified` flags), `__main__.py` (CLI) | 10 tests pass. Default is dry run |
| `hub/` | `server.py` (HTTPS/WSS 8443, HTTP 8080 fallback, token auth), `state.py`, `behaviour.py` (notification → face + motion, idle sleep, fault handling), `notify.py` (CLI sender), `motion_stub.py`, `sources/` (Claude Code hook example, not installed) | 26 tests pass. End-to-end dry run worked |
| `face/` | Vanilla JS PWA: `face.js` (animated eyes/mouth), `cards.js` (notification cards), `layout.js` (CSS rotation, since iOS rotation lock is on), `socket.js` (reconnect), `wakelock.js`, `demo.js` | Run in a desktop browser only. Not yet run on the iPhone (needs the mkcert cert) |
| `scripts/` | `run_hub.sh`, `make_cert.sh` (mkcert, **not run yet**), `claude_hook_notify.sh` | |
| `vendor/` (gitignored) | `lerobot` (HEAD), `lerobot-known-good` (commit 81b8c5b, installed editable in `.venv` with `[feetech]`), `SO-ARM100` (URDF) | |

Python env: `.venv/` in this folder. Secrets: `.env` (gitignored, has `HUB_TOKEN`); template in `.env.example`.

## Controls (commands)

```
.venv/bin/python -m pytest motion hub                       # 36 tests
.venv/bin/python -m motion demo                              # dry run of every action
.venv/bin/python -m motion do <wake|sleep|home|nod|shake|...> # dry run, one action
.venv/bin/python -m motion --arm status                      # real arm: reads, no torque
.venv/bin/python -m motion --arm teach tilt_zero             # FIRST, unpowered: tilt zero + signs
.venv/bin/python -m motion --arm teach {home,sleep,portrait_roll}
.venv/bin/python -m motion.servo_eeprom [--arm] [--json]    # servo EEPROM/RAM safety report + PROPOSED limits; read-only, never writes
.venv/bin/python -m hub [--arm]                              # hub; --arm asks for a typed "yes"
.venv/bin/python -m hub.notify "title" "body" [--priority high]
```

HTTP: `POST /notify`, `/face`, `/motion` (header `X-Hub-Token`), `GET /health`. All in PROTOCOL.md.

## Hard rules (from CLAUDE.md, keep them)

- Ishaan supports the arm before every power-on and every release. Release = limp = it falls, with the phone.
- ≤ 20°/s while the phone is mounted. Stop and tell him on any stall. Every motion script has `--dry-run`.
- Motor 6 = `tilt` in degrees, clamped to `cad/tilt_limits.json` (currently −12..+32, capped at ±30 until a
  supervised sweep). Never send it gripper "open" values; never recalibrate with the phone on.
- Estimated tower-pose load 0.45–0.53 N·m, above the servo's rated ~0.33 N·m. The temp/load watchdog is mandatory.
- Only one process owns the serial port: the hub or the `so101-follower` MCP server (`.mcp.json`), never both.
- No leader arm. Don't suggest leader-based LeRobot commands.
- Don't edit `~/Root/Lerobot experiments/`. Copy from it.
- Don't install the Claude Code hook or run `mkcert -install` without asking him.

## What this session should work on

1. **Electronics.** Today it's the stock setup: Feetech/Waveshare USB bus board, 5 V 6 A supply, the Mac as
   the brain, and the charger on its own USB-C PD supply. Decide with Ishaan:
   - whether the Mac stays the brain or a small board (ESP32-S3 or a Pi) takes over;
   - power: a 7.4 V supply would give the STS3215s more torque margin, but check the motors' rated voltage first;
   - cable management to the head (the charger cable leaves at the back of the head, toward motor 6);
   - an e-stop or a torque-off button.
2. **Firmware / servo layer.** What runs on the servos themselves: EEPROM settings (max torque, protection
   current/temperature, angle limits written into motor 6 as a hardware backstop to the software clamp), and
   whether to keep LeRobot's `SOFollower` or talk to the bus directly (rustypot).
3. **Behaviour design.** How the companion should act: states (sleep / idle / attention / notification /
   talking), what triggers each, how motion and the face stay in sync, quiet hours, and which notification
   sources come first. That last one is still open: Calendar, Claude Code hook, iOS Shortcuts, Mac
   notifications.
4. **Open items carried over.**
   - Merge the two "Proposed" sections at the end of PROTOCOL.md (fault latch, stall → hold,
     `landscape_left` definition, remaining `ttl_s` on resync) into the main text, once Ishaan agrees.
   - First test on the real iPhone (needs `scripts/make_cert.sh`, with his OK for `mkcert -install`).
   - RESEARCH.md is partly out of date: it still describes the L-cradle and the no-gripper option.
   - Voice (phase 4): `speak` is reserved in the protocol.

## Before the real arm moves (from docs/BUILD.md, "First power-on")

Status → teach `tilt_zero` (unpowered) → teach home / portrait_roll / sleep → small moves at ≤ 20°/s →
landscape direction check → watch temperatures. Unverified poses are refused on the real arm by design.
