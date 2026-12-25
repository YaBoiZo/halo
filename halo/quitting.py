"""Quit an app by name, the polite way: an unsaved document still gets asked about."""
from __future__ import annotations

import difflib
import os
import re
import time

from halo import mac_win32

_QUIT = re.compile(r"(?:close and quit|quit out of|quit|exit)(?: out of)? (?:the |my )?(?P<name>.+?)(?: (?:app|application|window))?(?: (?:please|now|for me))?", re.I)


def quit_app(clause: str, rows: list[dict], force: bool = False) -> str:
    """Quit any open app by name, the polite way: an unsaved document still gets asked about. "" when it isn't that."""
    m = _QUIT.fullmatch(clause.strip(" ,.;!?"))
    if not m:
        return ""
    apps = {**mac_win32.open_apps(), **{r["process"]: r["pid"] for r in rows}}
    said = re.sub(r"[^a-z0-9]", "", m["name"].lower())
    if said in ("this", "it", "that", "thisapp"):
        name = next((r["process"] for r in rows if r["foreground"]), "")
    else:
        plain = {re.sub(r"[^a-z0-9]", "", n.lower()): n for n in apps}
        near = [k for k in plain if len(said) > 3 and (k.endswith(said) or k.startswith(said))]     # "settings" is System Settings
        near = near if len(near) == 1 else difflib.get_close_matches(said, plain, 1, 0.75)
        name = plain.get(said) or (plain[near[0]] if near else "")
    if not name or name == "Finder":
        return ""
    app = mac_win32._app(apps[name])
    if app is None or not (app.forceTerminate() if force else app.terminate()):
        return ""
    until = time.monotonic() + 3
    while time.monotonic() < until:
        time.sleep(0.1)
        try:
            os.kill(apps[name], 0)
        except OSError:
            return f"{name} is closed."
    return f"{name} is still open. It may be asking you something first."
