# Brief: LeRobot Phone Holder

Written 2026-12-13 from Ishaan's description. This is a starting plan, not a spec. Confirm the open
questions at the bottom with Ishaan before you build the parts they affect.

## The idea, in Ishaan's words (paraphrased)

The SO-101 arm gets a phone holder on its end. It turns the phone vertical or horizontal whenever he
needs it. It's smart: it can talk to him, and it shows a face on the phone. The holder has a MagSafe
charger, so the phone charges while it's mounted. The system controls the whole thing (arm and phone) and
holds a conversation.

## What is possible (and what to watch)

| Feature | How | Difficulty / risk |
|---|---|---|
| Portrait ↔ landscape | `wrist_roll` ±90° turns the phone. | Easy. The charger cable must not snag across the roll range. |
| MagSafe charging while held | Apple MagSafe charger (or a Qi2 puck) built into a 3D-printed mount on the wrist. Its magnets also hold the phone. | Medium. The puck needs its **own** USB-C PD supply (20 W, 9 V). Don't take it from the 5 V servo supply. |
| Face on the phone | A full-screen web app (Safari, added to the Home Screen) or a native SwiftUI app shows an animated face: eyes, blinks, moods, mouth moving with speech. | Easy as a web app. A native app gets more. |
| Talks to you | Phone mic → speech-to-text → Claude (the "brain", with tools) → text-to-speech → phone speaker. The face lip-syncs. | Medium. Latency is the main UX problem. Stream everything. |
| Controls itself | The brain gets tools: `set_orientation`, `look_at(yaw, pitch)`, `nod`, `shake_head`, `tilt_curious`, `sleep`, `wake`, `set_face(expression)`. | Medium. The motion library comes first (phase 2). |
| Looks at you / follows you | The phone's front camera (or the Mac camera) finds your face. `shoulder_pan` + `wrist_flex` keep the phone facing you. | Medium. The old project already did MediaPipe hand tracking, and face tracking works the same way. |
| Auto-rotate by context | Example: landscape when a video plays, or when you say "make it horizontal". | Easy once the tools exist. |
| Sleep / wake | Fold into the known sleep pose and show a sleeping face. A wake word, a tap or your presence wakes it. | Easy. The pose is in CLAUDE.md. |
| Battery / charging status on the face | A native iOS app can read the battery level. The Battery API doesn't exist in iOS Safari. | Needs native, so it's a later item. |

**Main physical risk: payload.** An iPhone (170–230 g), a MagSafe puck (~50 g) and the mount add up to
roughly 300 g at the end of the arm. STS3215s run at 5 V have less torque than at their rated 7.4 V.
Test this before you design around it: a dummy weight, poses held for minutes, servo load and temperature
watched. Keep the phone close to the wrist axis. If the arm struggles, keep the elbow tucked in poses
or move to a 7.4 V supply. A supply change is Ishaan's call: check which STS3215 variant he has.

## Suggested architecture

```
iPhone (on the arm)                     Mac (always on, next to the arm)
┌───────────────────────┐   WebSocket   ┌──────────────────────────────────┐
│ Face app (web/PWA)    │ ◄───────────► │ hub server (Python, asyncio)     │
│ - animated face       │   LAN / Wi-Fi │ - brain: Claude API + tool use   │
│ - mic capture → hub   │               │ - STT (whisper.cpp / API)        │
│ - plays TTS audio     │               │ - TTS                            │
│ - front cam frames /  │               │ - motion library → SO-101 driver │
│   face position (opt) │               │ - face tracker                   │
└───────────────────────┘               └──────────────┬───────────────────┘
                                                       │ USB serial
                                                SO-101 follower arm
```

- The **Mac is the brain and the motor driver**. It already talks to the arm over USB. The phone is the
  face, mic, speaker and (optionally) the camera.
- One Python hub process owns the serial port. The arm MCP server (`so101-follower` in `.mcp.json`) is for
  Claude Code to poke the arm during development. Don't run both at once: they would fight over the port.
- Brain model: use the `claude-api` skill before you write the API code. For conversation latency, start
  with a fast model (Haiku/Sonnet class). Stream the responses, and start TTS on the first sentence.
- The API key goes in a `.env` (gitignored), never in code.

## Build phases

0. **Project setup.** `git init`, `.gitignore` (`.env`, `.venv`, `__pycache__`). Decide whether to reuse
   the old `.venv` or make a new one with LeRobot installed from the old checkout (`pip install -e`).
1. **Mechanical mount.**
   - Measure the wrist / gripper end: is there a spare jaw to replace, and where are the screw holes?
   - Design the mount: the MagSafe puck sits flush, and the phone's centre of mass is as close to the wrist
     roll axis as possible. Route the cable along the arm with a service loop for ±100° roll.
   - The gripper motor becomes either unused (mount on the fixed jaw, gripper never commanded) or removed.
     Decide with Ishaan.
   - Payload test (see the risk above) before you mount the real phone.
   - Ishaan has 3D-printing projects in `~/Root` (e.g. `3D Printed Frames`). Ask what printer and CAD he
     uses (the `fusion-mcp` server may be configured).
2. **Motion library** (`motion.py`).
   - Named poses: `sleep`, `present_portrait`, `present_landscape`, `look_center`.
   - Smooth interpolated moves with speed caps. Reuse the old MCP server's move/stall logic.
   - Gestures: nod, shake, tilt, small "breathing" idle sway.
   - `look_at(yaw, pitch)` mapped to pan + wrist_flex (+ elbow if needed).
   - A `--dry-run` for everything. Record which sign of each joint is which direction.
3. **Face app.**
   - A static web page served by the hub, connected over WebSocket. Expressions: neutral, happy, thinking,
     listening, sleeping, surprised. Blinks, eye saccades, mouth driven by TTS amplitude.
   - It must work in both orientations: the hub tells it when the arm rotates.
   - Use the frontend design skills for the look.
4. **Voice + brain.**
   - Push-to-talk first (tap the face), then voice-activity detection, then maybe a wake word.
   - STT → Claude with motion and face tools → TTS streamed to the phone.
   - A personality / system prompt, written with Ishaan.
5. **Face tracking.** Phone front-cam or Mac cam → face position → `look_at`, smoothed, with a dead zone.
6. **Polish.** Idle behaviours, auto-sleep after inactivity, charging state, maybe a native iOS app
   (ARKit face tracking, battery, better audio) if the web app hits limits.

Good first session: phase 0 plus the questions below, then phase 2 with `--dry-run` (it needs no new
hardware). Do the phase 1 payload test as soon as Ishaan can hold up a weight.

## Open questions for Ishaan

1. Which iPhone model (weight, size, MagSafe)? Which MagSafe charger or puck does he have, or plan to buy?
2. Can the Mac stay on as the brain, or should it eventually run on something else (Raspberry Pi / Jetson)?
3. Mount design: replace the gripper jaw, or have the gripper clamp a holder? Which 3D printer and CAD?
4. Web face app or native iOS app from the start? (Recommendation: start with web.)
5. Voice: what kind of voice, name and personality? Wake word, or push-to-talk to start?
6. Which STS3215 variant (7.4 V or 12 V)? This matters if 5 V turns out too weak for the phone payload.
