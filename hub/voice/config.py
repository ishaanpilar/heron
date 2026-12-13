"""Voice settings, from .env (hub.config.load_dotenv has already run). See .env.example."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str) -> str:
    return os.environ.get(name, "").strip() or default


def _float(name: str, default: float) -> float:
    try:
        return float(_env(name, str(default)))
    except ValueError:
        return default


@dataclass
class VoiceConfig:
    bot_name: str = "Juno"
    extra_wake_words: list[str] = field(default_factory=list)
    # Brain (Claude). Opus 5.5 at low effort; set BRAIN_MODEL=claude-haiku-5-5 for lower latency/cost.
    brain_model: str = "claude-opus-5-5"
    brain_effort: str = "low"
    # OpenAI speech. gpt-4o-mini-tts is announced to shut down 2027-01-06 (replacement is realtime-only);
    # TTS_BACKEND=say switches to the Mac's own voice with no key at all.
    stt_model: str = "gpt-transcribe"
    tts_backend: str = "openai"            # openai | say
    tts_model: str = "gpt-4o-mini-tts"
    tts_voice: str = "coral"
    tts_instructions: str = ("Bright, playful and warm, like a cheeky little robot sidekick. "
                             "Quick pace, expressive, smiling while talking.")
    say_voice: str = ""                     # macOS `say -v` voice; empty = system default
    # Local wake-word check (whisper.cpp)
    whisper_cli: str = "whisper-cli"
    whisper_model: Path = field(default_factory=lambda: Path.home() / ".cache/whisper-cpp/ggml-base.bin")
    # Audio
    input_device: str | None = None         # sounddevice name/index; None = system default mic
    output_device: str | None = None
    vad_aggressiveness: int = 2             # webrtcvad 0..3
    end_silence_s: float = 0.8              # a pause this long ends an utterance
    max_utterance_s: float = 20.0
    follow_up_s: float = 8.0                # listen without the wake word after a reply / tap
    convo_reset_s: float = 600.0            # forget the conversation after this long without talk

    @property
    def wake_words(self) -> list[str]:
        return [self.bot_name.lower(), *[w.lower() for w in self.extra_wake_words]]

    @classmethod
    def from_env(cls) -> "VoiceConfig":
        extra = [w.strip() for w in _env("WAKE_WORDS", "").split(",") if w.strip()]
        return cls(
            bot_name=_env("BOT_NAME", "Juno"),
            extra_wake_words=extra,
            brain_model=_env("BRAIN_MODEL", "claude-opus-5-5"),
            brain_effort=_env("BRAIN_EFFORT", "low"),
            stt_model=_env("STT_MODEL", "gpt-transcribe"),
            tts_backend=_env("TTS_BACKEND", "openai"),
            tts_model=_env("TTS_MODEL", "gpt-4o-mini-tts"),
            tts_voice=_env("TTS_VOICE", "coral"),
            tts_instructions=_env("TTS_INSTRUCTIONS", cls.tts_instructions),
            say_voice=_env("SAY_VOICE", ""),
            whisper_cli=_env("WHISPER_CLI", "whisper-cli"),
            whisper_model=Path(_env("WHISPER_MODEL", str(Path.home() / ".cache/whisper-cpp/ggml-base.bin"))),
            input_device=_env("MIC_DEVICE", "") or None,
            output_device=_env("SPEAKER_DEVICE", "") or None,
            end_silence_s=_float("END_SILENCE_S", 0.8),
            follow_up_s=_float("FOLLOW_UP_S", 8.0),
            convo_reset_s=_float("CONVO_RESET_S", 600.0),
        )
