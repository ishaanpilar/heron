"""What the hub knows: face, orientation, sleeping, active cards, connected clients.

All mutation goes through HubState so that every change is broadcast to the face app the
same way. Card expiry runs on the event loop (one asyncio task per card).
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Protocol

log = logging.getLogger("hub.state")

EXPRESSIONS = ("neutral", "happy", "thinking", "listening", "sleeping", "surprised", "alert", "sad")
ORIENTATIONS = ("portrait", "landscape_left", "landscape_right")
PRIORITIES = ("low", "normal", "high")
DEFAULT_TTL_S = 12.0
MAX_TTL_S = 24 * 3600.0


class Client(Protocol):
    """The bit of aiohttp's WebSocketResponse we use (lets tests pass fakes)."""

    closed: bool

    async def send_str(self, data: str) -> None: ...


@dataclass
class Card:
    id: str
    source: str
    title: str
    body: str = ""
    priority: str = "normal"
    ttl_s: float = DEFAULT_TTL_S
    icon: str | None = None
    created: float = field(default_factory=time.monotonic)

    @property
    def expires_at(self) -> float:
        return self.created + self.ttl_s

    def remaining(self, now: float | None = None) -> float:
        return max(0.0, self.expires_at - (now if now is not None else time.monotonic()))

    def to_msg(self, remaining: bool = False) -> dict[str, Any]:
        msg: dict[str, Any] = {
            "type": "notify",
            "id": self.id,
            "source": self.source,
            "title": self.title,
            "body": self.body,
            "priority": self.priority,
            "ttl_s": round(self.remaining(), 2) if remaining else self.ttl_s,
        }
        if self.icon:
            msg["icon"] = self.icon
        return msg


CardListener = Callable[[Card, str], Awaitable[None] | None]


class HubState:
    def __init__(self) -> None:
        self.expression: str = "sleeping"
        self.look: dict[str, float] | None = None
        self.orientation: str = "portrait"
        self.sleeping: bool = True
        self.status_text: str | None = None
        self.cards: dict[str, Card] = {}
        self.clients: set[Client] = set()
        self._expiry_tasks: dict[str, asyncio.Task] = {}
        # called with (card, reason) after a card is removed; reason = "expired" | "dismissed"
        self.card_removed_listeners: list[CardListener] = []

    # -- clients / sending --------------------------------------------------
    async def send(self, client: Client, msg: dict[str, Any]) -> bool:
        if client.closed:
            self.clients.discard(client)
            return False
        try:
            await client.send_str(json.dumps(msg))
            return True
        except Exception as exc:  # noqa: BLE001 - a dead socket must not break the hub
            log.info("drop client after send error: %r", exc)
            self.clients.discard(client)
            return False

    async def broadcast(self, msg: dict[str, Any]) -> int:
        """Send to every connected client; returns how many got it."""
        clients = list(self.clients)
        if not clients:
            return 0
        results = await asyncio.gather(*(self.send(c, msg) for c in clients))
        return sum(results)

    def sync_messages(self) -> list[dict[str, Any]]:
        """What a new client gets after `hello`: face, orientation, state, active cards
        (oldest first so the newest ends up on top)."""
        msgs: list[dict[str, Any]] = [self.face_msg(), self.orientation_msg(), self.state_msg()]
        for card in sorted(self.cards.values(), key=lambda c: c.created):
            if card.remaining() > 0:
                msgs.append(card.to_msg(remaining=True))
        return msgs

    async def sync(self, client: Client) -> None:
        for msg in self.sync_messages():
            if not await self.send(client, msg):
                return

    # -- face / orientation / state ----------------------------------------
    def face_msg(self) -> dict[str, Any]:
        msg: dict[str, Any] = {"type": "face", "expression": self.expression}
        if self.look is not None:
            msg["look"] = self.look
        return msg

    def orientation_msg(self) -> dict[str, Any]:
        return {"type": "orientation", "value": self.orientation}

    def state_msg(self) -> dict[str, Any]:
        msg: dict[str, Any] = {"type": "state", "sleeping": self.sleeping}
        if self.status_text:
            msg["text"] = self.status_text
        return msg

    async def set_face(self, expression: str, look: dict[str, float] | None = None) -> None:
        if expression not in EXPRESSIONS:
            raise ValueError(f"expression must be one of {EXPRESSIONS}")
        self.expression = expression
        self.look = look
        await self.broadcast(self.face_msg())

    async def set_orientation(self, value: str) -> None:
        if value not in ORIENTATIONS:
            raise ValueError(f"orientation must be one of {ORIENTATIONS}")
        self.orientation = value
        await self.broadcast(self.orientation_msg())

    async def set_sleeping(self, sleeping: bool, text: str | None = None) -> None:
        self.sleeping = sleeping
        self.status_text = text
        await self.broadcast(self.state_msg())

    # -- cards ---------------------------------------------------------------
    async def add_card(
        self,
        source: str,
        title: str,
        body: str = "",
        priority: str = "normal",
        ttl_s: float = DEFAULT_TTL_S,
        icon: str | None = None,
        card_id: str | None = None,
    ) -> Card:
        card = Card(
            id=card_id or uuid.uuid4().hex[:12],
            source=source, title=title, body=body,
            priority=priority, ttl_s=float(ttl_s), icon=icon,
        )
        self.cards[card.id] = card
        self._expiry_tasks[card.id] = asyncio.create_task(self._expire_later(card))
        await self.broadcast(card.to_msg())
        return card

    async def _expire_later(self, card: Card) -> None:
        try:
            await asyncio.sleep(card.ttl_s)
        except asyncio.CancelledError:
            return
        self._expiry_tasks.pop(card.id, None)
        await self._remove(card.id, "expired")

    async def dismiss(self, card_id: str) -> bool:
        task = self._expiry_tasks.pop(card_id, None)
        if task and task is not asyncio.current_task():
            task.cancel()
        return await self._remove(card_id, "dismissed")

    async def _remove(self, card_id: str, reason: str) -> bool:
        card = self.cards.pop(card_id, None)
        if card is None:
            return False
        await self.broadcast({"type": "dismiss", "id": card_id})
        for listener in list(self.card_removed_listeners):
            try:
                res = listener(card, reason)
                if asyncio.iscoroutine(res):
                    await res
            except Exception:  # noqa: BLE001
                log.exception("card listener failed")
        return True

    async def close(self) -> None:
        for task in self._expiry_tasks.values():
            task.cancel()
        self._expiry_tasks.clear()
