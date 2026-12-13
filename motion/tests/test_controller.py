"""Dry-run tests for the MotionController. No serial port is ever touched."""
import time

import pytest

from motion import config as C
from motion.arm import SimArm
from motion.controller import MotionController


def settle(mc, timeout=20):
    end = time.monotonic() + timeout
    time.sleep(0.2)
    while time.monotonic() < end:
        if mc._q.qsize() == 0 and not mc.moving:
            return
        time.sleep(0.05)
    raise AssertionError("did not settle")


@pytest.fixture
def mc():
    m = MotionController(dry_run=True, watchdog=False)
    yield m
    m.close()


def test_wake_reaches_home(mc):
    mc.wake()
    settle(mc)
    home = C.load_poses()["home"]["joints"]
    for j, v in home.items():
        assert abs(mc.target[j] - v) < 0.5, j
    assert not mc.sleeping


def test_tilt_never_leaves_limits(mc):
    lo, hi = C.tilt_limits()
    mc.wake()
    mc.look_at(0, 90)  # asks for far more pitch than allowed
    settle(mc)
    for w in mc.arm.log:
        if "tilt" in w:
            assert lo - 1e-6 <= w["tilt"] <= hi + 1e-6


def test_speed_cap(mc):
    mc.wake()
    settle(mc)
    mc.arm.log.clear()
    mc.set_orientation("landscape_left")  # 90 deg of roll
    t0 = time.monotonic()
    settle(mc)
    assert time.monotonic() - t0 >= 90 / C.MAX_SPEED  # >= 4.5 s at 20 deg/s


def test_stop_clears_queue(mc):
    mc.wake()
    mc.nod()
    mc.shake()
    mc.stop()
    assert mc._q.qsize() == 0


def test_orientation_rolls_wrist(mc):
    mc.wake()
    settle(mc)
    r0 = mc.target["wrist_roll"]
    mc.set_orientation("landscape_right")
    settle(mc)
    assert abs(mc.target["wrist_roll"] - (r0 - 90)) < 0.5


def test_unverified_pose_refused_on_real_arm():
    """With dry_run=False but a sim arm, unverified poses must be refused (no motion queued)."""
    events = []
    m = MotionController(dry_run=False, arm=SimArm(), watchdog=False, on_event=lambda k, d: events.append(k))
    try:
        m.wake()
        assert "refused" in events
        assert m._q.qsize() == 0
    finally:
        m.close()


class HotArm(SimArm):
    def health(self):
        return {"temps": {"shoulder_lift": 61, "elbow_flex": 40, "wrist_flex": 40}, "loads": {}}


def test_watchdog_overheat_faults_and_blocks_moves():
    faults = []
    m = MotionController(dry_run=True, arm=HotArm(), on_fault=faults.append)
    try:
        time.sleep(1.0)
        assert faults and "shoulder_lift" in faults[0]
        assert m.fault
        before = m._q.qsize()
        m.nod()  # ignored while faulted
        assert m._q.qsize() <= before
    finally:
        m.close()


class StuckArm(SimArm):
    def read(self):
        p = super().read()
        p["elbow_flex"] = self.log[0]["elbow_flex"] if self.log else p["elbow_flex"]  # elbow never moves
        return p


def test_stall_detected():
    faults = []
    m = MotionController(dry_run=True, arm=StuckArm(), watchdog=False, on_fault=faults.append)
    try:
        m.wake()  # elbow must travel 98 -> -75: it will lag > STALL_LAG
        time.sleep(4)
        assert faults and "stall" in faults[0]
    finally:
        m.close()


def test_landscape_look_at_never_moves_tilt(monkeypatch):
    monkeypatch.setattr(C, "TILT_SIGN", 1)
    monkeypatch.setattr(C, "TILT_Q_SIGN", 1)
    m = MotionController(dry_run=True, watchdog=False)
    try:
        m.wake()
        m.set_orientation("landscape_left")
        settle(m)
        tilt0 = m.target["tilt"]
        m.look_at(0, 10)
        settle(m)
        assert abs(m.target["tilt"] - tilt0) < 1e-6
        m.set_orientation("portrait")
        m.look_at(0, 10)
        settle(m)
        assert abs(m.target["tilt"] - 10) < 0.5
    finally:
        m.close()


def test_tilt_limits_follow_taught_signs(monkeypatch):
    monkeypatch.setattr(C, "TILT_SIGN", None)
    assert C.tilt_limits() == (-8.0, 8.0)
    monkeypatch.setattr(C, "TILT_SIGN", 1)
    monkeypatch.setattr(C, "TILT_Q_SIGN", 1)
    lo, hi = C.tilt_limits()
    monkeypatch.setattr(C, "TILT_Q_SIGN", -1)
    assert C.tilt_limits() == (-hi, -lo)  # flipped mapping flips the asymmetric CAD range
