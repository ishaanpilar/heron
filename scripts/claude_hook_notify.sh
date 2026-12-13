#!/bin/bash
# Claude Code hook → hub notification card. Reads the hook JSON on stdin.
# Never blocks or fails Claude Code: short timeout, always exits 0.
# Install by hand: see hub/sources/README.md ("Claude Code hooks").
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT" || exit 0
timeout_cmd=""
command -v gtimeout >/dev/null 2>&1 && timeout_cmd="gtimeout 5"
$timeout_cmd "$ROOT/.venv/bin/python" -m hub.sources.claude_hook 2>>/tmp/claude_hook_notify.log || true
exit 0
