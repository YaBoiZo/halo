"""halo "add 12 and 30 in Calculator"   |   halo talk   |   halo check   |   halo mcp"""
from __future__ import annotations

import argparse
import logging
import subprocess
import sys
from collections.abc import Callable

import Quartz

from halo import __version__, config as cfg, cursor, mac_ui, mac_win32, model, pilot


def ask_user(question: str) -> bool:
    """A real macOS box, so only the person at the Mac can say yes, never the agent that called Halo."""
    # the question is passed as an argument, never pasted into the script
    script = ('on run argv\ndisplay dialog (item 1 of argv) with title "Halo" buttons {"No", "Yes"} default button "No" '
              'cancel button "No" with icon caution giving up after 90\nif gave up of result then error number -128\nend run')
    done = subprocess.run(["/usr/bin/osascript", "-e", script, question], capture_output=True, text=True)
    return done.returncode == 0


def problems() -> list[str]:
    """What still has to be switched on, in plain words. Empty means ready."""
    out = []
    if off := mac_win32.missing_permission():
        out.append(f"{off} is off (System Settings > Privacy & Security > {off}).")
    if not Quartz.CGPreflightScreenCaptureAccess():
        out.append("Screen Recording is off (System Settings > Privacy & Security > Screen & System Audio Recording).")
    try:
        model.ready()
    except model.NoLogin as exc:
        out.append(str(exc))
    return out


def do(task: str, ask: Callable[[str], bool] = ask_user) -> str:
    """Run one request to its end and return what Halo said."""
    if wrong := problems():
        return "Not ready. " + " ".join(wrong)
    pilot.PENDING.clear()
    said = "".join(pilot.run("cli", task)).strip()
    if pilot.PENDING:
        said = pilot.confirm_pending() if ask(pilot.PENDING["ask"]) else "You said no, so I left it."
    return said


def check() -> int:
    cursor.build()
    wrong = problems()
    for line in wrong:
        print("-", line)
    if wrong:
        mac_win32.ask_permission()       # macOS shows its own boxes and lists the app
        mac_ui.can_see()
        print("\nTurn these on for the app Halo runs in (Terminal, iTerm, Claude...), then restart that app.")
        return 1
    print(f"Ready. Model: {cfg.PILOT_MODEL}, with your {model.ready()}.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="halo", description="Say what to do on your Mac. Esc three times stops it.")
    parser.add_argument("task", nargs="+", help='a request in plain words, or "talk", "check" or "mcp"')
    parser.add_argument("--type", action="store_true", help="with talk: type instead of speaking, it still answers out loud")
    parser.add_argument("--learn-voice", action="store_true", help="with talk: teach it your voice, then only you can give it orders")
    parser.add_argument("--forget-voice", action="store_true", help="with talk: forget your voice, everyone is heard again")
    parser.add_argument("-v", "--verbose", action="store_true", help="show each step")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO if args.verbose else logging.ERROR, stream=sys.stderr)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    if args.task == ["check"]:
        return check()
    if args.task == ["mcp"]:
        from halo import mcp_server
        mcp_server.main()
        return 0
    if args.task == ["talk"]:
        from halo.voice import talk
        if args.learn_voice:
            return talk.learn_voice()
        if args.forget_voice:
            from halo.voice import voice_id
            print("Forgot your voice. Everyone is heard again." if voice_id.forget() else "No voice was learned.")
            return 0
        return talk.main(typed=args.type)
    cursor.build()
    print(do(" ".join(args.task)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
