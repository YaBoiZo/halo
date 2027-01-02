"""Turns down music, videos and games while Halo listens or talks, and back up after.

duck_mac/halo-duck does the sound part: everything the Mac plays except Halo, at cfg.DUCK_LEVEL of its own volume.
No app's volume and no system setting is touched, so it always comes back to where it was, even after a crash.
macOS asks once to let it record system audio (that is how it reaches other apps' sound); say no and nothing dips.
"""
from __future__ import annotations

import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from halo import config as cfg

logger = logging.getLogger(__name__)
_DIR = Path(__file__).resolve().parents[2] / "duck_mac"
_TOOL, _SOURCE = _DIR / "halo-duck", _DIR / "duck.swift"


def build() -> None:
    """Compile it when the source is newer (a few seconds, once)."""
    if sys.platform != "darwin" or not 0 <= cfg.DUCK_LEVEL < 1:
        return
    if not _TOOL.exists() or _TOOL.stat().st_mtime < _SOURCE.stat().st_mtime:
        made = subprocess.run(["swiftc", "-O", "-o", str(_TOOL), str(_SOURCE)], capture_output=True, text=True)
        if made.returncode:
            logger.warning("halo-duck did not build, other sound won't dip: %s", made.stderr[:300])


class Room:
    def __init__(self) -> None:
        self._proc: subprocess.Popen | None = None
        self._down = False
        self._failed_at = float("-inf")
        self._lock = threading.Lock()

    def set(self, down: bool) -> None:
        with self._lock:
            if down == self._down or (down and not self._start()):
                return
            self._down = down
            try:
                self._proc.stdin.write("down\n" if down else "up\n")
                self._proc.stdin.flush()
            except (OSError, ValueError, AttributeError):
                self._proc, self._down = None, False

    def _start(self) -> bool:
        if self._proc is not None and self._proc.poll() is None:
            return True
        if sys.platform != "darwin" or not 0 <= cfg.DUCK_LEVEL < 1 or not _TOOL.exists() \
                or time.monotonic() - self._failed_at < 30:
            return False
        try:
            self._proc = subprocess.Popen([str(_TOOL), str(cfg.DUCK_LEVEL), str(os.getpid())], stdin=subprocess.PIPE,
                                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        except OSError:
            self._failed_at = time.monotonic()
            logger.exception("could not start the volume dip")
            return False
        self._failed_at = time.monotonic()      # if it dies right away, don't restart it in a loop
        threading.Thread(target=self._log, args=(self._proc,), daemon=True).start()
        return True

    @staticmethod
    def _log(proc: subprocess.Popen) -> None:
        for line in proc.stdout or ():
            (logger.warning if line.startswith(("error", "silent")) else logger.info)("volume dip: %s", line.strip())
