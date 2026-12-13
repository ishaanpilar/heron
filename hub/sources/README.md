# Notification sources

Anything that can make an HTTP POST can put a card on the face:

```
POST https://<mac>.local:8443/notify   X-Hub-Token: <HUB_TOKEN>
{"source": "...", "title": "...", "body": "...", "priority": "low|normal|high", "ttl_s": 12, "icon": "📅", "gesture": "none"}
```

From Python: `from hub.notify import notify; notify("title", "body", source="x")`.
From the shell: `.venv/bin/python -m hub.notify "title" "body" --source x`.

## Implemented

### Claude Code hooks (no permissions needed)

`scripts/claude_hook_notify.sh` reads the hook JSON on stdin and posts a card through
`hub/sources/claude_hook.py`: `Notification` → "<project>: Claude" with the message (high priority when it
waits for permission or input); `Stop` → "<project>: done". It always exits 0 and gives up after a few
seconds, so a stopped hub never slows Claude Code down. Errors go to `/tmp/claude_hook_notify.log`.

Not installed. To install, add this to `~/.claude/settings.json` (merge with any existing `hooks`):

```json
{
  "hooks": {
    "Notification": [
      { "hooks": [ { "type": "command",
        "command": "\"$HOME/Root/LeRobot Phone Holder/scripts/claude_hook_notify.sh\"" } ] }
    ],
    "Stop": [
      { "hooks": [ { "type": "command",
        "command": "\"$HOME/Root/LeRobot Phone Holder/scripts/claude_hook_notify.sh\"" } ] }
    ]
  }
}
```

Test it without Claude Code:

```bash
echo '{"hook_event_name":"Stop","cwd":"/tmp/demo"}' | scripts/claude_hook_notify.sh
```

`Stop` fires after every turn. If that is too chatty, keep only `Notification`.

## Documented, not implemented

### iOS Shortcuts (phone-side automations)

Shortcuts → new shortcut → **Get Contents of URL**:

- URL: `https://<LocalHostName>.local:8443/notify`
- Method: POST. Headers: `X-Hub-Token` = your token. Request Body: JSON with `source` = `shortcuts`,
  `title`, `body`, `priority`.

The mkcert root CA must be trusted on the phone (see `hub/README.md`), or the request fails on TLS.
Put it in a Personal Automation (Automation tab), for example: "When I arrive at my desk", "When
battery level falls below 20%", "When an alarm goes off", "When a message arrives from <contact>"
(iOS can give the message text as input). Turn off "Ask Before Running". This route reaches the hub only
while the phone is on the same network as the Mac.

### macOS Calendar: upcoming events

Skipped: every route needs a privacy permission. EventKit (via `pyobjc-framework-EventKit`) and
AppleScript to Calendar.app both trigger the Calendars permission prompt for the Terminal/Python that
runs them, and `icalBuddy` (Homebrew) needs the same grant. Plan when wanted: a poller every 60 s that
reads events starting in the next 10 min and posts each once (`source: "calendar"`, `icon: "📅"`,
`priority: "high"` at T-2 min). Alternative with no Mac permission: an iOS Shortcuts automation on the
phone's calendar, or a private ICS URL fetched over HTTPS (that sends traffic off the Mac).

### Other candidates

| source | how | needs |
|---|---|---|
| Timers / Pomodoro | a tiny script or a `/notify` from Raycast / Alfred | nothing |
| Long shell commands | `make build; python -m hub.notify "build done" "$?"` | nothing |
| cron / launchd jobs | `hub.notify` at the end of a job | nothing |
| GitHub (PR reviews, CI) | poll `gh api notifications` | gh login (network) |
| Mail / Messages | Mail rules → AppleScript; Messages `chat.db` | Automation or Full Disk Access permission: not recommended |
| macOS Notification Center mirror | no public API; the notification DB needs Full Disk Access | not recommended |
| Home Assistant | `rest_command` → `/notify` | an HA instance |
