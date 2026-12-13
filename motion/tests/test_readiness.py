"""On the real arm, absolute moves need taught poses (voice can ask for them now)."""
from motion.arm import SimArm
from motion.controller import MotionController


class RealishArm(SimArm):
    dry_run = False


def test_real_arm_refuses_look_and_orientation_until_taught():
    events = []
    mc = MotionController(dry_run=False, arm=RealishArm(), watchdog=False,
                          on_event=lambda k, d: events.append((k, d)))
    try:
        mc.poses["home"]["verified"] = False
        before = len(mc.arm.log)
        mc.look_at(20, 5)
        mc.set_orientation("landscape_left")
        assert mc.orientation == "portrait"
        assert [k for k, _ in events].count("refused") == 2
        assert mc._q.qsize() == 0 and len(mc.arm.log) == before
        assert mc.readiness() == {"real": True, "home": False, "sleep": False, "orientation": False}
    finally:
        mc.close(fold=False)


def test_dry_run_allows_everything():
    mc = MotionController(dry_run=True, watchdog=False)
    try:
        assert all(v for k, v in mc.readiness().items() if k != "real")
    finally:
        mc.close(fold=False)
