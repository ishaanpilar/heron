"""Wake word: a local whisper.cpp pass over each utterance heard while idle, then a fuzzy name match.

Local, so nothing leaves the Mac until the name is heard. whisper.cpp `base` on Apple silicon takes a
fraction of a second for a short clip. Any name works: change BOT_NAME in .env.
"""

from __future__ import annotations

import asyncio
import difflib
import logging
import re
import tempfile
from pathlib import Path

from .audio import pcm_to_wav

log = logging.getLogger("hub.voice.wake")

_WORD = re.compile(r"[a-z0-9']+")


def _words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def match_wake(text: str, names: list[str], cutoff: float = 0.8) -> tuple[bool, str]:
    """Is one of `names` in `text`? Returns (heard, what was said after it).

    Whisper often hears a made-up name as something close ("Juno" -> "June oh", "Junot"), so words
    are compared fuzzily, and a name may match across two words. Real words that are merely near
    ("June") stay under the cutoff.
    """
    words = _words(text)
    for i, w in enumerate(words):
        for name in names:
            target = name.replace(" ", "")
            cands = [(w, 1)] + ([(w + words[i + 1], 2)] if i + 1 < len(words) else [])
            score, used = max((difflib.SequenceMatcher(None, c, target).ratio(), n) for c, n in cands)
            if score >= cutoff:
                rest = _after_words(text, i + used) if len(words) > i + used else ""
                return True, rest.strip(" ,.!?")
    return False, ""


def _after_words(text: str, n: int) -> str:
    """The original text after its first n words."""
    count = 0
    for m in re.finditer(r"[A-Za-z0-9']+", text):
        count += 1
        if count == n:
            return text[m.end():]
    return ""


class LocalWhisper:
    def __init__(self, cli: str, model: Path):
        self.cli = cli
        self.model = Path(model)

    def available(self) -> bool:
        import shutil
        return bool(shutil.which(self.cli)) and self.model.is_file()

    async def transcribe(self, pcm16k: bytes) -> str:
        with tempfile.NamedTemporaryFile(suffix=".wav") as f:
            f.write(pcm_to_wav(pcm16k))
            f.flush()
            proc = await asyncio.create_subprocess_exec(
                self.cli, "-m", str(self.model), "-f", f.name, "-l", "en", "-nt", "-np", "-t", "4",
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            out, _ = await proc.communicate()
        text = " ".join(out.decode(errors="ignore").split())
        # whisper's non-speech tags: [BLANK_AUDIO], (music), *laughs* ...
        text = re.sub(r"\[[^\]]*\]|\([^)]*\)|\*[^*]*\*", "", text).strip()
        log.debug("local whisper: %r", text)
        return text
