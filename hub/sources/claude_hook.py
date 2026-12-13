"""Claude Code hook → hub card.

Claude Code runs hooks with a JSON object on stdin (`hook_event_name`, `cwd`, and for
`Notification` a `message`). This turns it into a /notify call. It must never slow down
or break Claude Code, so it always exits 0 and uses a short timeout.

    echo '{"hook_event_name":"Stop","cwd":"/tmp/x"}' | python -m hub.sources.claude_hook
"""

from __future__ import annotations

import json
import os
import sys

from ..notify import notify


def payload_from_hook(data: dict) -> dict:
    event = data.get("hook_event_name") or "Notification"
    project = os.path.basename((data.get("cwd") or "").rstrip("/")) or "Claude Code"
    if event == "Stop":
        return {"title": f"{project}: done", "body": "Claude finished its turn",
                "priority": "normal", "icon": "✅"}
    msg = data.get("message") or data.get("title") or "Claude Code needs you"
    # "needs your permission" / "waiting for your input" are worth a high-priority nudge
    high = any(w in msg.lower() for w in ("permission", "waiting", "input"))
    return {"title": f"{project}: Claude", "body": msg[:300],
            "priority": "high" if high else "normal", "icon": "🤖"}


def main() -> int:
    try:
        raw = sys.stdin.read()
        data = json.loads(raw) if raw.strip() else {}
        p = payload_from_hook(data if isinstance(data, dict) else {})
        notify(p["title"], p["body"], source="claude-code", priority=p["priority"],
               icon=p.get("icon"))
    except Exception as exc:  # noqa: BLE001 - never fail the hook
        print(f"claude_hook: {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
