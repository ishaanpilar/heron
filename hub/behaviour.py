"""Default behaviour (docs/PROTOCOL.md "Default behaviour").

Event-driven: the server calls `on_notification`, `on_tap`, `motion_action`, `set_face`;
the state calls back on card removal; a timer handles idle → sleep; a poller turns
`motion.status()["fault"]` into `on_motion_fault`. Every event method is a coroutine and
is directly callable from tests with the stub controller.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from .state import Card, HubState

log = logging.getLogger("hub.behaviour")

# MotionController methods that /motion may call, with how to call them.
MOTION_ACTIONS = (
    "wake", "sleep", "home", "set_orientation", "look_at", "nod", "shake",
    "tilt_curious", "attention", "idle", "stop", "clear_fault",
)
# What /notify's `gesture` may be. `none` keeps the arm still (no wake either).
GESTURES = ("attention", "nod", "shake", "tilt_curious", "none")


class Behaviour:
    def __init__(
        self,
        state: HubState,
        motion: Any,
        idle_sleep_s: float = 600.0,
        fault_poll_s: float = 1.0,
        happy_hold_s: float = 3.0,
        quiet_hours: tuple[int, int] | None = None,
    ) -> None:
        self.state = state
        self.motion = motion
        self.idle_sleep_s = idle_sleep_s
        self.fault_poll_s = fault_poll_s
        self.happy_hold_s = happy_hold_s
        self._idle_handle: asyncio.TimerHandle | None = None
        self._fault_task: asyncio.Task | None = None
        self._happy_task: asyncio.Task | None = None
        self._last_fault: Any = None
        # Latched on a motion fault: no automatic wake/gesture until status() clears it.
        # Explicit /motion calls still go through (debug / recovery).
        self.fault_active: bool = False
        self._bg: set[asyncio.Task] = set()
        # (start_minute, end_minute) of the day; notifications don't move the arm inside it
        self.quiet_hours = quiet_hours
        # Set by the server when voice is on (hub/voice/session.py VoiceSession)
        self.voice: Any = None
        self.voice_mode: str = "idle"
        state.card_removed_listeners.append(self._on_card_removed)

    # -- lifecycle -------------------------------------------------------------
    async def start(self) -> None:
        st = self._motion_status()
        self.state.sleeping = bool(st.get("sleeping", True))
        self.state.expression = "sleeping" if self.state.sleeping else "neutral"
        self._last_fault = st.get("fault")
        self.fault_active = bool(self._last_fault)
        if self.fault_active:
            self.state.expression = "sad"
            self.state.status_text = f"arm fault: {self._last_fault}"
        self.touch()
        if self.fault_poll_s > 0:
            self._fault_task = asyncio.create_task(self._fault_loop())

    async def stop(self) -> None:
        if self._idle_handle:
            self._idle_handle.cancel()
        for t in [self._fault_task, self._happy_task, *self._bg]:
            if t:
                t.cancel()

    # -- motion helpers -----------------------------------------------------------
    def _motion(self, name: str, *args: Any, **kwargs: Any) -> None:
        try:
            getattr(self.motion, name)(*args, **kwargs)
        except Exception:  # noqa: BLE001 - a motion error must not take down the hub
            log.exception("motion.%s failed", name)

    def _motion_status(self) -> dict[str, Any]:
        try:
            return dict(self.motion.status() or {})
        except Exception:  # noqa: BLE001
            log.exception("motion.status failed")
            return {}

    def _auto_motion(self, name: str, *args: Any, **kwargs: Any) -> None:
        """A move the default behaviour makes on its own: skipped while a fault is latched."""
        if self.fault_active:
            log.info("fault latched: skip automatic motion.%s", name)
            return
        self._motion(name, *args, **kwargs)

    def _rest_face(self) -> str:
        if self.fault_active:
            return "sad"
        return "sleeping" if self.state.sleeping else "neutral"

    def _readiness(self) -> dict[str, bool]:
        try:
            return dict(self.motion.readiness())
        except Exception:  # noqa: BLE001 - an older controller: assume dry-run rules
            return {"real": False, "home": True, "sleep": True, "orientation": True}

    async def _wake_if_asleep(self) -> None:
        if self.state.sleeping and not self.fault_active:
            if not self._readiness().get("home", True):
                # Real arm, home not taught: MotionController refuses wake(), so don't pretend it rose.
                log.info("not waking the arm: its home pose isn't taught yet")
                return
            self._motion("wake")
            await self.state.set_sleeping(False)

    # -- idle timer -------------------------------------------------------------------
    def touch(self) -> None:
        """Something happened: restart the idle → sleep countdown."""
        if self._idle_handle:
            self._idle_handle.cancel()
            self._idle_handle = None
        if self.idle_sleep_s > 0:
            loop = asyncio.get_running_loop()
            self._idle_handle = loop.call_later(self.idle_sleep_s, self._idle_fired)

    def _idle_fired(self) -> None:
        self._idle_handle = None
        task = asyncio.create_task(self.on_idle())
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)

    async def on_idle(self) -> None:
        if self.state.sleeping or self.fault_active:
            return
        log.info("idle for %.0f s: going to sleep", self.idle_sleep_s)
        await self.go_to_sleep()

    async def go_to_sleep(self, text: str | None = None) -> None:
        self._cancel_happy()
        self._motion("sleep")
        await self.state.set_sleeping(True, text)
        await self.state.set_face("sleeping")

    # -- events ------------------------------------------------------------------------
    async def on_notification(
        self,
        source: str,
        title: str,
        body: str = "",
        priority: str = "normal",
        ttl_s: float = 12.0,
        icon: str | None = None,
        gesture: str | None = None,
    ) -> Card:
        self.touch()
        gesture = gesture or "attention"
        if self.in_quiet_hours():
            gesture = "none"  # card only: don't wake or move the arm at night
        if gesture != "none":
            await self._wake_if_asleep()
        card = await self.state.add_card(
            source=source, title=title, body=body, priority=priority, ttl_s=ttl_s, icon=icon
        )
        self._cancel_happy()
        await self.state.set_face("alert" if priority == "high" else "surprised")
        if gesture != "none":
            self._auto_motion(gesture)
        return card

    async def _on_card_removed(self, card: Card, reason: str) -> None:
        # Once the last card is gone, the face goes back to its resting face:
        # neutral when awake, sleeping when asleep, sad while a fault is latched.
        if self.state.cards:
            return
        if self.state.expression in ("alert", "surprised"):
            await self.state.set_face(self._rest_face())

    async def on_tap(self, x: float | None = None, y: float | None = None,
                     card_id: str | None = None) -> None:
        self.touch()
        if card_id:
            await self.state.dismiss(card_id)
            return
        if self.voice is not None:
            # Voice on: a tap means "listen to me" (or "stop talking"). Wakes the arm unless faulted.
            await self._wake_if_asleep()
            await self.voice.on_tap()
            return
        if self.fault_active:
            return  # stay sad and still until the fault clears
        await self._wake_if_asleep()
        self.state.status_text = None
        await self.state.set_face("happy")
        self._auto_motion("nod", 1)
        self._cancel_happy()
        if self.happy_hold_s > 0:
            self._happy_task = asyncio.create_task(self._happy_then_neutral())

    def _cancel_happy(self) -> None:
        if self._happy_task and not self._happy_task.done():
            self._happy_task.cancel()
        self._happy_task = None

    async def _happy_then_neutral(self) -> None:
        try:
            await asyncio.sleep(self.happy_hold_s)
        except asyncio.CancelledError:
            return
        if self.state.expression == "happy" and not self.state.sleeping:
            await self.state.set_face("neutral")

    async def set_face(self, expression: str, look: dict[str, float] | None = None) -> None:
        """POST /face (debug). Counts as activity."""
        self.touch()
        self._cancel_happy()
        await self.state.set_face(expression, look)

    async def motion_action(self, action: str, args: Any = None) -> None:
        """POST /motion (debug). Keeps hub state in step with sleep/wake/orientation."""
        if action not in MOTION_ACTIONS:
            raise ValueError(f"action must be one of {MOTION_ACTIONS}")
        if isinstance(args, dict):
            pos, kw = [], dict(args)
        elif isinstance(args, list):
            pos, kw = list(args), {}
        elif args is None:
            pos, kw = [], {}
        else:
            pos, kw = [args], {}
        if action == "set_orientation":
            value = kw.get("value", pos[0] if pos else None)
            if value not in ("portrait", "landscape_left", "landscape_right"):
                raise ValueError("set_orientation needs value: portrait|landscape_left|landscape_right")
        self.touch()
        if action == "sleep":
            await self.go_to_sleep()
            return
        # Raise TypeError for bad args before touching state.
        getattr(self.motion, action)(*pos, **kw)
        if action in ("wake", "home") and self.state.sleeping:
            await self.state.set_sleeping(False)
            await self.state.set_face("neutral")
        elif action == "set_orientation":
            await self.state.set_orientation(kw.get("value", pos[0] if pos else None))

    # -- faults ---------------------------------------------------------------------------
    async def _fault_loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(self.fault_poll_s)
                await self.check_fault()
            except asyncio.CancelledError:
                return
            except Exception:  # noqa: BLE001
                log.exception("fault poll failed")

    async def check_fault(self) -> None:
        fault = self._motion_status().get("fault")
        if fault and fault != self._last_fault:
            self._last_fault = fault
            await self.on_motion_fault(fault)
        elif not fault and self.fault_active:
            log.info("motion fault cleared")
            self._last_fault = None
            self.fault_active = False
            # Arm stays folded; the next event wakes it normally.
            await self.state.set_sleeping(True)
            await self.state.set_face("sleeping")
        elif not fault:
            self._last_fault = None

    async def on_motion_fault(self, fault: Any) -> None:
        log.warning("motion fault: %s", fault)
        self._cancel_happy()
        self.fault_active = True
        if "stall" in str(fault).lower():
            # Don't move a joint that just stalled: hold (as motion/controller.py does) and
            # let Ishaan look. Overheat/overload faults fold to sleep, where the load is lowest.
            self._motion("stop")
        else:
            self._motion("sleep")
        await self.state.set_face("sad")
        await self.state.set_sleeping(True, f"arm fault: {fault}")

    # -- quiet hours ---------------------------------------------------------------------
    def in_quiet_hours(self, now: "datetime | None" = None) -> bool:
        if not self.quiet_hours:
            return False
        from datetime import datetime
        now = now or datetime.now()
        m = now.hour * 60 + now.minute
        start, end = self.quiet_hours
        return start <= m < end if start <= end else (m >= start or m < end)

    # -- voice (hub/voice) ---------------------------------------------------------------
    async def voice_state(self, mode: str) -> None:
        """VoiceSession tells us idle | listening | thinking | speaking. Talking counts as activity."""
        prev, self.voice_mode = self.voice_mode, mode
        self.touch()
        if mode == "listening":
            # No wake here: listening after "goodnight" must not unfold the arm. The wake word and
            # taps wake it (on_wake_word / on_tap).
            self._cancel_happy()
            if self.state.expression != "listening" and not self.fault_active:
                await self.state.set_face("listening")
        elif mode == "thinking":
            self._cancel_happy()
            if not self.fault_active:
                await self.state.set_face("thinking")
        elif mode == "speaking":
            # The brain sets its own face with set_face; just leave "thinking"/"listening".
            if self.state.expression in ("thinking", "listening") and not self.fault_active:
                await self.state.set_face("neutral")
        elif mode == "idle" and prev != "idle":
            if self.state.expression in ("listening", "thinking") or self.fault_active:
                await self.state.set_face(self._rest_face())

    async def on_wake_word(self) -> None:
        """Ishaan said the bot's name: rise if folded (unless faulted or not yet taught)."""
        self.touch()
        await self._wake_if_asleep()

    async def mouth(self, level: float) -> None:
        await self.state.broadcast({"type": "mouth", "level": round(max(0.0, min(1.0, level)), 2)})

    def voice_context(self) -> str:
        bits = [f"phone {self.state.orientation}"]
        if self.state.sleeping:
            bits.append("arm folded asleep")
        if self.fault_active:
            bits.append(f"arm faulted: {self._last_fault}")
        if self.state.cards:
            bits.append(f"{len(self.state.cards)} card(s) on screen")
        return ", ".join(bits)

    LOOK_ANGLES = {"center": (0.0, 0.0), "left": (25.0, 0.0), "right": (-25.0, 0.0),
                   "up": (0.0, 12.0), "down": (0.0, -10.0)}

    async def body_act(self, name: str, args: dict[str, Any]) -> str:
        """The brain's tools (hub/voice/brain.py). Named actions only; motion honours the fault latch."""
        self.touch()
        if name == "set_face":
            self._cancel_happy()
            await self.state.set_face(args["expression"])
            return "ok"
        if name == "show_card":
            await self.state.add_card(source="voice", title=args["title"][:200], body=args["body"][:1000],
                                      ttl_s=30.0, icon="💬")
            return "shown for 30 s"
        if self.fault_active:
            return f"can't move: the arm is resting after a fault ({self._last_fault})"
        if name == "go_to_sleep":
            await self.go_to_sleep()
            return "folding up to sleep"
        ready = self._readiness()
        if not ready.get("home", True):
            return "can't move yet: my home pose hasn't been taught on the real arm"
        if name == "set_orientation" and not ready.get("orientation", True):
            return "can't rotate yet: my upright (portrait) position hasn't been taught on the real arm"
        if self.state.sleeping:
            self._motion("wake")
            await self.state.set_sleeping(False)
        if name == "gesture":
            self._motion(args["name"], *([1] if args["name"] in ("nod", "shake") else []))
            return "ok"
        if name == "set_orientation":
            self._motion("set_orientation", args["value"])
            await self.state.set_orientation(args["value"])
            return "rotating (takes a few seconds)"
        if name == "look":
            yaw, pitch = self.LOOK_ANGLES[args["direction"]]
            self._motion("look_at", yaw, pitch)
            return "ok"
        raise ValueError(f"unknown action {name}")

    # -- face tracking (hub/tracking, --track) ---------------------------------------------
    track_yaw_sign: float = 1.0   # TRACK_YAW_SIGN: flip if the arm turns AWAY from Ishaan (unverified)
    track_arm: bool = True

    async def on_user_look(self, x: float, y: float, present: bool) -> None:
        """Where Ishaan's face is in the Mac camera (-1..1, +x his right, +y up). The eyes always follow;
        the arm follows only when it's awake, still, not faulted and its home pose is taught.
        Doesn't count as activity: sitting there doesn't keep the arm from sleeping."""
        if self.state.sleeping or self.state.expression == "sleeping":
            return
        look = {"x": round(x, 2), "y": round(y, 2)} if present else {"x": 0.0, "y": 0.0}
        await self.state.set_face(self.state.expression, look)
        if not (present and self.track_arm) or self.fault_active or self.voice_mode == "speaking":
            return
        if self.in_quiet_hours() or not self._readiness().get("home", True):
            return
        st = self._motion_status()
        if st.get("moving") or st.get("queued"):
            return  # never pile up look moves behind a gesture
        from .tracking import to_look_angles
        yaw, pitch = to_look_angles(x, y)
        self._motion("look_at", self.track_yaw_sign * yaw, pitch)
