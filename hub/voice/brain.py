"""The brain: Claude, streaming, with tools for the face and the arm.

`Brain.reply(text)` is an async generator of speakable sentences. Text is cut into sentences as it streams,
so TTS can start on the first one while Claude is still writing. Tool calls run through `body.act()`
(hub/voice/session.py -> hub/behaviour.py), never straight to MotionController.

Model: claude-opus-5-5 at effort "low" (chat). BRAIN_MODEL / BRAIN_EFFORT in .env change it.
Server-side refusal fallbacks are on (`fallbacks="default"`).
The conversation is kept until CONVO_RESET_S of silence, then starts fresh. History is never trimmed or
edited in place, because Opus 5.5 checks that replayed thinking matches the conversation.
"""

from __future__ import annotations

import json
import logging
import re
import time
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable, Protocol

log = logging.getLogger("hub.voice.brain")

PERSONA = Path(__file__).with_name("persona.md")
MAX_TOOL_ROUNDS = 6
MAX_MESSAGES = 80  # a very long chat starts fresh rather than being trimmed

EXPRESSIONS = ["neutral", "happy", "thinking", "listening", "surprised", "alert", "sad"]
GESTURES = ["nod", "shake", "tilt_curious", "attention"]
ORIENTATIONS = ["portrait", "landscape_left", "landscape_right"]
LOOKS = ["center", "left", "right", "up", "down"]


def _tool(name: str, description: str, props: dict, required: list[str]) -> dict:
    return {"name": name, "description": description, "strict": True, "eager_input_streaming": True,
            "input_schema": {"type": "object", "properties": props, "required": required,
                             "additionalProperties": False}}


TOOLS = [
    _tool("set_face", "Change the facial expression shown on your screen.",
          {"expression": {"type": "string", "enum": EXPRESSIONS}}, ["expression"]),
    _tool("gesture", "Move your arm in a small expressive gesture. Slow: about a second or two.",
          {"name": {"type": "string", "enum": GESTURES}}, ["name"]),
    _tool("set_orientation", "Rotate the phone (your head). landscape_left = top edge to Ishaan's left.",
          {"value": {"type": "string", "enum": ORIENTATIONS}}, ["value"]),
    _tool("look", "Turn to look in a direction, or back to Ishaan with center.",
          {"direction": {"type": "string", "enum": LOOKS}}, ["direction"]),
    _tool("go_to_sleep", "Fold the arm into its resting pose and show a sleeping face.", {}, []),
    _tool("show_card", "Show a short note on your screen for a while.",
          {"title": {"type": "string", "description": "a few words"},
           "body": {"type": "string", "description": "one or two short lines"}}, ["title", "body"]),
]
TOOL_ENUMS = {"set_face": ("expression", EXPRESSIONS), "gesture": ("name", GESTURES),
              "set_orientation": ("value", ORIENTATIONS), "look": ("direction", LOOKS)}


def validate_tool_input(name: str, args: Any) -> str | None:
    """Our own check: eager input streaming skips server-side validation. Returns an error or None."""
    if not isinstance(args, dict):
        return "input must be an object"
    if name in TOOL_ENUMS:
        key, allowed = TOOL_ENUMS[name]
        if args.get(key) not in allowed:
            return f"{key} must be one of {allowed}"
    elif name == "show_card":
        if not isinstance(args.get("title"), str) or not isinstance(args.get("body"), str):
            return "title and body must be strings"
    elif name != "go_to_sleep":
        return f"unknown tool {name}"
    return None


class Body(Protocol):
    async def act(self, name: str, args: dict) -> str: ...


# ---------------------------------------------------------------------------------------
_SENTENCE_END = re.compile(r"([.!?…]+[\"')\]]*)(\s+)")


class SentenceSplitter:
    """Feed streamed text; get back whole sentences. Short bits are joined to the next sentence so TTS
    doesn't get a lone "Oh!" with a pause after it (except the very first, which goes out fast)."""

    def __init__(self, min_chars: int = 25):
        self.buf = ""
        self.min_chars = min_chars
        self.emitted = 0

    def feed(self, text: str) -> list[str]:
        self.buf += text
        out = []
        start = 0
        for m in _SENTENCE_END.finditer(self.buf):
            cand = self.buf[start:m.end(1)].strip()
            if len(cand) >= self.min_chars or (self.emitted == 0 and len(cand) >= 2):
                out.append(cand)
                self.emitted += 1
                start = m.end()
        self.buf = self.buf[start:]
        return [clean_for_speech(s) for s in out if clean_for_speech(s)]

    def flush(self) -> list[str]:
        rest, self.buf = clean_for_speech(self.buf), ""
        return [rest] if rest else []


def clean_for_speech(text: str) -> str:
    text = re.sub(r"[*_`#>]+", "", text)              # markdown that slipped through
    text = re.sub(r"https?://\S+", "a link", text)
    return " ".join(text.split())


# ---------------------------------------------------------------------------------------
class Brain:
    def __init__(self, body: Body, model: str = "claude-opus-5-5", effort: str = "low",
                 name: str = "Juno", client: Any = None, convo_reset_s: float = 600.0,
                 context: Callable[[], str] | None = None):
        self._client = client  # created on first use, so the hub starts without a key
        self.body = body
        self.model = model
        self.effort = effort
        self.system = PERSONA.read_text(encoding="utf-8").replace("{name}", name)
        self.convo_reset_s = convo_reset_s
        self.context = context or (lambda: "")
        self.messages: list[dict] = []
        self._last = 0.0

    @property
    def client(self):
        if self._client is None:
            from anthropic import AsyncAnthropic
            self._client = AsyncAnthropic()  # ANTHROPIC_API_KEY from .env (or an `ant auth login` profile)
        return self._client

    def reset(self) -> None:
        self.messages = []

    def _user_turn(self, text: str) -> dict:
        ctx = time.strftime("%A %d %B %Y, %H:%M")
        extra = self.context()
        return {"role": "user", "content": f"[{ctx}{'; ' + extra if extra else ''}]\n{text}"}

    async def reply(self, text: str) -> AsyncIterator[str]:
        now = time.monotonic()
        stale = self._last and now - self._last > self.convo_reset_s
        if self.messages and (stale or len(self.messages) > MAX_MESSAGES):
            log.info("starting a fresh conversation")
            self.reset()
        self._last = now
        mark = len(self.messages)
        self.messages.append(self._user_turn(text))
        done = False
        try:
            async for sentence in self._turn():
                yield sentence
            done = True
        finally:
            if not done:
                # Interrupted (a tap, a new request) or failed: drop the whole unfinished turn, so no
                # tool_use is left without its tool_result. What's left is a prefix that was valid before.
                del self.messages[mark:]

    async def _turn(self) -> AsyncIterator[str]:
        for _round in range(MAX_TOOL_ROUNDS):
            splitter = SentenceSplitter()
            async with self.client.beta.messages.stream(
                model=self.model,
                max_tokens=16000,
                system=self.system,
                tools=TOOLS,
                messages=self.messages,
                output_config={"effort": self.effort},
                cache_control={"type": "ephemeral"},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            ) as stream:
                async for event in stream:
                    if event.type == "text":
                        for s in splitter.feed(event.text):
                            yield s
                message = await stream.get_final_message()
            for s in splitter.flush():
                yield s
            self.messages.append({"role": "assistant", "content": message.content})

            if message.stop_reason == "refusal":
                log.warning("brain refused (%s)", getattr(message, "stop_details", None))
                yield "Hmm, I'd rather not go there. Ask me something else?"
                return
            if message.stop_reason == "pause_turn":
                continue
            tool_uses = [b for b in message.content if b.type == "tool_use"]
            if not tool_uses:
                return
            if message.stop_reason == "max_tokens":
                log.warning("brain hit max_tokens inside a tool call; not running it")
                return
            results = []
            for block in tool_uses:
                args = block.input
                err = validate_tool_input(block.name, args)
                if err:
                    results.append({"type": "tool_result", "tool_use_id": block.id, "content": err,
                                    "is_error": True})
                    continue
                try:
                    out = await self.body.act(block.name, args)
                    results.append({"type": "tool_result", "tool_use_id": block.id, "content": out})
                except Exception as exc:  # noqa: BLE001 - report it to the model, keep talking
                    log.exception("tool %s failed", block.name)
                    results.append({"type": "tool_result", "tool_use_id": block.id,
                                    "content": f"failed: {exc}", "is_error": True})
                log.info("tool %s %s -> %s", block.name, json.dumps(args), results[-1]["content"])
            self.messages.append({"role": "user", "content": results})
        log.warning("brain: too many tool rounds, stopping")
