"""Settings: .env loading (no extra dependency) and the hub's config object."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_dotenv(path: Path | None = None, override: bool = False) -> dict[str, str]:
    """Read KEY=VALUE lines from .env into os.environ (existing env wins unless override).

    Handles comments, blank lines, `export KEY=...` and single/double-quoted values.
    Returns what it read.
    """
    path = path or ROOT / ".env"
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, _, val = line.partition("=")
        key, val = key.strip(), val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        elif " #" in val:  # inline comment on an unquoted value
            val = val.split(" #", 1)[0].rstrip()
        values[key] = val
        if override or key not in os.environ:
            os.environ[key] = val
    return values


def _float_env(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


@dataclass
class HubConfig:
    token: str
    idle_sleep_s: float = 600.0
    fault_poll_s: float = 1.0
    happy_hold_s: float = 3.0
    face_dir: Path = field(default_factory=lambda: ROOT / "face")
    certs_dir: Path = field(default_factory=lambda: ROOT / "certs")
    token_generated: bool = False

    @classmethod
    def from_env(cls) -> "HubConfig":
        load_dotenv()
        token = os.environ.get("HUB_TOKEN", "").strip()
        generated = False
        if not token:
            token = secrets.token_urlsafe(18)
            generated = True
        return cls(
            token=token,
            idle_sleep_s=_float_env("IDLE_SLEEP_S", 600.0),
            fault_poll_s=_float_env("FAULT_POLL_S", 1.0),
            token_generated=generated,
        )
