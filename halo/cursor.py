"""Halo's cursor on screen: a small native program (cursor_mac/, Swift + Metal) fed JSON lines. Display only."""
from __future__ import annotations

import json
import logging
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from halo import config as cfg

logger = logging.getLogger(__name__)
_DIR = Path(__file__).resolve().parents[1] / "cursor_mac"
_BINARY, _SOURCES = _DIR / "halo-cursor", _DIR / "Sources"
_lock = threading.Lock()
_process: subprocess.Popen | None = None
_rest_until = 0.0       # it quit by itself (no Metal, a crash): leave it a minute


def build() -> None:
    """Compile it when a source is newer (about 5 s, once)."""
    if cfg.SHOW_CURSOR and (not _BINARY.exists()
                    or _BINARY.stat().st_mtime < max(f.stat().st_mtime for f in _SOURCES.glob("*.swift"))):
        made = subprocess.run(["swiftc", "-O", "-o", str(_BINARY), *map(str, sorted(_SOURCES.glob("*.swift")))],
                              capture_output=True, text=True)
        if made.returncode:
            logger.warning("halo-cursor did not build: %s", made.stderr[:300])


def send(message: dict[str, Any]) -> None:
    global _process, _rest_until
    if not cfg.SHOW_CURSOR or not _BINARY.exists() or time.monotonic() < _rest_until:
        return
    with _lock:
        try:
            if _process is not None and _process.poll():
                logger.warning("halo-cursor quit (code %s)", _process.returncode)
                _process, _rest_until = None, time.monotonic() + 60
                return
            if _process is None or _process.poll() is not None:
                _process = subprocess.Popen([str(_BINARY)], stdin=subprocess.PIPE, text=True)
            _process.stdin.write(json.dumps(message) + "\n")
            _process.stdin.flush()
        except OSError as exc:
            logger.info("halo-cursor unavailable: %s", exc)
            _process = None


_last: dict[str, Any] = {}
_STATES = {"flying", "typing", "thinking", "confirm", "done", "stopped", "error"}
_FORGOTTEN_S = 45.0     # no news for this long: something went wrong, so it leaves by itself


def push(cursor: dict[str, Any]) -> None:
    global _last
    if cursor["state"] == "hide":
        _last = {}
        send({"cursor": "hide"})
        return
    words = f"{cursor['verb']} {cursor['typed'][-28:] or cursor['label']}".strip()
    now = {"state": cursor["state"], "text": words, "target_t": cursor["target_t"], "click_t": cursor["click_t"]}
    if now["state"] == "idle" or now == _last:      # "idle" only lasts between two steps
        return
    message: dict[str, Any] = {"cursor": now["state"] if now["state"] in _STATES else "flying", "text": words}
    if cursor["target"] and now["target_t"] != _last.get("target_t"):
        message["target"] = [float(edge) for edge in cursor["target"]]
    if now["click_t"] != _last.get("click_t"):
        message["click"] = True
    message["hide_in"] = _FORGOTTEN_S
    if cursor["state"] in ("done", "stopped", "error", "confirm"):
        message["hide_in"] = max(0.3, cursor["linger"] - time.time())
    _last = now
    send(message)
