"""The Windows calls Halo's hands use, done with macOS APIs.

desktop.py, window_ops.py and displays.py were written against user32.
On a Mac halo/__init__.py installs this module as ctypes.windll, so their planning, safety
gates and verification stay one code path. Only calls listed here exist: anything else raises,
and the caller reports that the step failed instead of pretending it worked.

Needs System Settings > Privacy & Security > Accessibility (keys, clicks, moving windows) and
Screen Recording (window titles, screenshots) for the Python that runs the daemon.

Window handles are CGWindow numbers. Coordinates are points, origin top-left of the main screen.
"""
from __future__ import annotations

import ctypes
import os
import contextlib
import re
import subprocess
import threading
import time
from pathlib import Path

import AppKit
import ApplicationServices as AX
import Quartz

GWL_EXSTYLE = -20
WM_CLOSE = 0x0010
OUR_TAG = 0x46524459    # same tag killswitch.py looks for

# Windows virtual key -> macOS key code
_KEYS = {
    0x0D: 36, 0x1B: 53, 0x20: 49, 0x09: 48, 0x08: 51, 0x2E: 117, 0x25: 123, 0x27: 124, 0x28: 125, 0x26: 126,
    0x24: 115, 0x23: 119, 0x21: 116, 0x22: 121, 0xBB: 24, 0xBD: 27,
    0x70: 122, 0x71: 120, 0x72: 99, 0x73: 118, 0x74: 96, 0x75: 97, 0x76: 98, 0x77: 100, 0x78: 101, 0x79: 109,
    0x7A: 103, 0x7B: 111,
    **{ord(c): code for c, code in zip(
        "ASDFHGZXCVBQWERYT123465978OUIPLJKNM",
        [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 25, 26, 28,
         31, 32, 34, 35, 37, 38, 40, 45, 46])},
    0x30: 29,
}
_FLAGS = {0x11: Quartz.kCGEventFlagMaskCommand,     # ctrl+t / ctrl+v on Windows is cmd on a Mac
          0x10: Quartz.kCGEventFlagMaskShift,
          0x12: Quartz.kCGEventFlagMaskAlternate, 0x5B: Quartz.kCGEventFlagMaskCommand}
_MODIFIER_KEYS = {0x11: 55, 0x10: 56, 0x12: 58, 0x5B: 55}
# volume and media keys are "system defined" events, not key codes
_MEDIA = {0xAF: 0, 0xAE: 1, 0xAD: 7, 0xB3: 16, 0xB0: 17, 0xB1: 18}
_held: set[int] = set()
_process_manager = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
_keys_for = threading.local()       # .pid: the one app this thread's key events may reach
last_input = 0.0        # when we last clicked or typed: anything read from a window before that is old
_last_down = (0.0, (0.0, 0.0), 0)   # time, place, click count: a second quick press is a double click


class NeedsPermission(OSError):
    pass


def _require_accessibility() -> None:
    if not AX.AXIsProcessTrusted():
        raise NeedsPermission("macOS Accessibility permission is off for the program that runs Halo")


def _out(ref):
    """The object behind ctypes.byref(x)."""
    return ref._obj if hasattr(ref, "_obj") else ref


def _set_rect(rect, x, y, w, h) -> None:
    rect.left, rect.top, rect.right, rect.bottom = int(x), int(y), int(x + w), int(y + h)


# windows

def _rows(on_screen: bool = True) -> list[dict]:
    options = Quartz.kCGWindowListExcludeDesktopElements
    if on_screen:
        options |= Quartz.kCGWindowListOptionOnScreenOnly
    else:
        options |= Quartz.kCGWindowListOptionAll
    rows = Quartz.CGWindowListCopyWindowInfo(options, Quartz.kCGNullWindowID) or []
    return [r for r in rows if r.get("kCGWindowLayer") == 0 and min(r["kCGWindowBounds"]["Width"], r["kCGWindowBounds"]["Height"]) > 40]


def _row(hwnd) -> dict | None:
    hwnd = _handle(hwnd)
    if not hwnd:
        return None
    rows = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionIncludingWindow, hwnd) or []
    return next((r for r in rows if r.get("kCGWindowNumber") == hwnd), None)


def _handle(hwnd) -> int:
    return int(getattr(hwnd, "value", hwnd) or 0)


def _title(row: dict) -> str:
    # without Screen Recording permission macOS hides titles from the window list, but Accessibility has them
    return str(row.get("kCGWindowName") or _ax_title(row) or row.get("kCGWindowOwnerName") or "")


_ax_titles: dict[int, tuple[float, list]] = {}      # pid -> (read at, [(box, title)])


def _ax_title(row: dict) -> str:
    """The title Accessibility gives this window ("cats - YouTube - Brave"), read at most four times a second."""
    pid, now = row["kCGWindowOwnerPID"], time.monotonic()
    if now - _ax_titles.get(pid, (0.0, []))[0] > 0.25:
        app = AX.AXUIElementCreateApplication(pid)
        AX.AXUIElementSetMessagingTimeout(app, 0.3)     # a hung app must not hang her
        found = [(_ax_box(w), str(_ax_get(w, "AXTitle") or "")) for w in _ax_get(app, "AXWindows") or []]
        _ax_titles[pid] = now, found
    b = row["kCGWindowBounds"]
    want = (b["X"], b["Y"], b["Width"], b["Height"])
    return next((title for box, title in _ax_titles[pid][1]
                 if box and all(abs(x - y) < 3 for x, y in zip(box, want))), "")


def open_apps() -> dict[str, int]:
    """Every app in the Dock right now, also those with no window. NSWorkspace's own list stops updating in a program
    without a Cocoa event loop: Terminal, opened after Halo, "wasn't open" once its window was closed ."""
    import psutil
    apps = {}
    for process in psutil.process_iter(["exe"]):
        if ".app/Contents/MacOS/" in (process.info["exe"] or ""):
            app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(process.pid)
            if app is not None and app.activationPolicy() == 0:
                apps.setdefault(str(app.localizedName()), process.pid)
    return apps


def _app(pid: int):
    return AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)


def _ax_get(element, name):
    error, value = AX.AXUIElementCopyAttributeValue(element, name, None)
    return value if error == 0 else None


def _front_pid() -> int:
    """The app that has the keyboard, live from the window server.

    NSWorkspace goes stale in a program without a Cocoa event loop, and the top window is not always the
    active app: both made Halo type a sum into the user's chat instead of Calculator ."""
    serial, pid = (ctypes.c_uint32 * 2)(), ctypes.c_int()
    if _process_manager.GetFrontProcess(serial) or _process_manager.GetProcessPID(serial, ctypes.byref(pid)):
        return 0        # unknown counts as "not the window we want", so nothing is typed
    return pid.value


def _ax_window(hwnd):
    """The Accessibility element for a CGWindow, matched by position, size and title."""
    _require_accessibility()
    row = _row(hwnd)
    if row is None:
        return None
    windows = _ax_get(AX.AXUIElementCreateApplication(row["kCGWindowOwnerPID"]), "AXWindows") or []
    bounds = row["kCGWindowBounds"]
    same_title = []
    for window in windows:
        box = _ax_box(window)
        if box and all(abs(a - b) < 3 for a, b in zip(box, (bounds["X"], bounds["Y"], bounds["Width"], bounds["Height"]))):
            return window
        if row.get("kCGWindowName") and _ax_get(window, "AXTitle") == row["kCGWindowName"]:
            same_title.append(window)
    if len(same_title) == 1:
        return same_title[0]
    # a Save box or another sheet is a window to the window server, but only a part of its window to Accessibility
    for window in windows:
        for part in _ax_get(window, "AXChildren") or []:
            if _ax_get(part, "AXRole") == "AXSheet" and (box := _ax_box(part)) and all(
                    abs(a - b) < 3 for a, b in zip(box, (bounds["X"], bounds["Y"], bounds["Width"], bounds["Height"]))):
                return part
    real = [w for w in windows if _ax_get(w, "AXSubrole") == "AXStandardWindow"]
    if len(real) == 1 and sum(r["kCGWindowOwnerPID"] == row["kCGWindowOwnerPID"] for r in _rows()) == 1:
        return real[0]      # one window on both sides, so it has to be this one (its frame may be mid-animation)
    return None


def _ax_box(window):
    position, size = _ax_get(window, "AXPosition"), _ax_get(window, "AXSize")
    if position is None or size is None:
        return None
    _, point = AX.AXValueGetValue(position, AX.kAXValueCGPointType, None)
    _, area = AX.AXValueGetValue(size, AX.kAXValueCGSizeType, None)
    return point.x, point.y, area.width, area.height


def _screens() -> list[tuple[int, tuple, tuple, bool]]:
    """(display id, full box, work box without menu bar and Dock, is main), top-left coordinates."""
    screens = AppKit.NSScreen.screens()
    main_height = screens[0].frame().size.height if screens else 0
    result = []
    for index, screen in enumerate(screens):
        def box(frame):
            return (frame.origin.x, main_height - frame.origin.y - frame.size.height, frame.size.width, frame.size.height)
        result.append((int(screen.deviceDescription()["NSScreenNumber"]), box(screen.frame()), box(screen.visibleFrame()), index == 0))
    return result


def _post(event) -> None:
    global last_input
    if Quartz.CGEventGetType(event) != Quartz.kCGEventMouseMoved:
        last_input = time.monotonic()
    Quartz.CGEventSetIntegerValueField(event, Quartz.kCGEventSourceUserData, OUR_TAG)
    Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)


@contextlib.contextmanager
def keys_to(hwnd):
    """Key events inside go to this window's app and nowhere else, whatever is in front by then."""
    row = _row(hwnd)
    pid = int(row["kCGWindowOwnerPID"]) if row else 0
    _keys_for.pid = 0 if pid and _in_a_panel(pid) else pid
    try:
        yield
    finally:
        _keys_for.pid = 0


def _in_a_panel(pid: int) -> bool:
    """Is the cursor in a Save box or a pop-over of the app in front? macOS runs those as a program of their own, so
    keys sent to the app never got there: a file kept its suggested name . They need the real keyboard path."""
    if _front_pid() != pid:
        return False
    element = _ax_get(AX.AXUIElementCreateSystemWide(), "AXFocusedUIElement")
    if element is None:
        return False
    error, owner = AX.AXUIElementGetPid(element, None)
    if not error and owner and owner != pid:
        return True
    for _ in range(12):
        if element is None:
            return False
        if _ax_get(element, "AXRole") in ("AXSheet", "AXPopover"):
            return True
        element = _ax_get(element, "AXParent")
    return False


def fill_panel_field(hwnd: int, text: str) -> bool:
    """Put text into a Save box's field the way typing would (over the selection), without key events: typed names
    reached the box, then turned up again in the document behind it when Halo closed. False: type it instead."""
    row = _row(hwnd)
    if "\n" in text or not row or not _in_a_panel(int(row["kCGWindowOwnerPID"])):
        return False
    field = _ax_get(AX.AXUIElementCreateSystemWide(), "AXFocusedUIElement")
    if field is None or _ax_get(field, "AXRole") != "AXTextField" or _ax_get(field, "AXSubrole") == "AXSecureTextField":
        return False
    before = _ax_get(field, "AXValue")
    AX.AXUIElementSetAttributeValue(field, "AXSelectedText", text)
    after = _ax_get(field, "AXValue")
    return after != before and text in str(after or "") or before == after == text


def _post_key(event) -> None:
    global last_input
    last_input = time.monotonic()
    pid = getattr(_keys_for, "pid", 0)
    if not pid:
        return _post(event)
    Quartz.CGEventSetIntegerValueField(event, Quartz.kCGEventSourceUserData, OUR_TAG)
    Quartz.CGEventPostToPid(pid, event)


def _cursor() -> tuple[float, float]:
    point = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
    return point.x, point.y


class _Function:
    """A callable that also accepts the .argtypes / .restype the Windows code sets."""

    def __init__(self, function):
        self._function = function
        self.argtypes = self.restype = None

    def __call__(self, *args):
        return self._function(*args)


class _User32:
    def EnumWindows(self, visit, extra):
        for row in _rows():
            if not visit(int(row["kCGWindowNumber"]), extra):
                break
        return 1

    def InternalGetWindowText(self, hwnd, buffer, size):
        row = _row(hwnd)
        buffer.value = _title(row)[:size - 1] if row else ""
        return len(buffer.value)

    GetWindowTextW = InternalGetWindowText

    def GetWindowTextLengthW(self, hwnd):
        row = _row(hwnd)
        return len(_title(row)) if row else 0

    def SetFocus(self, hwnd):
        return 0        # SetForegroundWindow already did it

    def IsWindowVisible(self, hwnd):
        row = _row(hwnd)
        return int(bool(row and (row.get("kCGWindowIsOnscreen") or self.IsIconic(hwnd))))

    def IsWindow(self, hwnd):
        return int(_row(hwnd) is not None)

    def GetForegroundWindow(self):
        pid = _front_pid()
        # the window list is ordered front to back
        rows = [r for r in _rows() if r["kCGWindowOwnerPID"] == pid]
        if len(rows) > 1:
            # a browser's link bubble or address suggestions are windows too, on top of the real one:
            # "go back to YouTube" failed for 17 s because of a bubble 
            app = AX.AXUIElementCreateApplication(pid)
            window = _ax_get(app, "AXFocusedWindow") or _ax_get(app, "AXMainWindow")
            if box := window is not None and _ax_box(window):
                rows = [r for r in rows if all(abs(a - b) < 3 for a, b in zip(box, (
                    r["kCGWindowBounds"][k] for k in ("X", "Y", "Width", "Height"))))] or rows
        return int(rows[0]["kCGWindowNumber"]) if rows else 0

    def GetWindowThreadProcessId(self, hwnd, out):
        row = _row(hwnd)
        pid = int(row["kCGWindowOwnerPID"]) if row else 0
        if out is not None:
            _out(out).value = pid
        return pid

    def SetForegroundWindow(self, hwnd):
        window, row = _ax_window(hwnd), _row(hwnd)
        if window is None:
            return 0
        AX.AXUIElementPerformAction(window, "AXRaise")
        AX.AXUIElementSetAttributeValue(window, "AXMain", True)
        # macOS lets a background process hand focus over only through accessibility
        AX.AXUIElementSetAttributeValue(AX.AXUIElementCreateApplication(row["kCGWindowOwnerPID"]), "AXFrontmost", True)
        app = _app(row["kCGWindowOwnerPID"])
        if app is None:
            return 0
        app.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps)
        for _ in range(10):
            if _front_pid() == row["kCGWindowOwnerPID"]:
                return 1
            time.sleep(0.03)
        if app.bundleURL():     # macOS turned the polite request down: Launch Services may switch apps
            subprocess.run(["open", app.bundleURL().path()], capture_output=True, timeout=5)
        return 1

    BringWindowToTop = SetForegroundWindow

    def AttachThreadInput(self, *_):
        return 0        # Windows focus rule; nothing to unlock here

    def ShowWindow(self, hwnd, mode):
        window = _ax_window(hwnd)
        if window is None:
            return 0
        if mode == 6:
            return int(AX.AXUIElementSetAttributeValue(window, "AXMinimized", True) == 0)
        AX.AXUIElementSetAttributeValue(window, "AXMinimized", False)
        if mode == 3:
            _, _, (x, y, w, h), _ = self._screen_of(hwnd)
            return int(_move(window, x, y, w, h))
        return 1

    ShowWindowAsync = ShowWindow

    def IsIconic(self, hwnd):
        window = _ax_window(hwnd) if AX.AXIsProcessTrusted() else None
        return int(bool(window is not None and _ax_get(window, "AXMinimized")))

    def IsZoomed(self, hwnd):
        row = _row(hwnd)
        if not row:
            return 0
        _, _, (_, _, w, h), _ = self._screen_of(hwnd)
        bounds = row["kCGWindowBounds"]
        return int(abs(bounds["Width"] - w) < 12 and abs(bounds["Height"] - h) < 12)

    def GetWindowRect(self, hwnd, out):
        row = _row(hwnd)
        if not row:
            return 0
        b = row["kCGWindowBounds"]
        _set_rect(_out(out), b["X"], b["Y"], b["Width"], b["Height"])
        return 1

    def SetWindowPos(self, hwnd, after, x, y, w, h, flags):
        window = _ax_window(hwnd)
        return int(window is not None and _move(window, x, y, w, h))

    def PostMessageW(self, hwnd, message, *_):
        if message != WM_CLOSE:
            raise NotImplementedError(f"window message {message:#x} has no Mac version")
        window = _ax_window(hwnd)
        button = _ax_get(window, "AXCloseButton") if window is not None else None
        return int(button is not None and AX.AXUIElementPerformAction(button, "AXPress") == 0)

    def GetWindowLongW(self, hwnd, index):
        if index != GWL_EXSTYLE:
            raise NotImplementedError(f"GetWindowLongW({index}) has no Mac version")
        return 0        # tool windows are already left out by _rows()

    # monitors

    def _screen_of(self, hwnd):
        screens, row = _screens(), _row(hwnd)
        if row:
            b = row["kCGWindowBounds"]
            cx, cy = b["X"] + b["Width"] / 2, b["Y"] + b["Height"] / 2
            for screen in screens:
                x, y, w, h = screen[1]
                if x <= cx < x + w and y <= cy < y + h:
                    return screen
        return screens[0]

    def MonitorFromWindow(self, hwnd, _flags):
        return self._screen_of(hwnd)[0]

    def EnumDisplayMonitors(self, _dc, _clip, visit, data):
        for number, *_ in _screens():
            visit(number, None, None, data)
        return 1

    def GetMonitorInfoW(self, handle, out):
        handle, info = _handle(handle), _out(out)
        for number, full, work, main in _screens():
            if number == handle:
                _set_rect(info.rcMonitor, *full)
                _set_rect(info.rcWork, *work)
                info.dwFlags = int(main)
                if hasattr(info, "szDevice"):
                    info.szDevice = f"Display {number}"
                return 1
        return 0

    def GetSystemMetrics(self, index):
        boxes = [s[1] for s in _screens()]
        left, top = min(b[0] for b in boxes), min(b[1] for b in boxes)
        values = {0: boxes[0][2], 1: boxes[0][3], 76: left, 77: top,
                  78: max(b[0] + b[2] for b in boxes) - left, 79: max(b[1] + b[3] for b in boxes) - top}
        return int(values[index])

    # keys and mouse

    def keybd_event(self, vk, _scan, flags, _tag=0):
        up = bool(flags & 2)
        if vk == 0xE8:
            return      # Windows-only "unlock focus" key
        _require_accessibility()
        if vk in _MEDIA:
            for_state = 0xB if up else 0xA
            event = AppKit.NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
                AppKit.NSEventTypeSystemDefined, (0, 0), for_state << 8, 0, 0, None, 8, (_MEDIA[vk] << 16) | (for_state << 8), -1)
            _post(event.CGEvent())
            return
        (_held.discard if up else _held.add)(vk) if vk in _FLAGS else None
        code = _MODIFIER_KEYS.get(vk, _KEYS.get(vk))
        if code is None:
            raise NotImplementedError(f"key {vk:#x} has no Mac version")
        event = Quartz.CGEventCreateKeyboardEvent(None, code, not up)
        mask = 0
        for held in _held:
            mask |= _FLAGS[held]
        Quartz.CGEventSetFlags(event, mask)
        _post_key(event)
        time.sleep(0.008)       # apps drop a chord whose events all share one timestamp

    def SetCursorPos(self, x, y):
        _require_accessibility()
        _post(Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, (x, y), 0))
        return 1

    def GetCursorPos(self, out):
        point = _out(out)
        x, y = _cursor()
        if isinstance(point, ctypes.Array):     # Pilot passes two longs: .x on those was lost, so it read 0,0
            point[0], point[1] = int(x), int(y)
        else:
            point.x, point.y = int(x), int(y)
        return 1

    def mouse_event(self, flags, _x, _y, data, _tag=0):
        _require_accessibility()
        if flags & 0x0800:
            clicks = ctypes.c_int(int(data)).value // 120
            _post(Quartz.CGEventCreateScrollWheelEvent(None, Quartz.kCGScrollEventUnitLine, 1, clicks * 3))
            return
        kinds = {0x0002: (Quartz.kCGEventLeftMouseDown, 0), 0x0004: (Quartz.kCGEventLeftMouseUp, 0),
                 0x0008: (Quartz.kCGEventRightMouseDown, 1), 0x0010: (Quartz.kCGEventRightMouseUp, 1)}
        if flags & ~0x001E or not flags:
            raise NotImplementedError(f"mouse_event {flags:#x} has no Mac version")
        for bit, (kind, button) in kinds.items():
            if flags & bit:
                event = Quartz.CGEventCreateMouseEvent(None, kind, _cursor(), button)
                Quartz.CGEventSetIntegerValueField(event, Quartz.kCGMouseEventClickState, self._click_count(bit))
                _post(event)

    def _click_count(self, bit) -> int:
        global _last_down
        when, where, count = _last_down
        if bit in (0x0002, 0x0008):
            here = _cursor()
            again = time.monotonic() - when < 0.12 and abs(here[0] - where[0]) + abs(here[1] - where[1]) < 4
            count = count + 1 if again else 1
            _last_down = (time.monotonic(), here, count)
        return count or 1

    def GetAsyncKeyState(self, vk):
        code = _MODIFIER_KEYS.get(vk, _KEYS.get(vk))
        down = code is not None and Quartz.CGEventSourceKeyState(Quartz.kCGEventSourceStateHIDSystemState, code)
        return 0x8000 if down else 0

    def GetLastInputInfo(self, out):
        idle = Quartz.CGEventSourceSecondsSinceLastEventType(
            Quartz.kCGEventSourceStateHIDSystemState, Quartz.kCGAnyInputEventType)
        _out(out).dwTime = (_Kernel32().GetTickCount() - int(idle * 1000)) & 0xFFFFFFFF
        return 1

    def LockWorkStation(self):
        login = ctypes.CDLL("/System/Library/PrivateFrameworks/login.framework/Versions/Current/login")
        return int(login.SACLockScreenImmediate() == 0)


class _Kernel32:
    def GetTickCount(self):
        return int(time.monotonic() * 1000) & 0xFFFFFFFF

    def GetCurrentProcessId(self):
        return os.getpid()

    def GetCurrentThreadId(self):
        return 0

    def OpenProcess(self, _access, _inherit, pid):
        return _handle(pid)

    def QueryFullProcessImageNameW(self, handle, _flags, buffer, size):
        app = _app(_handle(handle))
        if app is None:
            return 0
        buffer.value = str(app.localizedName() or "")
        _out(size).value = len(buffer.value)
        return 1

    def CloseHandle(self, _handle_):
        return 1


class _Dwmapi:
    def DwmGetWindowAttribute(self, _hwnd, _attribute, out, _size):
        _out(out).value = 0     # "cloaked" windows are a Windows thing
        return 0


def _move(window, x, y, w, h) -> bool:
    point = AX.AXValueCreate(AX.kAXValueCGPointType, Quartz.CGPoint(x, y))
    size = AX.AXValueCreate(AX.kAXValueCGSizeType, Quartz.CGSize(w, h))
    # size, move, size: a window can refuse a size that would not fit where it currently is
    AX.AXUIElementSetAttributeValue(window, "AXSize", size)
    moved = AX.AXUIElementSetAttributeValue(window, "AXPosition", point) == 0
    return AX.AXUIElementSetAttributeValue(window, "AXSize", size) == 0 and moved


class _Library:
    def __init__(self, name: str, backend=None):
        self._name, self._backend = name, backend
        self._cache: dict[str, _Function] = {}

    def __getattr__(self, name: str) -> _Function:
        if name.startswith("__"):
            raise AttributeError(name)
        if name not in self._cache:
            function = getattr(self._backend, name, None)
            if function is None:
                def function(*_args, _name=f"{self._name}.{name}"):
                    raise NotImplementedError(f"{_name} has no Mac version yet")
            self._cache[name] = _Function(function)
        return self._cache[name]


class _WinDLLs:
    def __init__(self):
        self.user32 = _Library("user32", _User32())
        self.kernel32 = _Library("kernel32", _Kernel32())
        self.dwmapi = _Library("dwmapi", _Dwmapi())

    def __getattr__(self, name: str) -> _Library:
        if name.startswith("__"):
            raise AttributeError(name)
        library = _Library(name)
        setattr(self, name, library)
        return library


def install() -> None:
    windll = _WinDLLs()
    ctypes.windll = windll
    ctypes.WinDLL = lambda name, **_: getattr(windll, name.lower().removesuffix(".dll"))
    ctypes.WINFUNCTYPE = lambda *_types: (lambda function: function)    # our callers are Python too
    ctypes.get_last_error = lambda: 0
    ctypes.WinError = lambda *_: OSError("not on Windows")
    if not hasattr(ctypes, "HRESULT"):
        ctypes.HRESULT = ctypes.c_long
    load_all()


def load_all() -> None:
    """Look up every macOS name Halo uses once, on one thread. pyobjc finds them on first use, and two threads doing
    that together crashed the first request (KeyError: 'AXUIElementCopyAttributeValue')."""
    modules = {"AX": AX, "Quartz": Quartz, "AppKit": AppKit}
    for file in Path(__file__).parent.glob("*.py"):
        for module, name in re.findall(r"\b(AX|Quartz|AppKit)\.([A-Za-z]\w+)", file.read_text(encoding="utf-8")):
            getattr(modules[module], name, None)


def clipboard_get() -> str | None:
    text = AppKit.NSPasteboard.generalPasteboard().stringForType_(AppKit.NSPasteboardTypeString)
    return None if text is None else str(text)


def clipboard_set(text: str | None) -> None:
    board = AppKit.NSPasteboard.generalPasteboard()
    board.clearContents()
    if text:
        board.setString_forType_(text, AppKit.NSPasteboardTypeString)


def type_char(char: str) -> None:
    """One character as a key event, whatever the keyboard layout."""
    _require_accessibility()
    for down in (True, False):
        event = Quartz.CGEventCreateKeyboardEvent(None, 0, down)
        Quartz.CGEventKeyboardSetUnicodeString(event, len(char.encode("utf-16-le")) // 2, char)
        Quartz.CGEventSetFlags(event, 0)
        _post_key(event)


def trusted() -> bool:
    return bool(AX.AXIsProcessTrusted())


def missing_permission() -> str:
    """What still blocks app control, "" when nothing does. No Esc watch means no driving."""
    if not trusted():
        return "Accessibility"
    try:
        input_tap(lambda *_: None, False)
    except NeedsPermission:
        return "Input Monitoring"
    return ""


def ask_permission() -> None:
    """macOS shows its own "allow accessibility" box and puts this program in the list. Only the user can switch it on."""
    if AX.AXIsProcessTrustedWithOptions({AX.kAXTrustedCheckOptionPrompt: True}):
        Quartz.CGRequestListenEventAccess()     # Input Monitoring, for the Esc x3 stop


def drag(start, end) -> None:
    """Press at the pointer, pull to *end*, let go. Always lets go, even when something fails half way."""
    _require_accessibility()
    def send(kind, at):
        _post(Quartz.CGEventCreateMouseEvent(None, kind, at, 0))
    send(Quartz.kCGEventLeftMouseDown, start)
    try:
        time.sleep(0.08)
        for i in range(1, 25):
            send(Quartz.kCGEventLeftMouseDragged,
                 (start[0] + (end[0] - start[0]) * i / 24, start[1] + (end[1] - start[1]) * i / 24))
            time.sleep(0.015)
        time.sleep(0.08)
    finally:
        send(Quartz.kCGEventLeftMouseUp, end)


def show_desktop() -> bool:
    """Hide every other app. Unlike the Show Desktop key this never toggles back."""
    AppKit.NSWorkspace.sharedWorkspace().hideOtherApplications()
    script = 'tell application "Finder" to activate'
    return subprocess.run(["osascript", "-e", script], capture_output=True, timeout=10).returncode == 0


# accessibility tree, for click_ui.py (UI Automation on Windows)

_ROLES = {"AXButton": "button", "AXLink": "hyperlink", "AXMenuItem": "menuitem", "AXMenuBarItem": "menuitem",
          "AXRadioButton": "radiobutton", "AXCheckBox": "checkbox", "AXPopUpButton": "combobox", "AXComboBox": "combobox",
          "AXMenuButton": "splitbutton", "AXTextField": "edit", "AXTextArea": "edit", "AXStaticText": "text",
          "AXRow": "listitem", "AXCell": "listitem", "AXTab": "tabitem", "AXGroup": "group", "AXWindow": "window",
          "AXWebArea": "document", "AXImage": "image", "AXDisclosureTriangle": "treeitem"}


def _name(element) -> str:
    for attribute in ("AXTitle", "AXDescription", "AXValue", "AXHelp"):
        value = _ax_get(element, attribute)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def elements(hwnd, limit: int, seconds: float = 4.0) -> list[tuple[dict, object]]:
    """Named, visible controls of one window as (row, element). Password fields are left out."""
    window = _ax_window(hwnd)
    if window is None:
        return []
    app = AX.AXUIElementCreateApplication(_row(hwnd)["kCGWindowOwnerPID"])
    AX.AXUIElementSetAttributeValue(app, "AXManualAccessibility", True)     # Electron and Chrome build the tree on request
    frame, deadline = _ax_box(window), time.monotonic() + seconds
    found, stack, seen = [], [(window, 0)], 0
    while stack and seen < limit and time.monotonic() < deadline:
        element, depth = stack.pop()
        seen += 1
        if _ax_get(element, "AXSubrole") != "AXSecureTextField":
            name, box = _name(element), _ax_box(element)
            if name and box and box[2] >= 4 and box[3] >= 4 and frame and _overlaps(box, frame):
                role = str(_ax_get(element, "AXRole") or "")
                found.append(({"hwnd": _handle(hwnd), "name": name[:120], "type": _ROLES.get(role, role.removeprefix("AX").lower()),
                               "x": int(box[0]), "y": int(box[1]), "w": int(box[2]), "h": int(box[3])}, element))
        if depth < 40:      # web pages nest far deeper than Windows apps
            stack.extend((child, depth + 1) for child in reversed(_ax_get(element, "AXChildren") or []))
    return found


def _overlaps(a, b) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def press_element(hwnd, target: str, x: int, y: int, limit: int) -> bool:
    """AXPress the control with this name closest to (x, y). False if it has no press action."""
    needle = target.lower()
    hits = [(abs(r["x"] + r["w"] / 2 - x) + abs(r["y"] + r["h"] / 2 - y), i, e)
            for i, (r, e) in enumerate(elements(hwnd, limit)) if needle in r["name"].lower()]
    if not hits:
        return False
    return AX.AXUIElementPerformAction(min(hits, key=lambda hit: hit[:2])[2], "AXPress") == 0


def focused_element() -> tuple[dict, str] | None:
    if not AX.AXIsProcessTrusted():
        return None
    element = _ax_get(AX.AXUIElementCreateSystemWide(), "AXFocusedUIElement")
    box = _ax_box(element) if element is not None else None
    if not box or box[2] < 4:
        return None
    secure = _ax_get(element, "AXSubrole") == "AXSecureTextField"
    return {"x": int(box[0]), "y": int(box[1]), "w": int(box[2]), "h": int(box[3])}, "" if secure else _name(element)[:120]


# input watch, for killswitch.py (low-level hooks on Windows)

_VK_OF = {code: vk for vk, code in _KEYS.items()}


def input_tap(feed, mouse: bool):
    """Call feed(kind, vk, injected, tag) for every key (and click). Returns (run, stop); run() blocks its thread."""
    kinds = {Quartz.kCGEventKeyDown: "key_down", Quartz.kCGEventKeyUp: "key_up"}
    if mouse:
        kinds.update({Quartz.kCGEventLeftMouseDown: "mouse_down", Quartz.kCGEventRightMouseDown: "mouse_down",
                      Quartz.kCGEventOtherMouseDown: "mouse_down"})
    state: dict = {}

    def seen(_proxy, kind, event, _info):
        if kind in kinds:
            code = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode)
            source = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGEventSourceUnixProcessID)
            tag = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGEventSourceUserData)
            feed(kinds[kind], None if kinds[kind] == "mouse_down" else _VK_OF.get(code, 0), source != 0, tag)
        elif kind in (Quartz.kCGEventTapDisabledByTimeout, Quartz.kCGEventTapDisabledByUserInput):
            Quartz.CGEventTapEnable(state["tap"], True)
        return event

    mask = 0
    for kind in kinds:
        mask |= Quartz.CGEventMaskBit(kind)
    tap = Quartz.CGEventTapCreate(Quartz.kCGSessionEventTap, Quartz.kCGHeadInsertEventTap,
                                  Quartz.kCGEventTapOptionListenOnly, mask, seen, None)
    if tap is None:
        raise NeedsPermission("macOS Accessibility / Input Monitoring permission is off for the program that runs Halo")
    state["tap"] = tap

    def run(ready) -> None:
        state["loop"] = Quartz.CFRunLoopGetCurrent()
        source = Quartz.CFMachPortCreateRunLoopSource(None, tap, 0)
        Quartz.CFRunLoopAddSource(state["loop"], source, Quartz.kCFRunLoopCommonModes)
        Quartz.CGEventTapEnable(tap, True)
        ready()
        Quartz.CFRunLoopRun()
        Quartz.CGEventTapEnable(tap, False)

    def stop() -> None:
        if "loop" in state:
            Quartz.CFRunLoopStop(state["loop"])

    return run, stop
