# LeRobot Phone Holder

A desk companion: Ishaan's SO-101 follower arm holds his iPhone on a MagSafe charger mount.
The phone shows an animated face, listens and talks, and the arm moves it: portrait / landscape,
look at Ishaan, nod, fold away to sleep. Full brief and build plan: [docs/BRIEF.md](docs/BRIEF.md).
Read it before starting work.

This is a personal hardware project. The work-project rules in the global CLAUDE.md do not apply here.

## Hardware facts (confirmed 2026-11-10 in the old project)

- One SO-101 **follower** arm, robot id `my_follower`, STS3215 servos, on a **5 V 6 A** supply.
  There is **no leader arm**: don't suggest leader-based LeRobot commands.
- Serial port: `/dev/cu.usbmodem5AE60805401` (may change if replugged; check `ls /dev/cu.usbmodem*`).
- Arm is clamped at a table edge. With shoulder_lift near 0 the upper arm is vertical; elbow_flex 0 ≈
  horizontal forearm (negative raises it); negative wrist_flex tips the gripper up.
- `shoulder_lift` rests ~8–9° **past** its calibrated max when unpowered. Lift it before power-on.
- Folded "sleep" pose (read unpowered): pan 6.3, shoulder_lift -89.1, elbow_flex 98.0, wrist_flex -86.4,
  wrist_roll -93.7, gripper 3.2. The fold is at NEGATIVE shoulder_lift and POSITIVE elbow.
  Moving shoulder_lift toward +100 goes the wrong way.
- The Mac camera (index 0) faces the user and cannot see the arm.

## Existing code to reuse (in `~/Root/Lerobot experiments/`, don't edit it in place)

- `.venv/` — Python env with LeRobot installed (source checkout in `lerobot/`). Run with
  `"/Users/ishaanpilar/Root/Lerobot experiments/.venv/bin/python"` until this project gets its own env.
- `follower_jog.py` — `PORT`, `ROBOT_ID`, `HARD_CAP`, `connect`, `command`, `read_present`,
  `joint_limits`, `out_of_range`. Keyboard jog, confirmed working.
- `follower_mcp.py` — MCP server (wired up in this folder's `.mcp.json` as `so101-follower`):
  get_arm_status, power_on, move_joints, look, release_arm. Smooth moves, stall detection, 45°/call cap.
- `follower_mouse.py` (has `RehearsalRobot` for `--dry-run`), `follower_hand.py` (MediaPipe hand
  tracking, model in `models/hand_landmarker.task`), `follower_multi.py`.

Copy what you need into this project rather than changing the old files.

## Safety rules for the arm

- Ask Ishaan to support the arm before power-on and before any release (release = limp, it falls).
  With a phone on it, a fall can smash the phone.
- Small moves first, slow speeds (≤ 20°/s) while the phone is mounted. Stop and tell him on any stall.
- Motor 6 (was `gripper`) now carries the MagSafe head (`stl/magsafe_head.stl` on its horn). New code calls it
  `tilt` (degrees) and clamps it to `cad/tilt_limits.json`. Never send it "open gripper" values; never command
  it through LeRobot/MCP gripper % by hand while the phone is on. Never recalibrate with the phone mounted.
- Mount decided 2026-12-13: all 6 motors kept, fixed-jaw finger cut off (`stl/wrist_roll_follower_nofinger.stl`),
  Ishaan's Ambrane collar (from `Ambrane+Magsafe+Mount+v2.3mf`) on the head, no phone ledge, PLA, Bambu P1S.
  Phone: iPhone 18 Pro, 211 g. Estimated tower-pose load 0.45-0.53 N.m (above the ~0.33 N.m rated estimate):
  the motion watchdog (temp/load) is mandatory, not optional.
- Watch servo temperature/current once the phone payload is on (shoulder_lift and elbow take the load).
- Every new motion script gets a `--dry-run` mode, like the old ones.
