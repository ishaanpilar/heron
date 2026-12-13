"""Face tracking (BRIEF phase 5): Mac camera -> smoothed look direction. See tracker.py."""

from .tracker import (MODEL_PATH, MODEL_URL, Detection, FaceTracker, InjectedSource, Look,
                      LookFilter, normalise, pick_largest, to_look_angles)

__all__ = ["MODEL_PATH", "MODEL_URL", "Detection", "FaceTracker", "InjectedSource", "Look",
           "LookFilter", "normalise", "pick_largest", "to_look_angles"]
