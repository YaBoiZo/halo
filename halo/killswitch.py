"""Kill switch and takeover watch for Halo's hands.

The daemon listens for Escape. Only hands.run watches for mouse and keyboard takeover.
Esc pressed three times within 1.2 s stops the plan. Real mouse clicks or key presses
from the user (not Halo's own, not other software's injected input) stop it too.
Ported in spirit from Freefall (MIT): safety/killswitch.py (Escape) and
act/interrupt_win.py (hooks tell injected input apart by a dwExtraInfo tag).
"""
from __future__ import annotations

import ctypes
import logging
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from ctypes import wintypes
from typing import Iterator

logger = logging.getLogger("hands")

# Halo tags the input it sends. Hooks skip tagged input, so the agent never stops itself.
OUR_TAG = 0x46524459
VK_ESCAPE = 0x1B
TRIPLE_ESC_S = 1.2
WM_KEYUP = 0x101
WM_SYSKEYUP = 0x105
WH_KEYBOARD_LL = 13
WH_MOUSE_LL = 14
WM_QUIT = 0x0012
WM_KEYDOWN = 0x0100
WM_SYSKEYDOWN = 0x0104
# left, right, middle, x button down: a real click. Plain moves and wheel are ignored.
MOUSE_DOWN = {0x0201, 0x0204, 0x0207, 0x020B}
LLKHF_INJECTED = 0x10
LLMHF_INJECTED = 0x01
REASONS = {"esc": "Stopped - you hit Esc three times.", "takeover": "Stopped - you took over."}
# Off switch for tests or a machine where hooks misbehave.
HOOKS_ENABLED = True

LRESULT = ctypes.c_ssize_t
HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)


class _KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wintypes.DWORD), ("scanCode", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", wintypes.POINT), ("mouseData", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


def classify(injected: bool, tag: int) -> str:
    """'ours' for Halo's tagged input, 'other' for other injected input, 'user' for the user's hands."""
    if tag == OUR_TAG:
        return "ours"
    return "other" if injected else "user"


# to_thread copies this token so stale workers remain stopped across turns.
turn_stop: ContextVar[threading.Event | None] = ContextVar("turn_stop", default=None)


def cancelled() -> bool:
    token = turn_stop.get()
    return token is not None and token.is_set()


class KillSwitch:
    def __init__(self, clock=time.monotonic, on_escape=None):
        self._clock = clock
        self._presses: list[float] = []
        self._held = False
        self.on_escape = on_escape
        self._stopped = threading.Event()
        self.reason = ""

    @property
    def stopped(self) -> bool:
        return self._stopped.is_set() or cancelled()

    def trigger(self, reason: str) -> None:
        if not self._stopped.is_set():
            self.reason = reason
            self._stopped.set()

    def feed(self, kind: str, vk: int | None, origin: str) -> None:
        """One input event. Only the user's real input counts."""
        if origin != "user":
            return
        if vk == VK_ESCAPE:
            if kind == "key_up":
                self._held = False
            elif kind == "key_down" and not self._held:
                self._held = True
                now = self._clock()
                self._presses = [t for t in self._presses if now - t <= TRIPLE_ESC_S] + [now]
                if len(self._presses) >= 3:
                    self._presses.clear()
                    if self.on_escape:
                        self.on_escape()
                    else:
                        self.trigger("esc")
        elif kind in ("mouse_down", "key_down"):
            self._presses.clear()
            if not self.on_escape:
                self.trigger("takeover")


class _HookThread:
    """A listen-only event tap on its own thread. It never blocks or changes the user's input."""

    def __init__(self, ks: KillSwitch):
        self._ks = ks
        self._ready = threading.Event()
        self._stop = None
        self._error = ""
        self._thread = threading.Thread(target=self._pump, name="hands-killswitch", daemon=True)

    def start(self) -> bool:
        self._thread.start()
        self._ready.wait(2.0)
        if self._error or not self._ready.is_set():
            logger.warning("takeover watch off: %s", self._error or "hook thread did not start")
            return False
        return True

    def stop(self) -> None:
        if self._stop is not None:
            self._stop()
        self._thread.join(2.0)

    def _pump(self) -> None:
        from halo import mac_win32
        try:
            run, self._stop = mac_win32.input_tap(self._feed, mouse=not self._ks.on_escape)
            run(self._ready.set)
        except Exception as exc:  # no tap means no takeover watch; the plan still runs
            self._error = str(exc) or type(exc).__name__
        finally:
            self._ready.set()

    def _feed(self, kind: str, vk: int | None, injected: bool, tag: int) -> None:
        try:
            self._ks.feed(kind, vk, classify(injected, tag))
        except Exception:
            logger.exception("takeover watch")


@contextmanager
def watch(on_escape=None) -> Iterator[KillSwitch]:
    """Hooks run only for the body. If they cannot install, the body runs without them."""
    ks = KillSwitch(on_escape=on_escape)
    hooks = _HookThread(ks) if HOOKS_ENABLED else None
    if hooks is not None and not hooks.start():
        hooks = None
    ks.installed = hooks is not None
    try:
        yield ks
    finally:
        if hooks is not None:
            hooks.stop()
