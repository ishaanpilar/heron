"""Motion CLI. Dry-run is the default; the real arm needs --arm and a typed confirmation.

    python -m motion demo                 # dry-run: wake, orient, gestures, sleep; prints the trajectory
    python -m motion do nod               # one action (dry-run)
    python -m motion --arm do nod         # the real arm (asks you to confirm the arm is supported)
    python -m motion --arm status         # positions/temps/loads, torque untouched
    python -m motion --arm teach home     # read the pose UNPOWERED (hold the arm there by hand) and save it
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time

from . import config as C
from .controller import MotionController

ACTIONS = ["wake", "sleep", "home", "nod", "shake", "tilt_curious", "attention", "stop",
           "portrait", "landscape_left", "landscape_right"]


def confirm(prompt: str) -> bool:
    return input(f"{prompt} Type 'yes': ").strip().lower() == "yes"


def wait_idle(mc: MotionController, timeout: float = 60):
    end = time.monotonic() + timeout
    time.sleep(0.2)
    while time.monotonic() < end and (mc.status()["queued"] or mc.moving):
        time.sleep(0.1)


def do(mc: MotionController, action: str):
    if action in ("portrait", "landscape_left", "landscape_right"):
        mc.set_orientation(action)
    else:
        getattr(mc, action)()


def main():
    ap = argparse.ArgumentParser(prog="python -m motion")
    ap.add_argument("--arm", action="store_true", help="drive the REAL arm (default: dry-run)")
    ap.add_argument("--dry-run", action="store_true", help="explicit dry-run (the default)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("demo")
    d = sub.add_parser("do")
    d.add_argument("action", choices=ACTIONS)
    sub.add_parser("status")
    t = sub.add_parser("teach")
    t.add_argument("pose", choices=["tilt_zero", "home", "sleep", "portrait_roll"])
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    real = a.arm and not a.dry_run

    if a.cmd == "teach":
        if not real:
            sys.exit("teach reads the real arm: use --arm")
        from .arm import RealArm
        arm = RealArm()
        poses = C.load_poses()
        if a.pose == "tilt_zero":
            def pct():
                input()
                return float(arm.read_unpowered_raw()["gripper"])
            print("Torque stays OFF. Hold the head LEVEL (charger face square to the wrist), then press Enter.")
            zero = pct()
            print("Now tip the phone's face UP by ~15 deg (by hand), then press Enter.")
            up = pct() - zero
            print("Back to level, then move the head ~15 deg the way the OLD JAW OPENED, then press Enter.")
            opened = pct() - zero
            if abs(up) < 3 or abs(opened) < 3:
                sys.exit(f"moves too small to read (up {up:+.1f} %, open {opened:+.1f} %): try again, bigger")
            poses["_tilt"] = {"zero_pct": round(zero, 1), "sign": 1 if up > 0 else -1,
                              "q_sign": 1 if opened > 0 else -1, "verified": True,
                              "note": f"taught {time.strftime('%Y-%m-%d')}"}
            C.save_poses(poses)
            print(json.dumps(poses["_tilt"]))
            print("Now (re)teach home and sleep: their tilt values depend on this zero.")
            return
        if "_tilt" not in poses:
            sys.exit("teach tilt_zero first: home/sleep store tilt relative to it")
        print("Torque stays OFF. Hold the arm (with the phone) in the pose, then press Enter.")
        input()
        joints = arm.read_unpowered()
        if a.pose == "portrait_roll":
            poses["_orientation"]["portrait_roll"] = round(joints["wrist_roll"], 1)
            poses["_orientation"]["verified"] = True
        else:
            poses[a.pose] = {"verified": True, "note": f"taught {time.strftime('%Y-%m-%d')}",
                             "joints": {j: round(v, 1) for j, v in joints.items()}}
        C.save_poses(poses)
        print(json.dumps(joints, indent=1))
        return

    if a.cmd == "status" and real:
        from .arm import RealArm
        arm = RealArm()
        print(json.dumps({"unpowered_positions": arm.read_unpowered(), "past_range": arm.out_of_range()}, indent=1))
        return

    if real and not confirm("REAL ARM with the phone. Is Ishaan supporting the arm for power-on?"):
        sys.exit("aborted")

    events = []
    mc = MotionController(dry_run=not real, on_event=lambda k, d: events.append((k, d)),
                          on_fault=lambda r: print("FAULT:", r))
    try:
        if a.cmd == "status":
            print(json.dumps(mc.status(), indent=1))
        elif a.cmd == "do":
            do(mc, a.action)
            wait_idle(mc)
        elif a.cmd == "demo":
            for step in ["wake", "attention", "nod", "landscape_left", "tilt_curious", "portrait", "shake", "sleep"]:
                print("->", step)
                do(mc, step)
                wait_idle(mc)
        print(json.dumps({k: round(v, 1) for k, v in mc.target.items()}))
        print(json.dumps(mc.status()))
    finally:
        mc.close()


if __name__ == "__main__":
    main()
