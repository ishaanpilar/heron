# Research: LeRobot Phone Holder (2026-12-13)

Sources are cited inline. Estimates are marked as estimates.

## 1. What's downloaded (`vendor/`, gitignored)

| Repo | Commit | What we use |
|---|---|---|
| `vendor/lerobot` (huggingface/lerobot) | `09227cf4e`, 2026-12-10 | The `robots/so_follower` driver, the Feetech motor bus, `robot_kinematic_processor.py` (IK for `look_at`), and `teleoperators/phone` (reference only, see below) |
| `vendor/SO-ARM100` (TheRobotStudio, Apache-2.0) | `141aea7`, 2026-11-20 | The SO-101 URDF (`Simulation/SO101/so101_new_calib.urdf`), the STEP/STL of the wrist and gripper parts we design against |

LeRobot's `teleoperators/phone` + `examples/phone_to_so100` uses the phone as a **hand-held controller**
(ARKit pose → IK → arm). It is the opposite of this project. Its URDF/IK pipeline is still useful for `look_at`.

## 2. The joints (SO-101 follower, all Feetech STS3215, IDs on one serial bus)

| ID | Joint | URDF range | Role in the phone holder |
|---|---|---|---|
| 1 | `shoulder_pan` | ±110° | turn to look left/right (yaw) |
| 2 | `shoulder_lift` | ±100° | raise/lower the whole arm. **Heaviest load** |
| 3 | `elbow_flex` | ±97° | reach / tuck. **Second heaviest** |
| 4 | `wrist_flex` | ±95° | nod, tilt the screen up/down (pitch) |
| 5 | `wrist_roll` | −157°…+163° | **portrait ↔ landscape**, head tilt |
| 6 | `gripper` | −10°…+100° | unused. Kept inert, or removed (see §5) |

Link lengths (URDF): shoulder_lift→elbow 116 mm, elbow→wrist_flex 135 mm, wrist_flex→roll horn 61 mm,
roll horn→jaw tip 98 mm. Link masses including servos: upper arm 103 g, forearm 104 g, wrist 79 g,
gripper 87 g. A single STS3215 weighs 55 g.

LeRobot driver notes (`so_follower.py`):
- `configure()` torque-limits only the gripper.
- The default `position_p_coefficient=16` is soft, so expect visible sag under a phone.

## 3. Payload

| Item | Mass |
|---|---|
| iPhone (13 → 17 Pro Max) | 165–240 g. Example: 16 Pro 199 g, 16 Pro Max 227 g, 17 Pro Max 233 g ([TechCrunch](https://techcrunch.com/2025/09/10/all-of-the-iphone-17-models-compared/), [MacRumors](https://www.macrumors.com/2023/09/09/iphone-15-weights-and-dimensions)) |
| Apple MagSafe puck, 25 W (A2580 / A3502) | 46 g, Ø55.4 × 4.5 mm, cable Ø2.35 mm ([ChargerLab](https://chargerlab.com/review-of-apple-25w-magsafe-charger)) |
| Printed mount | ~30–45 g |
| **Total** | **~280–320 g** at the end of the arm |

The puck needs a **30 W USB-C PD adapter** for 25 W, on its own supply. Never power it from the 5 V servo supply.

MagSafe holds about 8–11 N in straight pull-off ([Apple guideline via MacRumors](https://www.macrumors.com/2020/11/02/apple-magsafe-design-guidelines-accessory-makers/)).
That is only ~4× the phone's weight, and shear (sliding) is weaker. **The mount needs a mechanical ledge/lip
under the phone**, especially in landscape and during fast moves. Magnets alone are not enough. The puck also
doesn't stop the phone spinning on it.

## 4. Torque budget (`tools/payload_budget.py`)

Servo: STS3215 C001 (7.4 V, 1/345). Spec: 16.5 kg·cm stall / 4 kg·cm rated at 6 V
([datasheet](https://core-electronics.com.au/attachments/uploads/sts3215-smart-servo-datasheet-translated.pdf)).
**At 5 V (estimates, linear in V): ~1.35 N·m stall and ~0.33 N·m rated (continuous).** Anything held for minutes
must stay under the rated figure. Stall is only for brief moves.

Gravity torque, N·m (shoulder / elbow / wrist), payload = phone 199–233 g + puck 46 g + mount 40 g:

| Pose | A: plate beyond jaw tips | B: cup on roll horn, no gripper |
|---|---|---|
| **Tower**: upper arm + forearm vertical, wrist level, screen faces user | 0.58–0.63 (~2× rated) | **0.25–0.28 (under rated)** |
| Tower lean (upper 80°, forearm 75°) | 0.88–0.96 | 0.51–0.56 (over rated: brief only) |
| Forearm level (reaching forward) | 1.27–1.37 (~95 % stall) | 0.83–0.91 |

Conclusions:
1. **Option B in the tower pose is the only sustainable holding configuration at 5 V.** Option A is ruled out for
   holding poses.
2. **Home pose = "tower"**, like a head on a neck. Pan, wrist_flex and wrist_roll do the expressing. Any lean or
   reach is a brief gesture before returning to tower.
3. Caveats: 5 V torque is extrapolated, URDF masses are assumed, and P=16 droop is not modelled.
   **The dummy-weight test (≈300 g, tower pose, several minutes, watch load and temperature) decides it.**
   Fallback: 12 V C047 servos (30 kg·cm stall / 10 kg·cm rated) on shoulder_lift and elbow, with a 12 V supply.
4. Check in phase 2: tower needs wrist_flex near +90° against a ±95° limit, which leaves little headroom for a
   nod in one direction. A slight backward forearm lean may be needed.

## 5. The mount: the governing requirement

The puck face must be **perpendicular to the wrist_roll axis and centred on it**. Then wrist_roll turns the
phone in its own plane (portrait ↔ landscape) and the roll torque stays ~0. A phone on the *side* of the jaw
would swing like a flag.

- **Option A: keep the gripper.** A plate bolts/clamps to the fixed jaw, and the gripper servo stays inert.
  Reversible, and no software change. But the phone sits ~170 mm past wrist_flex, which is heavy (see §4).
- **Option B: remove the gripper (recommended).** A new part replaces `Wrist_Roll_Follower_SO101`:
  - Keep its roll-horn interface by boolean-cutting the vendor STEP.
  - Delete the gripper servo pocket and jaw, and add the puck cup + ledge.
  - The phone sits ~80 mm past wrist_flex, and it's 55 g + jaw lighter.
  - **Software cost:** motor ID 6 disappears from the bus. LeRobot's `SOFollower` and the old scripts expect
    6 motors, so we need a 5-motor bus config.
- Cable: route the puck cable along the forearm, with a service loop for ±100° roll.

**L-cradle, not a single ledge.** In the tower pose the puck face is vertical, so the phone hangs in shear,
MagSafe's weakest direction. A ledge carries the load. A single ledge under the short edge rotates with the cup,
though, so after a 90° roll it sits on the phone's side and landscape is unsupported. The cradle therefore
needs a short-edge ledge and one long-edge ledge (an L).
- This fixes the roll direction: portrait → landscape must always roll so the long-edge ledge ends up
  underneath. `set_orientation` in phase 2 must respect it.
- The ledge positions depend on the exact phone outline and the MagSafe ring-centre offset. Take both from
  Apple's [Accessory Design Guidelines](https://developer.apple.com/accessories/Accessory-Design-Guidelines.pdf)
  for the exact model; don't guess.

Fit tolerances seen in printable MagSafe holders: +0.15 mm snug, −0.2 mm press-fit in PETG, PLA often too
tight. Print `stl/magsafe_fit_test_rings.stl` (+0.0 … +0.4 mm, 1–5 tabs) and pick the snug one.
The ring set is 192 × 124 mm. It fits an A1/P1/X1 bed, but not an A1 mini.

## 6. Prior art (no public SO-101 phone-face project found)

| Project | Reuse |
|---|---|
| [Reachy Mini conversation app](https://github.com/pollen-robotics/reachy_mini_conversation_app) (Apache-2.0) | Architecture: queued main moves + breathing layer + speech wobble, VAD with barge-in, emotion/dance tools |
| [Apple ELEGNT](https://arxiv.org/abs/2501.12493) (lamp robot paper) | Vocabulary of functional vs expressive motion primitives |
| [Stack-chan](https://github.com/stack-chan/stack-chan) (Apache-2.0) | Pan/tilt + face behaviours, avatar code |
| LOOI (closed, commercial) | The closest product: phone as face/brain on a MagSafe mount with charging. Ideas only |
| [Romo](https://github.com/Navideck/Romo) (license unverified) | iOS face/character animation |
| [kaia-face.js](https://github.com/kaiaai/kaia-face.js), [HCI-FACE](https://hci-face.readthedocs.io) (licenses unchecked) | Browser robot faces for the Safari face app |

## 7. Flags for later

- The recorded sleep fold was read **without** a phone. Check a ~165 × 78 mm phone envelope against the base
  and the table at that pose before commanding it with the phone on.
- Design the L-cradle once the phone model is known (§5).
- The new `.venv` has no LeRobot yet. Before phase 2, check where the `my_follower` calibration JSON lives
  against the path the current `so_follower` class looks up. If they differ, `connect()` starts interactive
  recalibration on the real arm.
