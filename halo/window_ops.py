"""Window actions bound to the observed handle and verified against Windows."""
import ctypes
import os
import sys
import time
from collections.abc import Callable
from ctypes import wintypes

from halo import displays as hands

_user = hands.user32
_user.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
_SHOW = {"minimize": 6, "maximize": 3, "restore": 9}
_ASYNC_PLACE = 0x4000 | 0x0010 | 0x0004  # don't block, activate or change z-order


def _pid(hwnd: int) -> int:
    pid = wintypes.DWORD()
    _user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def inventory() -> list[dict]:
    layout = {r["handle"]: r["index"] for r in hands._monitor_rows()}
    front = _user.GetForegroundWindow()
    behind = False
    rows = []
    for hwnd, title in hands._windows():
        pid = _pid(hwnd)
        if pid == os.getpid():
            behind |= hwnd == front
            continue
        if not pid or title == "Program Manager" or _user.GetWindowLongW(hwnd, -20) & 0x80:
            continue
        if sys.platform == "darwin" and _part_of_another(hwnd):
            continue
        cloaked = wintypes.DWORD()
        ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
        if cloaked.value:
            continue
        rows.append({"hwnd": hwnd, "title": title, "process": hands._process(hwnd), "pid": pid,
                     "foreground": hwnd == front, "minimized": bool(_user.IsIconic(hwnd)),
                     "monitor": layout.get(_user.MonitorFromWindow(hwnd, 2), -1)})
    if behind:
        for row in rows:
            if not row["minimized"]:
                row["foreground"] = True
                break
    return rows


def _part_of_another(hwnd: int) -> bool:
    """A Save box or a browser's suggestion list: on a Mac those are listed as windows of their own."""
    from halo import mac_win32 as mac
    if not mac.trusted():
        return False
    row, element = mac._row(hwnd), mac._ax_window(hwnd)
    if element is not None:
        return mac._ax_get(element, "AXRole") == "AXSheet"
    if not row:
        return False
    a = row["kCGWindowBounds"]
    return any(o["kCGWindowOwnerPID"] == row["kCGWindowOwnerPID"] and o["kCGWindowNumber"] != row["kCGWindowNumber"]
               and (b := o["kCGWindowBounds"])["X"] <= a["X"] and b["Y"] <= a["Y"]
               and b["X"] + b["Width"] >= a["X"] + a["Width"] and b["Y"] + b["Height"] >= a["Y"] + a["Height"]
               for o in mac._rows())


def _display(rows: list[dict], destination: str) -> dict | None:
    if rows and destination in ("left", "right"):
        return rows[0 if destination == "left" else -1]
    if destination in ("vertical", "portrait"):
        matches = [row for row in rows if (r := row["work"]).bottom - r.top > r.right - r.left]
        return matches[0] if len(matches) == 1 else None
    if destination in ("primary", "main"):
        return next((row for row in rows if row["primary"]), None)
    return next((row for row in rows if str(row["index"]) == destination), None)


def _bounds(hwnd: int) -> tuple[int, int, int, int] | None:
    rect = wintypes.RECT()
    if _user.GetWindowRect(hwnd, ctypes.byref(rect)):
        return rect.left, rect.top, rect.right, rect.bottom
    return None


def _placement(work: wintypes.RECT, bounds: tuple[int, int, int, int], side: str) -> tuple[int, int, int, int]:
    if side:
        mid = (work.left + work.right) // 2
        return (work.left if side == "left" else mid, work.top,
                mid if side == "left" else work.right, work.bottom)
    x, y, right, bottom = bounds
    width = min(right - x, work.right - work.left)
    height = min(bottom - y, work.bottom - work.top)
    return work.left, work.top, work.left + width, work.top + height


def _wait(test: Callable[[], bool], active: Callable[[], bool], seconds: float = 0.55) -> bool:
    end = time.monotonic() + seconds
    while active():
        if test():
            return True
        if time.monotonic() >= end:
            break
        time.sleep(0.025)
    return False


def _show(hwnd: int, action: str, active: Callable[[], bool]) -> bool:
    def done() -> bool:
        if action == "minimize":
            return bool(_user.IsIconic(hwnd))
        if action == "maximize":
            return bool(_user.IsZoomed(hwnd)) and not _user.IsIconic(hwnd)
        return not (_user.IsIconic(hwnd) or _user.IsZoomed(hwnd))

    mac = sys.platform == "darwin"
    before = _bounds(hwnd) if mac else None
    for _ in range(2):
        if not active():
            return False
        if done():
            return True
        _user.ShowWindowAsync(hwnd, _SHOW[action])
        # a Mac window slides into the Dock for most of a second: "it didn't minimize", said over an empty screen
        if _wait(done, active, 1.5 if mac else 0.55):
            return True
        if mac and action == "maximize" and (after := _bounds(hwnd)) and before and after != before and \
                (after[2] - after[0]) * (after[3] - after[1]) > (before[2] - before[0]) * (before[3] - before[1]):
            return True         # as big as this app allows: a chess board stays square
    return False


def _focus(hwnd: int, active: Callable[[], bool]) -> bool:
    if _user.IsIconic(hwnd) and not _show(hwnd, "restore", active):
        return False
    for attempt in range(2):
        if not active():
            return False
        if attempt:
            # Unlock SetForegroundWindow without Alt opening the menu bar.
            _user.keybd_event(0xE8, 0, 0, 0)
            _user.keybd_event(0xE8, 0, 2, 0)
        _user.SetForegroundWindow(hwnd)
        if _wait(lambda: _user.GetForegroundWindow() == hwnd, active):
            return True
    return False


def _place(hwnd: int, target: dict, side: str, active: Callable[[], bool]) -> bool:
    def on_target() -> bool:
        return _user.MonitorFromWindow(hwnd, 2) == target["handle"]

    maximized = bool(_user.IsZoomed(hwnd))
    if not side and on_target() and not _user.IsIconic(hwnd):
        return active()
    if sys.platform == "darwin":
        # a full-size Mac window has nothing to restore to: waiting for that made every snap of one fail
        if _user.IsIconic(hwnd):
            _user.ShowWindow(hwnd, 9)
            if not _wait(lambda: not _user.IsIconic(hwnd), active, 1.0):
                return False
    elif not _show(hwnd, "restore", active):
        return False
    bounds = _bounds(hwnd)
    if not bounds:
        return False
    expected = _placement(target["work"], bounds, side)
    x, y, right, bottom = expected

    def placed() -> bool:
        actual = _bounds(hwnd)
        return bool(actual and on_target() and not _user.IsIconic(hwnd) and
                    (not side or all(abs(a - b) <= 12 for a, b in zip(actual, expected))))

    for _ in range(2):
        if not active():
            return False
        _user.SetWindowPos(hwnd, None, x, y, right - x, bottom - y, _ASYNC_PLACE)
        if _wait(placed, active):
            if maximized and not side:
                return _show(hwnd, "maximize", active) and on_target()
            return True
    return False


def execute(action: str, hwnd: int, destination: str = "", *, cancelled: Callable[[], bool] = lambda: False,
            expected_pid: int = 0, expected_process: str = "") -> dict:
    def failure(detail: str) -> dict:
        return {"ok": False, "detail": detail}

    if cancelled():
        return failure("Stopped.")
    row = next((w for w in inventory() if w["hwnd"] == hwnd), None)
    if (not row or (expected_pid and row["pid"] != expected_pid)
            or (expected_process and row["process"].casefold() != expected_process.casefold())):
        return failure("That window changed. Read the window list again.")

    def active() -> bool:
        return not cancelled() and _pid(hwnd) == row["pid"] and (
            # a minimized Mac window isn't on screen any more: that is the point, not a reason to give up
            bool(_user.IsWindowVisible(hwnd)) or (action == "minimize" and sys.platform == "darwin"))

    if not active():
        return failure("Stopped or the window changed.")
    if action == "close":
        # Never retry WM_CLOSE. A save dialog is not permission to discard.
        if not _user.PostMessageW(hwnd, 0x0010, 0, 0):
            return failure("Windows refused to close that window.")
        ok = _wait(lambda: _pid(hwnd) != row["pid"],
                   lambda: not cancelled(), 1.3)
        if not ok and not cancelled():
            if not _user.IsWindowVisible(hwnd):
                return failure("The app hid its window but is still running.")
            return failure("The window is still open. Check for a save or confirmation dialog.")
    elif action in _SHOW:
        ok = _show(hwnd, action, active)
    elif action == "focus":
        ok = _focus(hwnd, active)
    elif action in ("snap", "move"):
        monitors = hands._monitor_rows()
        destination = str(destination).strip().lower()
        if action == "snap":
            if destination not in ("left", "right"):
                return failure("Choose the left or right half.")
            target = next((m for m in monitors if m["handle"] == _user.MonitorFromWindow(hwnd, 2)), None)
        else:
            target = _display(monitors, destination)
        if not target:
            return failure("I couldn't identify a unique display.")
        ok = _place(hwnd, target, destination if action == "snap" else "", active)
    else:
        return failure("Unknown window action.")
    if cancelled():
        return failure("Stopped.")
    if not ok:
        return failure(f"That window didn't {action} (the app may not allow it, or something is open over it).")
    return {"ok": True, "detail": f"Verified {action} {destination}".strip()}
