"""python -m hub [--arm] [--voice] [--port N] [--host H] [--http] [--certs DIR] [--idle-sleep S]

Dry-run is the default: the arm is never driven unless you pass --arm.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import socket
import sys
from pathlib import Path

from aiohttp import web

from .config import HubConfig
from .motion_stub import load_motion_controller
from .server import create_app, ssl_context

log = logging.getLogger("hub")


def _lan_names() -> list[str]:
    names = []
    try:
        host = socket.gethostname()
        names.append(host if host.endswith(".local") else f"{host}.local")
    except OSError:
        pass
    try:  # find the LAN address without sending anything (UDP connect sends no packet)
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        names.append(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    return names


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m hub", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--arm", action="store_true",
                   help="drive the REAL arm (MotionController(dry_run=False)). Default: dry-run")
    p.add_argument("--port", type=int, help="port (default 8443 with TLS, 8080 without)")
    p.add_argument("--host", default="0.0.0.0", help="bind address (default 0.0.0.0)")
    p.add_argument("--http", action="store_true", help="plain HTTP even if certs/ exists")
    p.add_argument("--certs", type=Path, help="folder with cert.pem + key.pem (default certs/)")
    p.add_argument("--idle-sleep", type=float, help="seconds without events before sleep "
                   "(default IDLE_SLEEP_S from .env or 600)")
    p.add_argument("--voice", action="store_true",
                   help="talk: Mac mic + speakers, wake word, OpenAI speech, Claude brain (keys in .env)")
    p.add_argument("--no-mic", action="store_true",
                   help="with --voice: no microphone, only POST /chat and taps (testing)")
    p.add_argument("--track", action="store_true",
                   help="follow Ishaan's face with the Mac camera (eyes always; arm when awake + taught)")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args(argv)

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
                        datefmt="%H:%M:%S")
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)

    cfg = HubConfig.from_env()
    if args.certs is not None:
        cfg.certs_dir = args.certs
    if args.idle_sleep is not None:
        cfg.idle_sleep_s = args.idle_sleep
    if cfg.token_generated:
        log.warning("HUB_TOKEN is not set in .env: using a one-off token for this run: %s", cfg.token)

    if args.arm:
        log.warning("--arm: the REAL arm will move. Support the arm before power-on; "
                    "stop the so101-follower MCP server first (one owner of the serial port).")
        answer = input("REAL ARM with the phone. Is Ishaan supporting the arm for power-on? Type 'yes': ")
        if answer.strip().lower() != "yes":
            log.error("aborted: no confirmation")
            return 2
    try:
        motion, desc = load_motion_controller(arm=args.arm)
    except Exception as exc:  # noqa: BLE001
        log.error("could not start the motion controller: %s", exc)
        return 2
    log.info("motion: %s", desc)

    ctx = None if args.http else ssl_context(cfg.certs_dir)
    scheme = "https" if ctx else "http"
    port = args.port or (8443 if ctx else 8080)
    if ctx is None:
        bar = "!" * 72
        log.warning("\n%s\n  Plain HTTP on port %d (no certs/).\n"
                    "  The face works on the phone over http://, but Safari's Wake Lock doesn't:\n"
                    "  set the iPhone's Auto-Lock to Never (or use Guided Access) so the face stays on.\n%s",
                    bar, port, bar)

    voice_factory = None
    if args.voice:
        import os

        from .voice.config import VoiceConfig
        from .voice.session import build_session
        missing = [k for k in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY") if not os.environ.get(k)]
        if missing:
            log.warning("voice: %s not set in .env. Claude needs ANTHROPIC_API_KEY (or `ant auth login`); "
                        "speech needs OPENAI_API_KEY (else the Mac's `say` voice, and no speech-to-text).",
                        " and ".join(missing))
        vcfg = VoiceConfig.from_env()
        voice_factory = lambda behaviour: build_session(behaviour, vcfg, with_mic=not args.no_mic)  # noqa: E731
        log.info("voice: wake word %r, brain %s (%s effort), tts %s", vcfg.bot_name, vcfg.brain_model,
                 vcfg.brain_effort, vcfg.tts_backend)

    app = create_app(cfg, motion, voice_factory)
    if args.track:
        import os

        from .server import BEHAVIOUR
        from .tracking import FaceTracker

        tracker_key = web.AppKey("tracker", FaceTracker)

        async def start_tracking(app):
            b = app[BEHAVIOUR]
            try:
                b.track_yaw_sign = float(os.environ.get("TRACK_YAW_SIGN", "1"))
            except ValueError:
                pass
            b.track_arm = os.environ.get("TRACK_ARM", "1") != "0"
            tracker = FaceTracker(b.on_user_look)
            try:
                tracker.start(asyncio.get_running_loop())  # opens the camera (~2 s)
            except Exception as exc:  # noqa: BLE001 - no camera / permission / model: run without it
                log.error("face tracking off: %s", exc)
                return
            app[tracker_key] = tracker
            log.info("face tracking on (Mac camera; arm yaw sign %+.0f)", b.track_yaw_sign)

        async def stop_tracking(app):
            if app.get(tracker_key):
                app[tracker_key].stop()

        app.on_startup.append(start_tracking)
        app.on_cleanup.append(stop_tracking)
    for name in ["localhost", *_lan_names()]:
        log.info("face app: %s://%s:%d/?token=<HUB_TOKEN>", scheme, name, port)
    try:
        web.run_app(app, host=args.host, port=port, ssl_context=ctx, print=None,
                    access_log=None)
    finally:
        close = getattr(motion, "close", None)
        if callable(close):
            try:
                close()
            except Exception:  # noqa: BLE001
                log.exception("motion.close failed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
