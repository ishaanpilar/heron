"""Face tracker: Mac camera -> largest face -> smoothed look direction.

The Mac camera (OpenCV index 0) faces the user and cannot see the arm. This module only answers
"where is Ishaan's face in that camera"; mapping the answer onto joints is the motion code's job.

Coordinate convention (what `on_look(x, y, present)` receives)
---------------------------------------------------------------
* ``x`` in -1..1. **+x = the face is to the user's right**, as the user sits facing the Mac. That is
  the right-hand side of a mirrored "selfie" preview, and the LEFT side of the raw OpenCV frame
  (OpenCV delivers the un-mirrored sensor image). ``x = 1 - 2*cx`` with ``cx`` the face centre as a
  fraction of the raw frame width. Pass ``mirror=False`` if a camera already delivers mirrored frames.
* ``y`` in -1..1. **+y = the face is above the frame centre**. ``y = 1 - 2*cy`` (image rows grow down).
* ``present``: a face is currently tracked. When the face has been gone for ``lost_after_s`` the tracker
  emits once with ``present=False`` and the last smoothed x, y (the consumer decides what to do, e.g.
  hold or recentre). The next sighting snaps the smoother to the new position.

Emission rules (``LookFilter``)
-------------------------------
* Exponential smoothing (``alpha`` per detection).
* Emit only when the smoothed point differs from the LAST EMITTED point by more than ``dead_zone`` on
  either axis (so slow drift still emits once it accumulates), or when ``present`` changes.
* At most one emit per ``min_interval_s`` (0.5 s = 2/s). A blocked emit is not lost: it is sent on
  the first frame after the window opens, if the condition still holds.

Nothing here imports cv2 or mediapipe at module level; the real camera and detector import them
lazily so tests can inject detections without either.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import queue
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable, Optional, Protocol, Union

log = logging.getLogger(__name__)

MODEL_DIR = Path(__file__).resolve().parent / "models"
MODEL_PATH = MODEL_DIR / "blaze_face_short_range.tflite"
MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/face_detector/"
             "blaze_face_short_range/float16/latest/blaze_face_short_range.tflite")

LookCallback = Callable[[float, float, bool], Union[Awaitable[None], None]]


# --------------------------------------------------------------------------------------------------
# Pure helpers
# --------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Detection:
    """One face box in the RAW (un-mirrored) frame, all values as fractions of width/height (0..1)."""
    x: float          # left edge
    y: float          # top edge
    w: float
    h: float
    score: float = 1.0

    @property
    def area(self) -> float:
        return max(0.0, self.w) * max(0.0, self.h)

    @property
    def centre(self) -> tuple[float, float]:
        return self.x + self.w / 2.0, self.y + self.h / 2.0


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else hi if v > hi else v


def pick_largest(detections: Iterable[Detection]) -> Optional[Detection]:
    """The detection with the largest box area, or None."""
    best = None
    for d in detections:
        if best is None or d.area > best.area:
            best = d
    return best


def normalise(det: Detection, mirror: bool = True) -> tuple[float, float]:
    """Face centre -> (x, y) in -1..1 using the module's convention (+x user's right, +y up)."""
    cx, cy = det.centre
    x = 1.0 - 2.0 * cx if mirror else 2.0 * cx - 1.0
    y = 1.0 - 2.0 * cy
    return _clamp(x, -1.0, 1.0), _clamp(y, -1.0, 1.0)


def to_look_angles(x: float, y: float, max_yaw: float = 25.0,
                   max_pitch: float = 10.0) -> tuple[float, float]:
    """Map a normalised face position to look angles in degrees.

    Linear: ``yaw = x * max_yaw``, ``pitch = y * max_pitch``; inputs are clamped to -1..1 first, so the
    result is always within +-max_yaw / +-max_pitch. NaN is treated as 0.

    Signs follow the input convention: **+yaw = toward the user's right** (as the user faces the Mac),
    **+pitch = up**. Which way that turns ``shoulder_pan`` / ``wrist_flex`` depends on where the arm
    sits relative to the camera; that mapping (and its sign) belongs to the motion layer.
    """
    x = 0.0 if x != x else _clamp(float(x), -1.0, 1.0)
    y = 0.0 if y != y else _clamp(float(y), -1.0, 1.0)
    return x * abs(max_yaw), y * abs(max_pitch)


@dataclass(frozen=True)
class Look:
    x: float
    y: float
    present: bool


class LookFilter:
    """Smoothing + dead zone + rate limit + presence debounce. Pure: the caller passes ``now``."""

    def __init__(self, alpha: float = 0.35, dead_zone: float = 0.08, min_interval_s: float = 0.5,
                 lost_after_s: float = 1.0):
        if not 0.0 < alpha <= 1.0:
            raise ValueError("alpha must be in (0, 1]")
        self.alpha = alpha
        self.dead_zone = dead_zone
        self.min_interval_s = min_interval_s
        self.lost_after_s = lost_after_s
        self.smoothed: Optional[tuple[float, float]] = None
        self.present = False
        self.last_emitted: Optional[Look] = None
        self._last_emit_t: Optional[float] = None
        self._last_seen_t: Optional[float] = None

    def update(self, xy: Optional[tuple[float, float]], now: float) -> Optional[Look]:
        """Feed one frame's measurement (None = no face this frame). Returns a Look to emit, or None."""
        if xy is not None:
            self._last_seen_t = now
            if not self.present or self.smoothed is None:
                self.smoothed = (float(xy[0]), float(xy[1]))     # (re)acquire: snap
                self.present = True
            else:
                a = self.alpha
                sx, sy = self.smoothed
                self.smoothed = (sx + a * (xy[0] - sx), sy + a * (xy[1] - sy))
        elif self.present and self._last_seen_t is not None \
                and now - self._last_seen_t >= self.lost_after_s:
            self.present = False

        if self.smoothed is None:
            return None
        if self._last_emit_t is not None and now - self._last_emit_t < self.min_interval_s:
            return None                                    # rate-limited; re-checked next frame

        last = self.last_emitted
        sx, sy = self.smoothed
        if last is None:
            want = self.present
        elif last.present != self.present:
            want = True
        elif self.present:
            want = abs(sx - last.x) > self.dead_zone or abs(sy - last.y) > self.dead_zone
        else:
            want = False
        if not want:
            return None
        look = Look(round(sx, 4), round(sy, 4), self.present)
        self.last_emitted = look
        self._last_emit_t = now
        return look


# --------------------------------------------------------------------------------------------------
# Sources and detectors
# --------------------------------------------------------------------------------------------------

class FrameSource(Protocol):
    def read(self) -> Any: ...          # a frame, or None if nothing this tick
    def close(self) -> None: ...


class Detector(Protocol):
    def detect(self, frame: Any) -> list[Detection]: ...
    def close(self) -> None: ...


class CameraSource:
    """OpenCV capture (AVFoundation on macOS). Opened in __init__ so permission errors surface early."""

    def __init__(self, index: int = 0, width: int = 640, height: int = 480):
        import cv2  # lazy
        self._cv2 = cv2
        backend = cv2.CAP_AVFOUNDATION if hasattr(cv2, "CAP_AVFOUNDATION") else cv2.CAP_ANY
        self.cap = cv2.VideoCapture(index, backend)
        if not self.cap.isOpened():
            self.cap.release()
            raise RuntimeError(f"could not open camera {index} (macOS camera permission for the "
                               "terminal/app running Python?)")
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        self.failures = 0

    def read(self):
        ok, frame = self.cap.read()
        if not ok or frame is None:
            self.failures += 1
            return None
        return frame

    def close(self) -> None:
        self.cap.release()


class MediaPipeFaceDetector:
    """MediaPipe Tasks FaceDetector (BlazeFace short range), IMAGE mode, on BGR frames."""

    def __init__(self, model_path: Path | str = MODEL_PATH, min_confidence: float = 0.5):
        model_path = Path(model_path)
        if not model_path.is_file():
            raise FileNotFoundError(
                f"face model missing: {model_path}\nDownload it with:\n"
                f"  curl -fsSL -o '{model_path}' {MODEL_URL}")
        import mediapipe as mp  # lazy
        from mediapipe.tasks.python import BaseOptions, vision
        self._mp = mp
        opts = vision.FaceDetectorOptions(
            base_options=BaseOptions(model_asset_path=str(model_path)),
            running_mode=vision.RunningMode.IMAGE,
            min_detection_confidence=min_confidence)
        self._det = vision.FaceDetector.create_from_options(opts)

    def detect(self, frame) -> list[Detection]:
        h, w = frame.shape[:2]
        rgb = frame[:, :, ::-1].copy()            # BGR -> RGB, contiguous
        image = self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=rgb)
        result = self._det.detect(image)
        out = []
        for d in result.detections or []:
            bb = d.bounding_box
            score = d.categories[0].score if d.categories else 1.0
            out.append(Detection(bb.origin_x / w, bb.origin_y / h, bb.width / w, bb.height / h,
                                 float(score)))
        return out

    def close(self) -> None:
        self._det.close()


class InjectedSource:
    """Fake source for --dry-run and tests: each "frame" is a list of Detections you push in.

    ``inject([])`` means "a frame with no face". ``read()`` returns None (no frame) if nothing was
    injected within ``timeout``; such ticks are ignored by the tracker.
    """

    def __init__(self, timeout: float = 0.05):
        self._q: queue.Queue = queue.Queue()
        self._timeout = timeout

    def inject(self, detections: Iterable[Detection]) -> None:
        self._q.put(list(detections))

    def read(self):
        try:
            return self._q.get(timeout=self._timeout)
        except queue.Empty:
            return None

    def close(self) -> None:
        pass


class PassThroughDetector:
    """Detector for InjectedSource: the frame already is the list of detections."""

    def detect(self, frame) -> list[Detection]:
        return list(frame)

    def close(self) -> None:
        pass


# --------------------------------------------------------------------------------------------------
# The tracker
# --------------------------------------------------------------------------------------------------

class FaceTracker:
    """Background-thread face tracker that calls ``on_look(x, y, present)`` on an asyncio loop.

    ``on_look`` may be ``async def`` (scheduled with run_coroutine_threadsafe) or a plain function
    (scheduled with call_soon_threadsafe). Either way it runs on the loop given to ``start``.

    Real camera::

        tracker = FaceTracker(on_look)
        tracker.start(asyncio.get_running_loop())
        ...
        tracker.stop()

    Dry run (no camera, no MediaPipe)::

        tracker = FaceTracker(on_look, dry_run=True)
        tracker.start(loop)
        tracker.inject([Detection(0.4, 0.3, 0.2, 0.25)])
    """

    def __init__(self, on_look: LookCallback, *, camera_index: int = 0, fps: float = 12.0,
                 mirror: bool = True, dry_run: bool = False,
                 source: Optional[FrameSource] = None, detector: Optional[Detector] = None,
                 alpha: float = 0.35, dead_zone: float = 0.08, min_interval_s: float = 0.5,
                 lost_after_s: float = 1.0, model_path: Path | str = MODEL_PATH,
                 min_confidence: float = 0.5,
                 on_frame: Optional[Callable[[list[Detection], Optional[Look]], None]] = None,
                 clock: Callable[[], float] = time.monotonic):
        self.on_look = on_look
        self.camera_index = camera_index
        self.fps = fps
        self.mirror = mirror
        self.dry_run = dry_run
        self.model_path = model_path
        self.min_confidence = min_confidence
        self.on_frame = on_frame          # called IN THE TRACKER THREAD each frame (for --preview)
        self.clock = clock
        self.filter = LookFilter(alpha, dead_zone, min_interval_s, lost_after_s)
        if dry_run:
            source = source or InjectedSource()
            detector = detector or PassThroughDetector()
        self.source = source
        self.detector = detector
        self.frames = 0
        self.last_look: Optional[Look] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    # -- lifecycle ---------------------------------------------------------------------------------
    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        """Open the camera/detector (here, so errors raise in the caller) and start the thread."""
        if self.running:
            return
        self._loop = loop
        if self.source is None:
            self.source = CameraSource(self.camera_index)
        if self.detector is None:
            try:
                self.detector = MediaPipeFaceDetector(self.model_path, self.min_confidence)
            except Exception:
                self.source.close()
                self.source = None
                raise
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="face-tracker", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        """Stop the thread and release the camera and detector. Safe to call twice."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
            if self._thread.is_alive():
                log.warning("face tracker thread did not stop within %.1fs", timeout)
            self._thread = None
        # Release here too in case the thread never started.
        self._close_io()

    def inject(self, detections: Iterable[Detection]) -> None:
        """Dry-run only: push one fake frame's detections."""
        if not isinstance(self.source, InjectedSource):
            raise RuntimeError("inject() needs dry_run=True (or an InjectedSource)")
        self.source.inject(detections)

    # -- internals ---------------------------------------------------------------------------------
    def _close_io(self) -> None:
        for name in ("source", "detector"):
            obj = getattr(self, name)
            if obj is None:
                continue
            try:
                obj.close()
            except Exception:
                log.exception("closing %s", name)
        if not self.dry_run:          # a real camera/detector is reopened on the next start()
            self.source = None
            self.detector = None

    def _run(self) -> None:
        period = 1.0 / self.fps if self.fps > 0 else 0.0
        try:
            while not self._stop.is_set():
                t0 = time.monotonic()
                self.step()
                if not self.dry_run and period:
                    self._stop.wait(max(0.0, period - (time.monotonic() - t0)))
        except Exception:
            log.exception("face tracker thread crashed")

    def step(self) -> Optional[Look]:
        """One iteration: read, detect, filter, maybe emit. Public so tests can drive it directly."""
        frame = self.source.read()
        if frame is None:
            return None
        try:
            dets = self.detector.detect(frame)
        except Exception:
            log.exception("face detection failed")
            return None
        self.frames += 1
        best = pick_largest(dets)
        xy = normalise(best, self.mirror) if best is not None else None
        look = self.filter.update(xy, self.clock())
        if self.on_frame is not None:
            try:
                self.on_frame(dets, look)
            except Exception:
                log.exception("on_frame callback failed")
        if look is not None:
            self.last_look = look
            self._emit(look)
        return look

    def _emit(self, look: Look) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            if inspect.iscoroutinefunction(self.on_look):
                fut = asyncio.run_coroutine_threadsafe(
                    self.on_look(look.x, look.y, look.present), loop)
                fut.add_done_callback(_log_future_error)
            else:
                loop.call_soon_threadsafe(self.on_look, look.x, look.y, look.present)
        except RuntimeError:          # loop closed between the check and the call
            pass


def _log_future_error(fut) -> None:
    if fut.cancelled():
        return
    exc = fut.exception()
    if exc is not None:
        log.error("on_look callback raised: %r", exc)
