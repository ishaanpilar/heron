# Build: print, assemble, first power-on

## Print (Bambu P1S, PLA)

| File | What | Notes |
|---|---|---|
| `stl/magsafe_head.stl` | the U-yoke from the SO-101 moving jaw (exact geometry) + strut + your Ambrane collar | Print with the flat magnetic face on the bed, as in your monitor mount. Tree supports for the yoke and strut. 4 walls, 30 % gyroid: it carries the phone |
| `stl/wrist_roll_follower_nofinger.stl` | the SO-101 fixed-jaw bracket with its finger cut off | Same orientation and settings you used for the original SO-101 part |

Both are generated:
```
.venv/bin/python cad/extract_collar.py     # collar from Ambrane+Magsafe+Mount+v2.3mf -> cad/ref/
.venv/bin/python cad/magsafe_head.py       # head + trimmed bracket -> stl/, tilt limits -> cad/tilt_limits.json
```
Knobs, if needed:
- `--zb`: the collar height. A lower value gives more tilt room but more torque.
- `--protrude`: clearance kept behind the Ø55 lip for the charger's back (default 6 mm, generous).
- `--q0`: which motor-6 angle counts as "level".

![mount](img/magsafe_head.png)

## Assemble

1. Take the moving jaw off motor 6's horn. Keep the screws.
2. Swap the fixed bracket (`Wrist_Roll_Follower`) for the no-finger version. Motor 6 moves across with its
   screws, exactly as in the SO-101 assembly guide.
3. Screw the head's yoke to motor 6's horn and idler, **in the same orientation the moving jaw had**.
4. Press the Ambrane charger in from the flat magnetic side, as in your monitor mount: face flush, strain relief
   in the notch at the back. The notch points along motor 6's axis, so the cable leaves sideways. Run it along the
   forearm and leave a loose service loop at the wrist, enough for ±100° of wrist_roll.
5. The charger needs its own USB-C PD supply. Never power it from the 5 V servo supply.
6. **Phone placement rule:** in portrait, motor 6's axis runs ACROSS the phone (left-right), so motor 6 nods
   the face up and down. MagSafe doesn't fix rotation: place the phone this way every time.
7. Before trusting landscape: hold the bare head vertical with the phone on it and turn it 90°. If the phone
   slides on the magnets, tell me and I'll add a small ledge.

## First power-on (supervised, with Ishaan holding the arm)

Everything is dry-run until `--arm` is given. `.venv` is pinned to LeRobot `81b8c5b` (`vendor/lerobot-known-good`),
the version the arm worked with on 9 Nov.

1. Read the arm unpowered: `.venv/bin/python -m motion --arm status`. Check that nothing is past its range.
   shoulder_lift rests ~8–9° past max, so lift it first.
2. **Teach tilt first** (torque off): `python -m motion --arm teach tilt_zero`. It asks you to hold the head
   level, tip the face up, then move it the way the old jaw opened, and stores the zero and both signs in
   `motion/poses.json`. Until this is done, tilt is clamped to ±8°. Powered tilt is also capped at ±30° until
   you've watched a full sweep: the CAD check doesn't model the forearm or the table.
3. **Teach the poses by hand** (torque stays off; hold the arm in the pose, press Enter):
   - `python -m motion --arm teach home`: tower pose, upper arm and forearm close to vertical, phone facing you.
     The more vertical, the less load.
   - `python -m motion --arm teach portrait_roll`: at home, roll the phone upright.
   - `python -m motion --arm teach sleep`: fold it, **checking the phone clears the base and the table**.
4. Small moves: `python -m motion --arm do nod`, then `attention`, then `landscape_left` / `portrait`.
5. Landscape direction: `do landscape_left` must turn the phone 90° **counter-clockwise as you see it**, with
   its top edge (Dynamic Island) pointing to your left (face app convention, `face/js/layout.js`). If it goes
   the other way, swap the ±90 signs in `MotionController.set_orientation` / `_orientation_offset`.
6. If `wake` faults with "stall" and nothing is in the way, it's most likely droop under load (LeRobot P=16),
   not a jam. Tell me rather than raising the limits.
7. Watch the temperatures: `status()` in the hub (`/health`). The watchdog stops the arm at 58 °C, or at 85 % load
   held for 3 s.

The so101-follower MCP server and the hub must never run at the same time: they share the serial port.
