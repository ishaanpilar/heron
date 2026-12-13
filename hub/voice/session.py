"""VoiceSession: mic → wake word / listening → brain → voice, and the face kept in step.

States (docs/PROTOCOL.md "Proposed: voice"):
  idle       waiting for the wake word (local whisper.cpp; nothing leaves the Mac)
  listening  the next utterance goes to cloud STT; opened by the wake word, a tap, or after a reply
  thinking   Claude is working
  speaking   playing the reply; the mic is ignored (half-duplex: the Mac would hear itself)

Everything is injectable (mic, segmenter, stt, tts, speaker, brain, wake) so tests run with fakes.
The behaviour object provides `voice_state(state)`, `mouth(level)` and `body_act(name, args)`.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

from .wake import match_wake

log = logging.getLogger("hub.voice")

UNMUTE_DELAY_S = 0.3
ACKS = ["Yes?", "Mm-hm?", "I'm listening!", "What's up?"]


class _BodyAdapter:
    def __init__(self, behaviour):
        self.behaviour = behaviour

    async def act(self, name: str, args: dict) -> str:
        return await self.behaviour.body_act(name, args)


class VoiceSession:
    def __init__(self, behaviour: Any, *, brain, stt, tts, speaker, mic=None, segmenter=None,
                 wake=None, wake_words: list[str], follow_up_s: float = 8.0, fallback_tts=None):
        self.behaviour = behaviour
        self.brain, self.stt, self.tts, self.speaker = brain, stt, tts, speaker
        self.mic, self.segmenter, self.wake = mic, segmenter, wake
        self.wake_words = wake_words
        self.follow_up_s = follow_up_s
        self.fallback_tts = fallback_tts
        self.state = "idle"
        self.listen_until = 0.0
        self._task: asyncio.Task | None = None
        self._turn: asyncio.Task | None = None
        self._ack_i = 0

    # -- lifecycle ---------------------------------------------------------------------
    async def start(self) -> None:
        if self.mic is not None:
            self.mic.start(asyncio.get_running_loop())
            self._task = asyncio.create_task(self._listen_loop())
        log.info("voice on: say %r, or tap the face", self.wake_words[0])

    async def stop(self) -> None:
        for t in (self._task, self._turn):
            if t:
                t.cancel()
        if self.mic is not None:
            self.mic.stop()
        self.speaker.close()

    # -- state -------------------------------------------------------------------------
    async def _set(self, state: str) -> None:
        if state != self.state:
            log.info("voice: %s -> %s", self.state, state)
        self.state = state
        if self.mic is not None:
            if state == "speaking":
                self.mic.muted = True
            elif self.mic.muted:
                # Unmute 300 ms after the last sound, so the room's echo of our own voice isn't heard.
                asyncio.get_running_loop().call_later(UNMUTE_DELAY_S, self._unmute)
        await self.behaviour.voice_state(state)

    def _unmute(self) -> None:
        if self.state != "speaking" and self.mic is not None:
            self.mic.flush()
            self.segmenter and self.segmenter.reset()
            self.mic.muted = False

    async def open_listening(self, seconds: float | None = None) -> None:
        self.listen_until = time.monotonic() + (seconds or self.follow_up_s)
        await self._set("listening")

    @property
    def busy(self) -> bool:
        return self._turn is not None and not self._turn.done()

    # -- inputs ------------------------------------------------------------------------
    async def on_tap(self) -> None:
        """Tap on the face: stop talking if talking, otherwise start listening."""
        if self.busy and self.state == "speaking":
            self.interrupt()
            return
        if not self.busy:
            await self.open_listening()

    def interrupt(self) -> None:
        self.speaker.stopped = True
        if self._turn:
            self._turn.cancel()

    async def on_text(self, text: str) -> None:
        """A request in text (POST /chat, or speech already transcribed). Runs one turn."""
        text = text.strip()
        if not text:
            return
        if self.busy:
            self.interrupt()
            try:
                await self._turn
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self._turn = asyncio.create_task(self._run_turn(text))

    async def on_utterance(self, pcm: bytes) -> None:
        """One utterance from the mic (16 kHz PCM)."""
        if self.busy:
            return
        now = time.monotonic()
        if self.state == "listening" and now > self.listen_until:
            await self._set("idle")
        if self.state == "listening":
            text = await self._stt(pcm)
            if text:
                await self.on_text(text)
            return
        if self.wake is None:
            return
        heard = await self.wake.transcribe(pcm)
        found, rest = match_wake(heard, self.wake_words)
        if not found:
            return
        log.info("wake word in %r", heard)
        await self.behaviour.on_wake_word()
        if len(rest.split()) >= 2:
            # the request came with the name: get an accurate transcript of the whole utterance
            text = await self._stt(pcm) or rest
            await self.on_text(text)
        else:
            await self._say(ACKS[self._ack_i % len(ACKS)])
            self._ack_i += 1
            await self.open_listening()

    async def _stt(self, pcm: bytes) -> str:
        await self._set("thinking")
        try:
            text = await self.stt.transcribe(pcm)
        except Exception:  # noqa: BLE001
            log.exception("speech-to-text failed")
            text = ""
        log.info("heard: %r", text)
        if not text:
            await self.open_listening()
        return text

    # -- a turn --------------------------------------------------------------------------
    async def _run_turn(self, text: str) -> None:
        self.speaker.stopped = False
        await self._set("thinking")
        sentences: asyncio.Queue[str | None] = asyncio.Queue()

        async def produce():
            try:
                async for s in self.brain.reply(text):
                    await sentences.put(s)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("brain failed")
                # Brain.reply already dropped the unfinished turn from its history
                await sentences.put("Oops, my brain just glitched. Can you say that again?")
            finally:
                await sentences.put(None)

        producer = asyncio.create_task(produce())
        try:
            while (s := await sentences.get()) is not None:
                await self._say(s)
        except asyncio.CancelledError:
            producer.cancel()
            self.speaker.stopped = False
            await self.behaviour.mouth(0.0)
            await self._after_turn()
            raise
        await producer
        await self._after_turn()

    async def _after_turn(self) -> None:
        # "Goodnight" → go_to_sleep: stay asleep (no follow-up window, which would show "listening").
        if self.behaviour.state.sleeping:
            await self._set("idle")
        else:
            await self.open_listening()

    async def _say(self, sentence: str) -> None:
        log.info("say: %s", sentence)
        await self._set("speaking")
        try:
            await self.speaker.play(self.tts.synth(sentence), on_level=self.behaviour.mouth)
            return
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            if self.fallback_tts is None or self.tts is self.fallback_tts:
                log.exception("text-to-speech failed")
                return
            # e.g. OpenAI's gpt-4o-mini-tts after its 2027-01-06 shutdown: keep talking with `say`
            log.exception("text-to-speech failed: switching to the fallback voice for this run")
            self.tts = self.fallback_tts
        try:
            await self.speaker.play(self.tts.synth(sentence), on_level=self.behaviour.mouth)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("fallback text-to-speech failed too")

    # -- mic loop ------------------------------------------------------------------------
    async def _listen_loop(self) -> None:
        while True:
            frame = await self.mic.queue.get()
            if self.state == "listening" and time.monotonic() > self.listen_until and not self.segmenter.active:
                await self._set("idle")
            pcm = self.segmenter.feed(frame)
            if pcm is not None:
                try:
                    await self.on_utterance(pcm)
                except Exception:  # noqa: BLE001
                    log.exception("utterance handling failed")


def build_session(behaviour, cfg, *, with_mic: bool = True) -> VoiceSession:
    """The real thing: Mac mic + speakers, local wake word, OpenAI speech, Claude brain."""
    from .audio import Mic, Segmenter, Speaker
    from .brain import Brain
    from .speech import OpenAISTT, SayTTS, make_tts
    from .wake import LocalWhisper

    wake = LocalWhisper(cfg.whisper_cli, cfg.whisper_model)
    if with_mic and not wake.available():
        log.warning("whisper.cpp or its model is missing (%s): the wake word is off, tap the face to talk",
                    cfg.whisper_model)
        wake = None
    brain = Brain(_BodyAdapter(behaviour), model=cfg.brain_model, effort=cfg.brain_effort,
                  name=cfg.bot_name, convo_reset_s=cfg.convo_reset_s, context=behaviour.voice_context)
    return VoiceSession(
        behaviour,
        brain=brain,
        stt=OpenAISTT(cfg.stt_model, prompt=f"{cfg.bot_name}."),
        tts=make_tts(cfg),
        speaker=Speaker(cfg.output_device),
        mic=Mic(cfg.input_device) if with_mic else None,
        segmenter=Segmenter(end_silence_s=cfg.end_silence_s, max_s=cfg.max_utterance_s,
                            aggressiveness=cfg.vad_aggressiveness) if with_mic else None,
        wake=wake,
        wake_words=cfg.wake_words,
        follow_up_s=cfg.follow_up_s,
        fallback_tts=SayTTS(cfg.say_voice),
    )
