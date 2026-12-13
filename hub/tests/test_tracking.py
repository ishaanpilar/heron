"""Face tracker tests: injected detections, fake clock, mocked MediaPipe. No camera."""

import asyncio
import sys
import types

import pytest

from hub.tracking import tracker as T
from hub.tracking.tracker import (Detection, FaceTracker, LookFilter, normalise, pick_largest,
                                  to_look_angles)


def box_at(cx, cy, size=0.2, score=0.9):
    """A detection whose centre is (cx, cy) in RAW frame fractions."""
    return Detection(cx - size / 2, cy - size / 2, size, size, score)


# -- pure helpers ----------------------------------------------------------------------------------

def test_cv2_and_mediapipe_not_imported_by_module():
    # The module must be importable without either (the test suite relies on it).
    src = open(T.__file__).read().split('"""', 2)[2]
    top = [l for l in src.splitlines() if l.startswith(("import ", "from "))]
    assert not any("cv2" in l or "mediapipe" in l for l in top)


def test_normalise_centre_is_zero():
    assert normalise(box_at(0.5, 0.5)) == (0.0, 0.0)


def test_normalise_mirror_convention():
    # Raw frame LEFT edge = user's RIGHT (camera faces the user) -> +x.
    x, _ = normalise(box_at(0.1, 0.5))
    assert x == pytest.approx(0.8)
    x, _ = normalise(box_at(0.9, 0.5))
    assert x == pytest.approx(-0.8)
    # mirror=False: frame already mirrored, so frame right = +x.
    x, _ = normalise(box_at(0.9, 0.5), mirror=False)
    assert x == pytest.approx(0.8)


def test_normalise_up_is_positive_y_and_clamped():
    _, y = normalise(box_at(0.5, 0.1))
    assert y == pytest.approx(0.8)
    _, y = normalise(box_at(0.5, 0.9))
    assert y == pytest.approx(-0.8)
    x, y = normalise(Detection(-0.5, 1.2, 0.2, 0.2))     # box partly outside the frame
    assert -1.0 <= x <= 1.0 and -1.0 <= y <= 1.0


def test_pick_largest():
    small, big = box_at(0.2, 0.5, 0.1), box_at(0.8, 0.5, 0.3)
    assert pick_largest([small, big]) is big
    assert pick_largest([]) is None


def test_to_look_angles_linear_and_clamped():
    assert to_look_angles(0, 0) == (0.0, 0.0)
    assert to_look_angles(1, 1) == (25.0, 10.0)
    assert to_look_angles(-0.5, 0.5) == (-12.5, 5.0)
    assert to_look_angles(3, -7) == (25.0, -10.0)
    assert to_look_angles(0.5, 0.5, max_yaw=40, max_pitch=20) == (20.0, 10.0)
    assert to_look_angles(float("nan"), 0.2) == (0.0, pytest.approx(2.0))


# -- LookFilter ------------------------------------------------------------------------------------

def test_filter_first_sighting_emits_snapped():
    f = LookFilter()
    look = f.update((0.5, -0.2), now=0.0)
    assert look == T.Look(0.5, -0.2, True)


def test_filter_no_face_ever_emits_nothing():
    f = LookFilter()
    assert all(f.update(None, now=t * 0.1) is None for t in range(50))


def test_filter_dead_zone_suppresses_jitter():
    f = LookFilter(alpha=1.0)
    f.update((0.0, 0.0), 0.0)
    for i in range(1, 20):
        assert f.update((0.05 * (-1) ** i, 0.07), now=i * 1.0) is None


def test_filter_dead_zone_measured_from_last_emit_so_drift_emits():
    f = LookFilter(alpha=1.0, dead_zone=0.08)
    f.update((0.0, 0.0), 0.0)
    out = [f.update((0.03 * i, 0.0), now=float(i)) for i in range(1, 6)]
    # 0.03, 0.06 stay inside; 0.09 crosses the dead zone vs the last emit (0.0).
    assert out[0] is None and out[1] is None
    assert out[2] is not None and out[2].x == pytest.approx(0.09)


def test_filter_exponential_smoothing():
    f = LookFilter(alpha=0.5, dead_zone=0.0, min_interval_s=0.0)
    f.update((0.0, 0.0), 0.0)
    look = f.update((1.0, 0.0), 1.0)
    assert look.x == pytest.approx(0.5)
    look = f.update((1.0, 0.0), 2.0)
    assert look.x == pytest.approx(0.75)


def test_filter_rate_limit_two_per_second_and_pending_not_lost():
    f = LookFilter(alpha=1.0, dead_zone=0.08, min_interval_s=0.5)
    assert f.update((0.0, 0.0), 0.0) is not None
    assert f.update((0.5, 0.0), 0.1) is None          # big move, but inside the 0.5 s window
    assert f.update((0.5, 0.0), 0.3) is None
    look = f.update((0.5, 0.0), 0.5)                  # window open: the held move goes out
    assert look is not None and look.x == pytest.approx(0.5)


def test_filter_rate_limit_over_many_frames():
    f = LookFilter(alpha=1.0, dead_zone=0.0, min_interval_s=0.5)
    emits = [t for t in range(100) if f.update(((-1) ** t * 0.9, 0.0), t / 12) is not None]
    times = [t / 12 for t in emits]
    assert all(b - a >= 0.5 - 1e-9 for a, b in zip(times, times[1:]))
    assert len(emits) <= int(100 / 12 / 0.5) + 1


def test_filter_absence_debounced_then_emitted_once():
    f = LookFilter(alpha=1.0, lost_after_s=1.0)
    f.update((0.3, 0.1), 0.0)
    assert f.update(None, 0.5) is None                # a short flicker is not "gone"
    lost = None
    for i in range(6, 30):
        r = f.update(None, i * 0.1)
        if r is not None:
            assert lost is None, "absence emitted twice"
            lost = r
    assert lost == T.Look(0.3, 0.1, False)            # last smoothed position, present=False


def test_filter_flicker_does_not_report_absence():
    f = LookFilter(alpha=1.0, lost_after_s=1.0)
    f.update((0.0, 0.0), 0.0)
    for i in range(1, 40):
        xy = (0.0, 0.0) if i % 3 == 0 else None       # face seen every 3rd frame (0.3 s)
        r = f.update(xy, i * 0.1)
        assert r is None or r.present


def test_filter_reacquire_snaps_to_new_position():
    f = LookFilter(alpha=0.2, lost_after_s=0.5)
    f.update((-0.8, 0.0), 0.0)
    f.update(None, 1.0)                                # lost
    look = f.update((0.7, 0.2), 2.0)
    assert look == T.Look(0.7, 0.2, True)


# -- FaceTracker in dry-run mode on a real loop -------------------------------------------------

async def _wait_for(pred, timeout=2.0):
    end = asyncio.get_running_loop().time() + timeout
    while not pred():
        if asyncio.get_running_loop().time() > end:
            raise AssertionError("timed out")
        await asyncio.sleep(0.01)


async def test_tracker_dry_run_calls_async_callback_on_loop():
    got = []
    loop = asyncio.get_running_loop()

    async def on_look(x, y, present):
        assert asyncio.get_running_loop() is loop
        got.append((x, y, present))

    tr = FaceTracker(on_look, dry_run=True, min_interval_s=0.0, lost_after_s=0.05)
    tr.start(loop)
    try:
        tr.inject([box_at(0.25, 0.5), box_at(0.8, 0.5, size=0.05)])   # largest is the first
        await _wait_for(lambda: len(got) >= 1)
        assert got[0] == (pytest.approx(0.5), pytest.approx(0.0), True)
        tr.inject([])
        await asyncio.sleep(0.08)
        tr.inject([])
        await _wait_for(lambda: len(got) >= 2)
        assert got[1][2] is False
    finally:
        tr.stop()
    assert not tr.running


async def test_tracker_plain_callback_and_rate_limit():
    got = []
    tr = FaceTracker(lambda x, y, p: got.append((x, y, p)), dry_run=True, alpha=1.0,
                     min_interval_s=10.0)
    tr.start(asyncio.get_running_loop())
    try:
        tr.inject([box_at(0.5, 0.5)])
        tr.inject([box_at(0.1, 0.5)])     # a large move, but inside the 10 s window
        await _wait_for(lambda: tr.frames >= 2)
        await asyncio.sleep(0.02)
    finally:
        tr.stop()
    assert got == [(0.0, 0.0, True)]


async def test_tracker_stop_is_idempotent_and_inject_requires_dry_run():
    tr = FaceTracker(lambda *a: None, dry_run=True)
    tr.stop()
    tr.start(asyncio.get_running_loop())
    tr.stop()
    tr.stop()
    real = FaceTracker(lambda *a: None, source=object(), detector=object())
    with pytest.raises(RuntimeError):
        real.inject([])


def test_tracker_step_with_custom_source_and_fake_clock():
    """Drive step() directly with a fake frame source/detector and a fake clock."""
    frames = iter(["f1", "f2", None, "f3"])
    now = [0.0]

    class Src:
        closed = False
        def read(self):
            return next(frames)
        def close(self):
            Src.closed = True

    class Det:
        def detect(self, frame):
            return {"f1": [box_at(0.5, 0.5)], "f2": [box_at(0.2, 0.2)], "f3": []}[frame]
        def close(self):
            pass

    tr = FaceTracker(lambda *a: None, source=Src(), detector=Det(), alpha=1.0, clock=lambda: now[0])
    assert tr.step() == T.Look(0.0, 0.0, True)
    now[0] = 0.6
    assert tr.step() == T.Look(0.6, 0.6, True)
    assert tr.step() is None                  # no frame this tick: ignored
    assert tr.frames == 2
    tr.stop()
    assert Src.closed


def test_tracker_emit_after_loop_closed_is_ignored():
    loop = asyncio.new_event_loop()
    tr = FaceTracker(lambda *a: None, dry_run=True)
    tr._loop = loop
    loop.close()
    tr._emit(T.Look(0.1, 0.1, True))          # must not raise


# -- MediaPipe wrapper with a mocked mediapipe ----------------------------------------------------

def test_mediapipe_detector_converts_pixels_to_fractions(monkeypatch, tmp_path):
    np = pytest.importorskip("numpy")
    model = tmp_path / "m.tflite"
    model.write_bytes(b"x")
    seen = {}

    class BB:
        origin_x, origin_y, width, height = 160, 120, 64, 48

    class Cat:
        score = 0.93

    class FakeDetector:
        def detect(self, image):
            seen["image"] = image
            return types.SimpleNamespace(detections=[types.SimpleNamespace(bounding_box=BB,
                                                                           categories=[Cat])])
        def close(self):
            seen["closed"] = True

    vision = types.SimpleNamespace(
        FaceDetectorOptions=lambda **kw: seen.setdefault("opts", kw),
        RunningMode=types.SimpleNamespace(IMAGE="IMAGE"),
        FaceDetector=types.SimpleNamespace(create_from_options=lambda o: FakeDetector()))
    python_mod = types.ModuleType("mediapipe.tasks.python")
    python_mod.BaseOptions = lambda model_asset_path: ("base", model_asset_path)
    python_mod.vision = vision
    mp = types.ModuleType("mediapipe")
    mp.Image = lambda image_format, data: ("img", image_format, data.shape)
    mp.ImageFormat = types.SimpleNamespace(SRGB="SRGB")
    monkeypatch.setitem(sys.modules, "mediapipe", mp)
    monkeypatch.setitem(sys.modules, "mediapipe.tasks", types.ModuleType("mediapipe.tasks"))
    monkeypatch.setitem(sys.modules, "mediapipe.tasks.python", python_mod)

    det = T.MediaPipeFaceDetector(model, min_confidence=0.6)
    assert seen["opts"]["min_detection_confidence"] == 0.6
    out = det.detect(np.zeros((480, 640, 3), np.uint8))
    assert out == [Detection(0.25, 0.25, 0.1, 0.1, pytest.approx(0.93))]
    assert seen["image"] == ("img", "SRGB", (480, 640, 3))
    det.close()
    assert seen["closed"]


def test_mediapipe_detector_missing_model_explains_download(tmp_path):
    with pytest.raises(FileNotFoundError, match="storage.googleapis.com"):
        T.MediaPipeFaceDetector(tmp_path / "nope.tflite")
