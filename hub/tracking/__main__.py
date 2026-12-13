"""Manual check: `.venv/bin/python -m hub.tracking --preview [--seconds N]`.

Prints the largest face per frame (normalised x, y; +x = user's right, +y = up) and every emitted
look with its angles. `--dry-run` sweeps a fake face left -> right instead of using the camera.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import time

from .tracker import Detection, FaceTracker, normalise, pick_largest, to_look_angles


async def _main(args) -> int:
    loop = asyncio.get_running_loop()
    t_start = time.monotonic()

    async def on_look(x: float, y: float, present: bool) -> None:
        yaw, pitch = to_look_angles(x, y)
        print(f"{time.monotonic() - t_start:6.2f}s  LOOK  x={x:+.2f} y={y:+.2f} present={present}"
              f"  -> yaw={yaw:+.1f} pitch={pitch:+.1f}", flush=True)

    def on_frame(dets, look) -> None:
        if not args.preview:
            return
        best = pick_largest(dets)
        if best is None:
            print(f"{time.monotonic() - t_start:6.2f}s  frame: no face", flush=True)
        else:
            x, y = normalise(best, mirror=not args.no_mirror)
            print(f"{time.monotonic() - t_start:6.2f}s  frame: {len(dets)} face(s)  largest "
                  f"x={x:+.2f} y={y:+.2f} size={best.w:.2f}x{best.h:.2f} score={best.score:.2f}",
                  flush=True)

    tracker = FaceTracker(on_look, camera_index=args.camera, fps=args.fps,
                          mirror=not args.no_mirror, dry_run=args.dry_run, on_frame=on_frame)
    try:
        tracker.start(loop)
    except Exception as e:  # camera permission / missing model
        print(f"could not start tracker: {e}")
        return 1
    try:
        if args.dry_run:
            n = max(1, int(args.seconds * 10)) if args.seconds else 60
            for i in range(n):
                cx = 0.1 + 0.6 * i / max(1, n - 1)            # raw-frame left edge -> right
                tracker.inject([Detection(cx, 0.35, 0.2, 0.25, 0.99)])
                await asyncio.sleep(0.1)
        else:
            end = t_start + args.seconds if args.seconds else None
            while end is None or time.monotonic() < end:
                await asyncio.sleep(0.1)
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        frames = tracker.frames
        src = tracker.source
        failures = getattr(src, "failures", 0)
        tracker.stop()
        await asyncio.sleep(0.05)          # let the last scheduled callbacks run
        print(f"stopped: {frames} frames processed, {failures} failed camera reads")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(prog="python -m hub.tracking", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--preview", action="store_true", help="print every frame's detection")
    p.add_argument("--seconds", type=float, default=0.0, help="stop after N seconds (0 = Ctrl-C)")
    p.add_argument("--camera", type=int, default=0)
    p.add_argument("--fps", type=float, default=12.0)
    p.add_argument("--no-mirror", action="store_true", help="camera already delivers mirrored frames")
    p.add_argument("--dry-run", action="store_true", help="fake face sweep, no camera or MediaPipe")
    args = p.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    try:
        return asyncio.run(_main(args))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
