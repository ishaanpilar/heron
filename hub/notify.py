"""Send a notification to the hub.

    python -m hub.notify "title" "body" --source test --priority high [--ttl 20] [--icon 📅]
                         [--gesture none] [--url https://localhost:8443]

Token: HUB_TOKEN from the environment or .env. URL: --url, else HUB_URL, else
https://localhost:8443 (falling back to http://localhost:8080 when the hub runs without
certs). Standard library only, so hooks can call it cheaply.
"""

from __future__ import annotations

import argparse
import json
import os
import ssl
import sys
import urllib.error
import urllib.request
from typing import Any

from .config import load_dotenv

DEFAULT_URLS = ("https://localhost:8443", "http://localhost:8080")


def _ssl_ctx() -> ssl.SSLContext:
    # Verification is off on purpose: the hub uses a local mkcert/self-signed certificate
    # that this Python's CA bundle doesn't know, and we only ever talk to our own Mac.
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def post(path: str, payload: dict[str, Any], url: str | None = None,
         token: str | None = None, timeout: float = 3.0) -> tuple[int, Any]:
    """POST JSON to the hub. Returns (status, parsed JSON or text). Raises URLError if
    no hub answers."""
    load_dotenv()
    token = token or os.environ.get("HUB_TOKEN", "")
    explicit = url or os.environ.get("HUB_URL")
    bases = [explicit] if explicit else list(DEFAULT_URLS)
    data = json.dumps(payload).encode()
    last_exc: Exception | None = None
    for base in bases:
        req = urllib.request.Request(
            base.rstrip("/") + path, data=data, method="POST",
            headers={"Content-Type": "application/json", "X-Hub-Token": token},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=_ssl_ctx()) as resp:
                raw = resp.read().decode() or "null"
                return resp.status, json.loads(raw)
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode()
            try:
                return exc.code, json.loads(raw)
            except json.JSONDecodeError:
                return exc.code, raw
        except (urllib.error.URLError, ConnectionError, TimeoutError, ssl.SSLError) as exc:
            last_exc = exc
            continue
    assert last_exc is not None
    raise last_exc


def notify(title: str, body: str = "", source: str = "cli", priority: str = "normal",
           ttl_s: float | None = None, icon: str | None = None, gesture: str | None = None,
           url: str | None = None) -> tuple[int, Any]:
    payload: dict[str, Any] = {"source": source, "title": title, "body": body, "priority": priority}
    if ttl_s is not None:
        payload["ttl_s"] = ttl_s
    if icon:
        payload["icon"] = icon
    if gesture:
        payload["gesture"] = gesture
    return post("/notify", payload, url=url)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m hub.notify", description="Send a card to the hub.")
    p.add_argument("title")
    p.add_argument("body", nargs="?", default="")
    p.add_argument("--source", default="cli")
    p.add_argument("--priority", choices=("low", "normal", "high"), default="normal")
    p.add_argument("--ttl", type=float, dest="ttl_s")
    p.add_argument("--icon")
    p.add_argument("--gesture", choices=("attention", "nod", "shake", "tilt_curious", "none"))
    p.add_argument("--url", help="hub base URL (default HUB_URL or https://localhost:8443)")
    a = p.parse_args(argv)
    try:
        status, reply = notify(a.title, a.body, a.source, a.priority, a.ttl_s, a.icon,
                               a.gesture, a.url)
    except Exception as exc:  # noqa: BLE001
        print(f"hub not reachable: {exc}", file=sys.stderr)
        return 2
    print(status, json.dumps(reply))
    return 0 if status == 202 else 1


if __name__ == "__main__":
    sys.exit(main())
