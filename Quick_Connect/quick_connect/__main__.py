"""CLI: python -m quick_connect host | join SESSION PASSWORD | gui"""

from __future__ import annotations

import argparse
import sys
import time

from . import APP_NAME
from .client import close, echo, join
from .errors import QuickConnectError
from .server import HostSession


def _cmd_host(_args: argparse.Namespace) -> int:
    session = HostSession(status=lambda m: print(m, flush=True))
    try:
        session.start()
    except QuickConnectError as exc:
        print(exc.message, file=sys.stderr)
        return 1
    print(f"SESSION_ID={session.creds.session_id}", flush=True)
    print(f"PASSWORD={session.creds.password}", flush=True)
    print(f"WSS={session.public_wss}", flush=True)
    print("Share the session ID and password only. Ctrl+C to stop.", flush=True)
    try:
        while session.alive:
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("Stopping…", flush=True)
    finally:
        session.stop()
    return 0


def _cmd_join(args: argparse.Namespace) -> int:
    try:
        viewer = join(args.session_id, args.password)
        print(f"CONNECTED host={viewer.hostname} wss={viewer.wss}", flush=True)
        reply = echo(viewer, "hello")
        print(f"ECHO={reply}", flush=True)
        close(viewer)
    except QuickConnectError as exc:
        print(exc.message, file=sys.stderr)
        return 1
    return 0


def _cmd_gui(_args: argparse.Namespace) -> int:
    from .app import main

    main()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog=APP_NAME, description="Internet-only Quick Connect")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("gui", help="Open the window (default)")
    sub.add_parser("host", help="Share this computer over the internet")
    join_p = sub.add_parser("join", help="Join with session ID + password")
    join_p.add_argument("session_id")
    join_p.add_argument("password")
    args = parser.parse_args(argv)
    if args.cmd == "host":
        return _cmd_host(args)
    if args.cmd == "join":
        return _cmd_join(args)
    return _cmd_gui(args)


if __name__ == "__main__":
    raise SystemExit(main())
