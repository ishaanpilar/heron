"""Cloud speech (OpenAI): speech-to-text and text-to-speech. Plus the Mac's own `say` as a no-key TTS.

Ishaan's choice (2026-12-13): OpenAI for STT/TTS, Claude for the brain (hub/voice/brain.py).
- STT: `gpt-transcribe` (gpt-4o-transcribe / whisper-1 are announced to shut down 2027-02-26).
- TTS: `gpt-4o-mini-tts`, announced to shut down 2027-01-06. OpenAI's named replacement is a realtime
  model (gpt-realtime-2.1-mini), a different API. Until that is built, TTS_BACKEND=say keeps it talking.
Both return/accept the formats in audio.py: 16 kHz PCM in, 24 kHz PCM out.
"""

from __future__ import annotations

import asyncio
import logging
import os
import tempfile
from typing import AsyncIterator

from .audio import TTS_RATE, pcm_to_wav

log = logging.getLogger("hub.voice.speech")


def _openai():
    from openai import AsyncOpenAI
    return AsyncOpenAI()  # OPENAI_API_KEY from .env; raises if it's missing


class OpenAISTT:
    def __init__(self, model: str = "gpt-transcribe", prompt: str = "", client=None):
        self._client = client  # created on first use, so the hub starts without a key
        self.model = model
        self.prompt = prompt  # spelling hints, e.g. the bot's name

    @property
    def client(self):
        if self._client is None:
            self._client = _openai()
        return self._client

    async def transcribe(self, pcm16k: bytes) -> str:
        kwargs = {"prompt": self.prompt} if self.prompt else {}
        result = await self.client.audio.transcriptions.create(
            model=self.model, file=("speech.wav", pcm_to_wav(pcm16k), "audio/wav"), **kwargs)
        return (getattr(result, "text", None) or "").strip()


class OpenAITTS:
    def __init__(self, model: str, voice: str, instructions: str = "", client=None):
        self._client = client
        self.model, self.voice, self.instructions = model, voice, instructions

    @property
    def client(self):
        if self._client is None:
            self._client = _openai()
        return self._client

    async def synth(self, text: str) -> AsyncIterator[bytes]:
        """24 kHz mono int16 PCM, streamed as it is generated."""
        kwargs = {"instructions": self.instructions} if self.instructions else {}
        async with self.client.audio.speech.with_streaming_response.create(
                model=self.model, voice=self.voice, input=text, response_format="pcm", **kwargs) as resp:
            async for chunk in resp.iter_bytes(4800):
                yield chunk


class SayTTS:
    """macOS `say`, converted with ffmpeg to the same 24 kHz PCM. Offline, free, robotic."""

    def __init__(self, voice: str = ""):
        self.voice = voice

    async def synth(self, text: str) -> AsyncIterator[bytes]:
        with tempfile.TemporaryDirectory() as d:
            aiff = os.path.join(d, "s.aiff")
            args = ["say", "-o", aiff] + (["-v", self.voice] if self.voice else []) + ["--", text]
            proc = await asyncio.create_subprocess_exec(*args)
            await proc.wait()
            proc = await asyncio.create_subprocess_exec(
                "ffmpeg", "-loglevel", "error", "-i", aiff, "-f", "s16le", "-ac", "1", "-ar", str(TTS_RATE), "-",
                stdout=asyncio.subprocess.PIPE)
            out, _ = await proc.communicate()
        for i in range(0, len(out), 4800):
            yield out[i:i + 4800]


def make_tts(cfg):
    if cfg.tts_backend == "say" or not os.environ.get("OPENAI_API_KEY"):
        if cfg.tts_backend != "say":
            log.warning("OPENAI_API_KEY not set: using the Mac's `say` voice")
        return SayTTS(cfg.say_voice)
    return OpenAITTS(cfg.tts_model, cfg.tts_voice, cfg.tts_instructions)
