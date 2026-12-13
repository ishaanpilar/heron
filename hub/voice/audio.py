"""Mac audio: mic frames in, PCM out with mouth levels, and the VAD segmenter that cuts utterances.

Mic: 16 kHz mono int16, 30 ms frames (what webrtcvad wants).
Speaker: 24 kHz mono int16 (what OpenAI TTS `pcm` returns; SayTTS converts to the same).
sounddevice is imported lazily so tests and dry runs don't need an audio device.
"""

from __future__ import annotations

import asyncio
import io
import logging
import math
import struct
import wave
from collections import deque
from typing import AsyncIterator, Awaitable, Callable

log = logging.getLogger("hub.voice.audio")

MIC_RATE = 16000
FRAME_MS = 30
FRAME_BYTES = MIC_RATE * FRAME_MS // 1000 * 2       # 960
TTS_RATE = 24000
LEVEL_SLICE_BYTES = TTS_RATE * 40 // 1000 * 2       # 40 ms of speaker audio per mouth level


def pcm_to_wav(pcm: bytes, rate: int = MIC_RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm)
    return buf.getvalue()


def rms_level(pcm: bytes) -> float:
    """0..1 mouth openness from a slice of int16 PCM (speech peaks around -12 dBFS -> ~1)."""
    n = len(pcm) // 2
    if n == 0:
        return 0.0
    samples = struct.unpack(f"<{n}h", pcm[: n * 2])
    rms = math.sqrt(sum(s * s for s in samples) / n) / 32768.0
    if rms < 0.004:
        return 0.0
    db = 20 * math.log10(rms)                         # ~-48 (quiet) .. -12 (loud)
    return max(0.0, min(1.0, (db + 48) / 36))


# ---------------------------------------------------------------------------------------
class Segmenter:
    """Cuts a stream of 30 ms frames into utterances.

    Starts when 6 of the last 10 frames are speech (keeps 300 ms of pre-roll so the first syllable
    isn't clipped); ends after `end_silence_s` of non-speech or at `max_s`.
    `is_speech(frame) -> bool` is webrtcvad by default; tests pass their own.
    """

    def __init__(self, is_speech: Callable[[bytes], bool] | None = None, end_silence_s: float = 0.8,
                 max_s: float = 20.0, aggressiveness: int = 2):
        if is_speech is None:
            import webrtcvad
            vad = webrtcvad.Vad(aggressiveness)
            is_speech = lambda f: vad.is_speech(f, MIC_RATE)  # noqa: E731
        self.is_speech = is_speech
        self.end_frames = max(1, int(end_silence_s * 1000 / FRAME_MS))
        self.max_frames = int(max_s * 1000 / FRAME_MS)
        self.reset()

    def reset(self) -> None:
        self._ring: deque[tuple[bytes, bool]] = deque(maxlen=10)
        self._active = False
        self._frames: list[bytes] = []
        self._silence = 0

    @property
    def active(self) -> bool:
        return self._active

    def feed(self, frame: bytes) -> bytes | None:
        """Returns a finished utterance (raw PCM) or None."""
        speech = self.is_speech(frame)
        if not self._active:
            self._ring.append((frame, speech))
            if sum(s for _, s in self._ring) >= 6:
                self._active = True
                self._frames = [f for f, _ in self._ring]
                self._silence = 0
            return None
        self._frames.append(frame)
        self._silence = 0 if speech else self._silence + 1
        if self._silence >= self.end_frames or len(self._frames) >= self.max_frames:
            pcm = b"".join(self._frames[: len(self._frames) - self._silence + 3])  # keep a little tail
            self.reset()
            return pcm
        return None


# ---------------------------------------------------------------------------------------
class Mic:
    """Pushes 30 ms frames from the Mac mic into an asyncio queue. `muted` drops frames (half-duplex)."""

    def __init__(self, device: str | None = None):
        self.device = int(device) if device and device.isdigit() else device
        self.queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=400)
        self.muted = False
        self._stream = None

    def start(self, loop: asyncio.AbstractEventLoop) -> None:
        import sounddevice as sd

        def callback(indata, frames, time_info, status):  # audio thread
            if status:
                log.debug("mic status %s", status)
            if self.muted:
                return
            data = bytes(indata)
            loop.call_soon_threadsafe(self._put, data)

        self._stream = sd.RawInputStream(samplerate=MIC_RATE, channels=1, dtype="int16",
                                         blocksize=FRAME_BYTES // 2, device=self.device, callback=callback)
        self._stream.start()
        log.info("mic open: %s", self._stream.device)

    def _put(self, data: bytes) -> None:
        if self.queue.full():
            self.queue.get_nowait()
        self.queue.put_nowait(data)

    def flush(self) -> None:
        while not self.queue.empty():
            self.queue.get_nowait()

    def stop(self) -> None:
        if self._stream:
            self._stream.stop()
            self._stream.close()
            self._stream = None


class Speaker:
    """Plays 24 kHz int16 PCM chunks on the Mac speakers, reporting a mouth level per 40 ms slice."""

    def __init__(self, device: str | None = None):
        self.device = int(device) if device and device.isdigit() else device
        self._stream = None
        self.stopped = False

    def _ensure(self):
        if self._stream is None:
            import sounddevice as sd
            self._stream = sd.RawOutputStream(samplerate=TTS_RATE, channels=1, dtype="int16",
                                              device=self.device, latency="low")
            self._stream.start()
        return self._stream

    async def play(self, chunks: AsyncIterator[bytes],
                   on_level: Callable[[float], Awaitable[None]] | None = None) -> None:
        stream = self._ensure()
        carry = b""
        async for chunk in chunks:
            if self.stopped:
                return
            data = carry + chunk
            cut = len(data) - len(data) % LEVEL_SLICE_BYTES
            carry = data[cut:]
            for i in range(0, cut, LEVEL_SLICE_BYTES):
                if self.stopped:
                    return
                piece = data[i:i + LEVEL_SLICE_BYTES]
                if on_level:
                    await on_level(rms_level(piece))
                await asyncio.to_thread(stream.write, piece)   # blocks ~40 ms: paces the levels
        if carry and not self.stopped:
            await asyncio.to_thread(stream.write, carry)
        if on_level:
            await on_level(0.0)

    def close(self) -> None:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None
