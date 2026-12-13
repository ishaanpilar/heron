# Build: print, assemble, first power-on

## Print (Bambu P1S, PLA)

| File | What | How to print |
|---|---|---|
| `stl/magsafe_head.stl` | **v2**: one part, with your Ambrane collar, a D-shaped flange with your exact cavity (bore, channel, hexagon opening) turned toward the arm, two side plates that bolt to motor 6's horn and idler, an end wall and 45° gussets | Flat magnetic face on the bed (Textured PEI). **Supports OFF.** 0.2 mm layers, **5 walls**, 5 top/bottom layers, **40 % gyroid**. Seam: aligned or back. Cooling on as usual for PLA |
| `stl/wrist_roll_follower_nofinger.stl` | the SO-101 fixed-jaw bracket with its finger cut off | Same orientation and settings you used for the original SO-101 part |

Design for printing (checked by `cad/head_v2.py` on every build):
- **No supports.** No surface faces down more than 45° from vertical, apart from the Ø3.2 screw-hole roofs
  and your own collar lip (both print fine unsupported). The check reports **0 mm²** needing support.
- **Chamfers, not fillets:** 45° chamfers on the edges and 45° gussets where plates meet the flange, so no
  sharp inside corner starts a fatigue crack.
- **Layer lines:** the flange and collar print flat, so in-plane loads run along the layers. The weak direction
  is where the plates meet the flange. A 30 N pry at the far edge of the collar (more than MagSafe's own
  8–11 N pull-off) gives **~1.4 MPa** across the layers, against ~15–25 MPa for PLA.
- **Your mounting cavity, exactly.** Bore, entry chamfer, Ø55 lip, the 8 mm strain-relief channel and the two
  honeycomb hexagons it opens into are cut straight from your 3MF (`cad/ref/ambrane_cavity.stl`), not redrawn.
  The only change is direction: the channel points toward the arm. Overlay of your file vs the head:
  [img/cavity_vs_3mf.png](img/cavity_vs_3mf.png).
- **Cable route, as in your mount:** strain relief in the channel, cable over the 2.5 mm floor into the hexagon
  opening (~20 × 24 mm) and straight out of the back, between the two plates. It's all open at the back, so the
  cable (and its USB-C plug) is laid in; nothing has to be threaded. The cross-web is now an end wall beyond the
  hexagons so it doesn't cover them.
- **One known thin spot:** the stock bracket comes within 10.7 mm of motor 6's axis, so the rim of one horn-side
  screw counterbore is ~0.8 mm. There's still 2.0 mm around the screw shank, and the clamp load goes into the pocket
  floor. The original SO-101 jaw has the same constraint.
- Tilt range with nothing touching (head + charger + phone + cable vs bracket, motor 6, wrist): **−16° … +36°**.
  Software limits are −12/+32, capped at ±30° until a supervised sweep.

Regenerate:
```
.venv/bin/python cad/extract_collar.py     # reference collar from Ambrane+Magsafe+Mount+v2.3mf (for the fit check)
.venv/bin/python cad/magsafe_head.py --no-sweep   # trimmed bracket (stl/wrist_roll_follower_nofinger.stl)
.venv/bin/python cad/head_v2.py            # the head -> stl/magsafe_head.stl, all checks, cad/tilt_limits.json
```

![mount](img/magsafe_head.png)

## Assemble

1. Take the moving jaw off motor 6's horn. Keep the screws.
2. Swap the fixed bracket (`Wrist_Roll_Follower`) for the no-finger version. Motor 6 moves across with its
   screws, exactly as in the SO-101 assembly guide.
3. Screw the head's two plates to motor 6's horn (+ side) and rear idler horn with the jaw's original screws.
   The 4-hole pattern is turned 40° from the old jaw, so tilt zero sits mid-range.
4. Press the Ambrane charger in from the flat magnetic side, as in your monitor mount: face flush, strain relief
   in the channel at the back, exactly as in your monitor mount. Lay the cable along the channel and up out of
   the hexagon opening, between the two plates. Take it up the arm from there, and leave a loose service loop
   at the wrist: enough for ±100° of wrist_roll and the head's tilt.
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
