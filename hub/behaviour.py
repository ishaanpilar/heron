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

    async def _wake_if_asleep(self) -> None:
        if self.state.sleeping and not self.fault_active:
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
