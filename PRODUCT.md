# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

Plain HTML/CSS/JS ES modules, no build step, served by the Python hub (aiohttp), the same as `face/`.
The control panel opens from a double-clickable macOS launcher that starts the hub and opens the panel in its
own window. Confirmed by Ishaan 2026-12-13.

## Users

One user: Ishaan, the builder and owner, at his own desk on his Mac. He is technical (built the arm, the CAD
and the hub) but wants to stop running commands in a terminal. He uses two surfaces:
- **Control panel** (this Mac only): set up, calibrate, start/stop, watch and drive the bot.
- **Face** (`face/`, on the iPhone on the arm): the bot's face. It's not a control surface.

## Product Purpose

A desk companion. An SO-101 robot arm holds his iPhone (on a MagSafe charger mount); the phone shows an
animated face. The bot talks with him (wake word, Claude brain, OpenAI voice), shows notifications, looks
at him, nods, turns portrait/landscape and folds away to sleep.

The control panel replaces every terminal step with a UI:
- API keys and settings (`.env`)
- arm connection and power-on
- teaching poses and calibrating tilt
- status, temperatures and loads
- manual moves and gestures
- voice, tracking and quiet hours
- logs
- the servo settings report

Success: Ishaan never needs the terminal to set up or run the bot, and he can't hurt the arm or drop the
phone through the panel.

## Positioning

A physical robot that holds a real, expensive phone at the end of a hobby arm running above its rated
torque. The panel is a safety-critical operator console first and a remote control second.

## Operating Context

- The Mac is the brain and the motor driver, with the arm on USB serial.
- The arm only moves after Ishaan physically supports it and confirms. Releasing torque makes it fall.
- Poses are taught by hand with torque off. Unverified poses are refused on the real arm.
- Dry-run (simulated arm) is the default. The real arm is an explicit, confirmed switch.
- Watchdog faults (temperature, load, stall) latch until cleared.
- Only one process may own the serial port: the hub or the `so101-follower` MCP server.

## Capabilities and Constraints

- The panel answers only on this Mac (localhost). The phone gets the face page only.
- API keys are written to `.env`, never shown back in full, and never leave the Mac.
- Arm safety rules (CLAUDE.md) are product rules:
  - support the arm before power-on and before release;
  - ≤ 20°/s with the phone mounted;
  - motor 6 is `tilt`, in degrees and clamped: never gripper values;
  - stop on stall;
  - never recalibrate with the phone on.
- Terms: shoulder_pan, shoulder_lift, elbow_flex, wrist_flex, wrist_roll, tilt; poses home / sleep /
  portrait_roll / tilt_zero; dry-run vs real arm; fault latch.
- Undecided: electronics (Mac vs board, 7.4 V supply, e-stop), notification sources, the bot's final name
  (placeholder "Juno").

## Brand Commitments

- The bot's personality is playful and expressive, and its face (`face/`) is a warm, ivory, capsule-eyed
  face on black.
- The control panel is Ishaan's own tool, not the bot's face.

## Evidence on Hand

- Real hardware facts and poses: CLAUDE.md, motion/poses.json.
- Protocol: docs/PROTOCOL.md.
- No users other than Ishaan. No marketing claims.

## Product Principles

1. Safety is visible: the arm's real state (dry-run or real, powered, faulted, verified poses) is never
   ambiguous.
2. Every risky act has a physical confirmation step that names what to do with your hands.
3. No terminal needed: anything the CLI does, the panel does.
4. Calm by default and loud only for faults.
