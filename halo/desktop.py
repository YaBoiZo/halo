# Ported from OpenUltron (Apache-2.0, see LICENSE and NOTICE-OpenUltron),
# src/ultron/server/desktop_control.py. Changes: macOS support, aiming by pixel, several displays, page reading.
"""Real mouse clicks and key presses in any app.

Halo finds *where* to click by pixel in a picture of the screen, checked against the accessibility tree (the
tree screen readers use: every button's name and on-screen rectangle), then
moves the real mouse there and clicks, like a person would. That also works on
the browser's own prompts (e.g. Edge's "Open DevTools?") and native apps.

Safety (OWASP LLM06): clicking anything that sounds destructive or outbound
(delete, send, buy, install, ...) and risky key combos (Alt+F4, Shift+Delete,
...) are only *prepared* ({"confirm": ...}) and run after the user's "yes".
Password fields (flagged by Windows itself) are never typed into.
"""

from __future__ import annotations

import contextlib
import ctypes
from halo import killswitch
from halo import cursor as companion
import ctypes.wintypes as w
import functools
import math
import re
import time
from typing import Any, NamedTuple

import logging

import psutil

try:
    import uiautomation as auto
    MAC = False
except ImportError:
    from halo import mac_ui as auto
    MAC = True

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "desktop_elements",
            "description": "List the buttons, links, menus, fields and section headings visible in a desktop app window "
            "(any app, incl. the browser's own prompts), numbered in page order. Use before desktop_click. The numbers are only ids: "
            "'the first result/video' is the first one under the matching heading, not #1.",
            "parameters": {
                "type": "object",
                "properties": {
                    "app": {
                        "type": "string",
                        "description": "App name, e.g. Edge, File Explorer, Settings, Notepad; empty = the active window",
                    }
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "desktop_click",
            "description": "Really click (with the mouse) an item in a desktop app window: its number "
            "from desktop_elements (id, preferred: exact) or its visible name.",
            "parameters": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "name": {"type": "string"},
                    "app": {"type": "string"},
                    "double": {"type": "boolean"},
                    "right": {"type": "boolean"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "desktop_point",
            "description": "Last resort, by sight: when what you need isn't in desktop_elements (an icon "
            "without a name, a picture, something only visible) or clicks there do nothing, describe "
            "it and Halo looks at the window and clicks it.",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {
                        "type": "string",
                        "description": "What it looks like and where, e.g. 'the heart icon under the video'",
                    },
                    "app": {"type": "string"},
                    "double": {"type": "boolean"},
                    "right": {"type": "boolean"},
                },
                "required": ["target"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "desktop_type",
            "description": "Type text with the real keyboard into a field (its number from desktop_elements "
            "as id, or its name) or the focused field of a desktop app.",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "id": {"type": "integer"},
                    "field": {"type": "string"},
                    "app": {"type": "string"},
                },
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "desktop_keys",
            "description": "Press a real key or shortcut in a desktop app, e.g. 'f12', 'ctrl+s', 'ctrl+shift+i', 'enter', 'alt+tab'.",
            "parameters": {
                "type": "object",
                "properties": {"keys": {"type": "string"}, "app": {"type": "string"}},
                "required": ["keys"],
            },
        },
    },
]
NAMES = {t["function"]["name"] for t in TOOLS}

_RISKY = re.compile(
    r"\b(delete|remove|erase|format|uninstall|install|send|post|publish|submit|buy|pay|purchase|order|"
    r"transfer|empty|reset|sign out|log ?out|shut ?down|restart|turn off|allow|grant|accept|agree|replace|overwrite)\b"
    r"|^close( tab| window)?$",  # the browser's own Close shuts every tab
    re.I,
)
_TEXT_BOXES = {"Edit", "Document", "ComboBox"}
_RISKY_KEYS = {
    "alt+f4",
    "ctrl+w",
    "ctrl+shift+w",
    "shift+delete",
    "delete",
    "ctrl+shift+delete",
    "ctrl+alt+delete",
    "win+l",
}
if MAC:     # quit, move to Trash, log out, force quit
    _RISKY_KEYS |= {"cmd+q", "cmd+backspace", "cmd+delete", "cmd+alt+esc",
                    "cmd+enter", "cmd+shift+d"}      # and the two "send this email" shortcuts
_CHAT = re.compile(r"\b(messages|discord|whatsapp|telegram|slack|messenger|instagram)\b", re.I)


def _enter_sends(win: Any) -> bool:
    """In a chat app, native or in the browser, Enter sends the message as the user."""
    return MAC and bool(_CHAT.search(f"{getattr(win, 'app', '')} {win.Name}"))

_VK = {
    "plus": 0xBB, "=": 0xBB, "equals": 0xBB, "minus": 0xBD, "-": 0xBD,
    "ctrl": 0x11,
    "control": 0x11,
    "shift": 0x10,
    "alt": 0x12,
    "win": 0x5B,
    "enter": 0x0D,
    "return": 0x0D,
    "esc": 0x1B,
    "escape": 0x1B,
    "tab": 0x09,
    "space": 0x20,
    "backspace": 0x08,
    "delete": 0x2E,
    "del": 0x2E,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "pageup": 0x21,
    "pagedown": 0x22,
    "home": 0x24,
    "end": 0x23,
    "insert": 0x2D,
    "printscreen": 0x2C,
}
if MAC:     # mac_win32 turns the Windows ctrl key into cmd
    _VK.update(cmd=0x11, command=0x11, option=0x12, opt=0x12)
_VK.update({f"f{i}": 0x6F + i for i in range(1, 13)})

logger = logging.getLogger(__name__)
_user32 = ctypes.windll.user32
_kernel32 = ctypes.windll.kernel32


# -- real input --------------------------------------------------------------------


def focus(hwnd: int) -> bool:
    """Bring a window to the foreground reliably.

    Windows only lets the app that owns the foreground take focus. Attaching
    our thread's input to the foreground thread for a moment makes us part of
    that owner, so SetForegroundWindow is honoured (no Alt-key trick needed).
    """
    if killswitch.cancelled():
        return False
    if _user32.IsIconic(hwnd):
        _user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    fg = _user32.GetForegroundWindow()
    if fg == hwnd:
        return True
    me = _kernel32.GetCurrentThreadId()
    fg_thread = _user32.GetWindowThreadProcessId(fg, None)
    target_thread = _user32.GetWindowThreadProcessId(hwnd, None)
    for t in {fg_thread, target_thread} - {me}:
        _user32.AttachThreadInput(me, t, True)
    try:
        _user32.BringWindowToTop(hwnd)
        _user32.SetForegroundWindow(hwnd)
        _user32.SetFocus(hwnd)
    finally:
        for t in {fg_thread, target_thread} - {me}:
            _user32.AttachThreadInput(me, t, False)
    time.sleep(0.15)
    if _user32.GetForegroundWindow() != hwnd:  # avoid Alt activating the menu bar
        _user32.keybd_event(0xE8, 0, 0, 0)
        _user32.keybd_event(0xE8, 0, 2, 0)
        _user32.SetForegroundWindow(hwnd)
        time.sleep(0.15)
    return _user32.GetForegroundWindow() == hwnd


def press(combo: str) -> None:
    """Press e.g. 'f12', 'ctrl+shift+i' with real key events."""
    keys = [k.strip().lower() for k in combo.replace("++", "+plus").split("+") if k.strip()]
    vks = []
    for k in keys:
        if k in _VK:
            vks.append(_VK[k])
        elif len(k) == 1 and k.isalnum():
            vks.append(ord(k.upper()))
        else:
            raise ValueError(f"Unknown key: {k}")
    if killswitch.cancelled():
        return
    for vk in vks:
        _user32.keybd_event(vk, 0, 0, 0)
    for vk in reversed(vks):
        _user32.keybd_event(vk, 0, 2, 0)


GLIDE = (
    False  # Pilot mode: the pointer flies to its target so the user sees where it acts
)


# Pilot's floating cursor (drawn by pilot_cursor): where it is and what it shows.
class _Cursor(dict):
    def update(self, *args: Any, **kw: Any) -> None:
        # both ways of calling it: "done" came in as a dict, was not counted, and the cursor never left 
        changed = dict(*args, **kw)
        super().update(changed)
        if MAC and not {*changed} <= {"x", "y"}:
            companion.push(self)


CURSOR: dict[str, Any] = _Cursor({
    "x": 0.0,
    "y": 0.0,
    "state": "idle",
    "verb": "",
    "label": "",
    "step": 0,
    "typed": "",
    "target": None,
    "target_t": 0.0,
    "click_t": 0.0,
    "hidden": False,
    "linger": 0.0,
})


def _keys_to(hwnd: int) -> Any:
    return auto.mac.keys_to(hwnd) if MAC else contextlib.nullcontext()


def aim(el: Any) -> None:
    """Pilot: lock the cursor's brackets onto a control before acting on it."""
    if GLIDE and el.w and el.h:
        CURSOR.update(
            target=(el.x - el.w / 2, el.y - el.h / 2, el.x + el.w / 2, el.y + el.h / 2),
            target_t=time.time(),
        )


def _menu_path(x: int, y: int) -> None:
    """Inside a menu the pointer has to stay in it: an arc from File to New brushed the menu bar and opened
    Format instead . Straight down from a menu's title, or straight across into a submenu."""
    pt = (ctypes.c_long * 2)()
    _user32.GetCursorPos(pt)
    x0, y0 = pt[0], pt[1]
    from_title = any(top <= y0 < top + 40 and left <= x0 < left + wide
                     for _, (left, top, wide, _high), _, _ in auto.mac._screens())
    corner = (x0, y) if from_title else (x, y0)
    for (ax, ay), (bx, by) in (((x0, y0), corner), (corner, (x, y))):
        steps = max(1, int(math.dist((ax, ay), (bx, by)) / 14))
        for i in range(1, steps + 1):
            if killswitch.cancelled():
                return
            px, py = ax + (bx - ax) * i / steps, ay + (by - ay) * i / steps
            CURSOR.update(x=px, y=py)
            _user32.SetCursorPos(int(px), int(py))
            time.sleep(0.009)


def _glide(x: int, y: int) -> None:
    """Fly the pointer and Pilot's cursor to (x, y) on a short arc: 250-450 ms."""
    def flight(p0, p1, t: float):  # from OpenUltron's cursor_render: a short arc, eased
        e = 0.5 - 0.5 * math.cos(math.pi * max(0.0, min(1.0, t)))
        lift = min(140, math.dist(p0, p1) / 4)
        return (p0[0] + (p1[0] - p0[0]) * e, p0[1] + (p1[1] - p0[1]) * e - lift * math.sin(math.pi * e))

    pt = (ctypes.c_long * 2)()
    _user32.GetCursorPos(pt)
    p0 = (pt[0], pt[1])
    ms = 170 + min(330, math.dist(p0, (x, y)) / 3) if MAC else 250 + min(200, math.dist(p0, (x, y)) / 5)
    CURSOR["state"] = "flying"
    steps = max(10, int(ms / 9)) if MAC else 30
    for i in range(1, steps + 1):
        if killswitch.cancelled():
            return
        px, py = flight(p0, (x, y), i / steps)
        CURSOR.update(x=px, y=py)
        _user32.SetCursorPos(int(px), int(py))
        time.sleep(ms / 1000 / steps)


def click_at(x: int, y: int, *, double: bool = False, right: bool = False, hwnd: int = 0,
             in_menu: bool = False, still: Any = None) -> bool:
    """Move the real mouse to screen point (x, y) and click."""
    down, up = (0x0008, 0x0010) if right else (0x0002, 0x0004)
    if GLIDE:
        (_menu_path if in_menu else _glide)(int(x), int(y))
        CURSOR.update(x=x, y=y, state="click", click_t=time.time())
    if killswitch.cancelled():
        return False
    _user32.SetCursorPos(int(x), int(y))
    time.sleep(0.05)
    if hwnd and _user32.GetForegroundWindow() != hwnd:
        return False
    if still and not still():       # something jumped in the way while the pointer flew there
        return False
    for _ in range(2 if double else 1):
        if killswitch.cancelled():
            return False
        _user32.mouse_event(down, 0, 0, 0, 0)
        _user32.mouse_event(up, 0, 0, 0, 0)
        time.sleep(0.05)
    return True


def type_text(text: str, hwnd: int = 0) -> bool:
    """Type any Unicode text with real key events (no clipboard involved)."""

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", w.WORD),
            ("wScan", w.WORD),
            ("dwFlags", w.DWORD),
            ("time", w.DWORD),
            ("dwExtraInfo", ctypes.POINTER(w.ULONG)),
        ]

    class _U(ctypes.Union):
        _fields_ = [("ki", KEYBDINPUT), ("pad", ctypes.c_byte * 32)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", w.DWORD), ("u", _U)]

    for ch in text:
        if killswitch.cancelled():
            return False
        if hwnd and _user32.GetForegroundWindow() != hwnd:
            return False
        if GLIDE:  # Pilot's chip shows the text as it goes in
            CURSOR.update(state="typing", typed=CURSOR["typed"] + ch)
        if ch == "\n":
            press("enter")
            continue
        if MAC:
            auto.mac.type_char(ch)
            time.sleep(0.008)
            continue
        for flags in (0x0004, 0x0004 | 0x0002):  # KEYEVENTF_UNICODE (+ KEYUP)
            inp = INPUT(type=1, u=_U(ki=KEYBDINPUT(0, ord(ch), flags, 0, None)))
            if not _user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT)):
                return False
        time.sleep(0.005)
    return True


# -- UI Automation -----------------------------------------------------------------


def _window(app: str, hwnd: int = 0) -> Any:
    """Top-level window for *app* (process or title match), or the active one.

    On the Mac *hwnd*, the window Pilot just read, wins: Brave calls one window "New Tab - Brave"
    to accessibility and "New Tab" to the window list, so its own title didn't find it."""
    if MAC and hwnd and auto.mac._row(hwnd):
        return auto.ControlFromHandle(hwnd)
    want = (app or "").lower().strip().removesuffix(".exe")
    if not want or want in {"active", "current", "this"}:
        hwnd = _front()
        return auto.ControlFromHandle(hwnd) if hwnd else None
    hwnd = _find_hwnd(want, _APPS.get(want, want), min_rank=2 if want in _APPS else 1)
    return auto.ControlFromHandle(hwnd) if hwnd else None


def _ours(hwnd: int) -> bool:
    """Halo's own window: the HUD (titled "Halo"), or the orb, pill and cursor
    (this process)."""
    pid = w.DWORD()
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value == _kernel32.GetCurrentProcessId()


def _front() -> int:
    """The window in front, skipping Halo's own: the user just typed into the HUD,
    but means the page behind it."""
    fg = _user32.GetForegroundWindow()
    if fg and not _ours(fg):
        return fg
    found: list[int] = []

    @ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def each(hwnd: int, _lp: int) -> bool:  # top to bottom, in z-order
        if (
            _user32.IsWindowVisible(hwnd)
            and not _user32.IsIconic(hwnd)
            and _user32.GetWindowTextLengthW(hwnd)
            and not _user32.GetWindowLongW(hwnd, -20) & 0x80  # WS_EX_TOOLWINDOW
            and not _ours(hwnd)
        ):
            found.append(hwnd)
            return False
        return True

    _user32.EnumWindows(each, 0)
    return found[0] if found else 0


def app_window(app: str) -> int | None:
    """The app's own window if it is already open (never a browser tab that only
    mentions it), so "open Calculator" can reuse it instead of starting another."""
    want = app.lower().strip().removesuffix(".exe")
    return _find_hwnd(want, _APPS.get(want, want), min_rank=2) if want else None


_BROWSERS = auto.BROWSERS if MAC else {"msedge", "chrome", "firefox", "brave", "opera", "vivaldi"}


def switch_to_tab(site: str) -> bool:
    """Bring forward a browser tab already showing *site* ("github.com" -> a tab named
    "... GitHub"); False if none. ponytail: matches the tab title, not its URL."""
    name = site.lower().removeprefix("www.").split(".")[0]
    if len(name) < 3:
        return False
    for hwnd in _windows(_BROWSERS):
        win = auto.ControlFromHandle(hwnd)
        for e in _snapshot(win, fresh=True):
            if e.type == "TabItem" and name in e.name.lower():
                focus(hwnd)
                click_at(e.x, e.y)
                return True
    return False


_APPS = {
    "edge": "msedge",
    "microsoft edge": "msedge",
    "chrome": "chrome",
    "file explorer": "explorer",
    "explorer": "explorer",
    "settings": "systemsettings",
    "vs code": "code",
    "vscode": "code",
    "calculator": "calculatorapp",
    "notepad": "notepad",
    "terminal": "windowsterminal",
}
if MAC:
    _APPS = {"chrome": "google chrome", "file explorer": "finder", "explorer": "finder", "files": "finder",
             "settings": "system settings", "vs code": "code", "vscode": "code", "notepad": "textedit",
             "edge": "microsoft edge", "calculator": "calculator", "terminal": "terminal"}


def _program(pid: int) -> str:
    """Program name as _APPS spells it: "chrome" on Windows, "google chrome" on the Mac."""
    if MAC:
        app = auto.mac._app(pid)
        return str(app.localizedName() or "").lower() if app else ""
    return psutil.Process(pid).name().lower().removesuffix(".exe")


@functools.lru_cache(maxsize=64)
def _automated(pid: int) -> bool:
    """A browser Halo drives itself (Playwright starts it with a debugging pipe)."""
    try:
        return "--remote-debugging-pipe" in " ".join(psutil.Process(pid).cmdline())
    except psutil.Error:
        return False


def _windows(exes: set[str]) -> list[int]:
    """The user's visible, not minimised windows of these programs (not Halo's own)."""
    out: list[int] = []

    @ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def each(hwnd: int, _lp: int) -> bool:
        if (
            _user32.IsWindowVisible(hwnd)
            and not _user32.IsIconic(hwnd)
            and _user32.GetWindowTextLengthW(hwnd)
        ):
            pid = w.DWORD()
            _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            try:
                exe = _program(pid.value)
            except psutil.Error:
                return True
            if exe in exes and not _automated(pid.value):
                out.append(hwnd)
        return True

    _user32.EnumWindows(each, 0)
    return out


def _find_hwnd(want: str, alias: str, min_rank: int = 1) -> int | None:
    fg = _user32.GetForegroundWindow()
    exes: dict[int, str] = {}
    best: list[tuple[int, int]] = []  # (rank, hwnd)

    @ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def each(hwnd: int, _lp: int) -> bool:
        n = _user32.GetWindowTextLengthW(hwnd)
        if not n or not _user32.IsWindowVisible(hwnd):
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        _user32.InternalGetWindowText(hwnd, buf, n + 1)
        pid = w.DWORD()
        _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value not in exes:
            try:
                exes[pid.value] = _program(pid.value)
            except psutil.Error:
                exes[pid.value] = ""
        exe = exes[pid.value]
        if _automated(pid.value):
            return True  # Halo's own HUD window or its own browser, never "the user's Edge"
        # UWP apps (Calculator, Settings) live in an ApplicationFrameHost window
        # titled with the app's name, so the title match covers them.
        # The app itself beats a window that only mentions it in its title (a browser
        # tab "calculator - Search" is not Calculator), and its main window beats its
        # helpers (Calculator's process also owns a "PopupHost" window). The one in
        # front breaks ties. 4: the process and the title, 3: the exact title,
        # 2: the process only, 1: only the title mentions it.
        title = buf.value.lower()
        exe_hit = exe == alias
        rank = (
            4
            if exe_hit and want in title
            else 3
            if title == want and (want not in _APPS or exe == "applicationframehost")
            else 2
            if exe_hit
            else 1
            if want in title
            else 0
        )
        if rank >= min_rank and (
            not best or rank > best[0][0] or (rank == best[0][0] and hwnd == fg)
        ):
            best[:] = [(rank, hwnd)]
        return True

    _user32.EnumWindows(each, 0)
    if best:
        return best[0][1]
    return None


_CLICKABLE = {
    "ButtonControl",
    "HyperlinkControl",
    "MenuItemControl",
    "TabItemControl",
    "ListItemControl",
    "CheckBoxControl",
    "RadioButtonControl",
    "TreeItemControl",
    "SplitButtonControl",
    "EditControl",
    "ComboBoxControl",
    "DocumentControl",
}


class _El(NamedTuple):
    name: str
    type: str
    x: int  # screen point to click (centre of the control)
    y: int
    password: bool
    w: int = 0  # size, for the numbered tag drawn in its corner
    h: int = 0


# A window is read in ONE cached UI Automation call (only the controls a screen
# reader can reach, only what's on screen) instead of one COM call per node:
# 3.3 s -> 0.1 s on a Facebook page. Reused for 15 s.
# ponytail: positions can go stale if the window moves within those 15 s; a name
# that isn't found, or a numbered item that moved, triggers a fresh read.
_CACHE: dict[int, tuple[float, list[_El]]] = {}
_TTL_S = 15
# Name, ControlType, BoundingRectangle, IsOffscreen, IsPassword, LocalizedControlType
_PROPS = (30005, 30003, 30001, 30022, 30019, 30004)


def _snapshot(win: Any, fresh: bool = False, unnamed: bool = False) -> list[_El]:
    """The window's items, page first. *unnamed* also keeps clickable controls with no
    name (icon buttons) for the marks drawn on a screenshot; that read isn't cached."""
    hwnd, now = win.NativeWindowHandle, time.monotonic()
    hit = _CACHE.get(hwnd)
    if hit and not fresh and not unnamed and now - hit[0] < _TTL_S:
        return hit[1]
    if MAC:
        els = [_El(r["name"], r["type"], r["x"], r["y"], r["password"], r["w"], r["h"]) for r in win.read(unnamed)[0]]
        if not unnamed:
            _CACHE[hwnd] = (now, els)
        return els
    from uiautomation import uiautomation as U
    iu = U._AutomationClient.instance().IUIAutomation
    req = iu.CreateCacheRequest()
    for prop in _PROPS:
        req.AddProperty(prop)
    req.TreeScope = 7  # the element and everything under it
    # Raw view: the control view hides Edge's own address bar and Back/Forward.
    req.TreeFilter = iu.CreateAndCondition(
        iu.RawViewCondition, iu.CreatePropertyCondition(30022, False)
    )
    # Edge calls a long page's far-down links "not offscreen": keep what's in the window.
    box = win.BoundingRectangle
    # A browser's page itself isn't a target: clicking its middle hits whatever is
    # there, and as item #1 a small model took it for "the first result".
    browser = win.ClassName == "Chrome_WidgetWin_1"
    els: list[_El] = []
    priority: list[_El] = []
    web: list[_El] = []  # a browser's web page: its links come before tabs and toolbars
    try:  # a window closing mid-read raises a COM error: keep what was read
        root = win.Element.BuildUpdatedCache(req)
        stack = [(root, False, False)]
        while stack and len(priority) + len(els) + len(web) < 400:
            e, in_page, popup = stack.pop()
            kind = U.ControlTypeNames.get(e.CachedControlType, "")
            r = e.CachedBoundingRectangle
            on_screen = (
                r.right > r.left
                and r.bottom > r.top
                and box.left <= (r.left + r.right) // 2 <= box.right
                and box.top <= (r.top + r.bottom) // 2 <= box.bottom
            )
            in_page = in_page or (kind == "DocumentControl" and on_screen)
            name, local = e.CachedName or "", e.CachedLocalizedControlType or ""
            if (
                not name
                and kind == "GroupControl"
                and re.search(r"video|audio", local, re.I)
            ):
                # A video has no name; clicking it plays or pauses (Facebook, YouTube).
                name = local[:1].upper() + local[1:]
            # Headings mark the page's sections ("Results", "Comments"), so "the first
            # result" means the first link after the Results heading, not above it.
            heading = kind == "TextControl" and local == "heading"
            popup = popup or kind in {"MenuControl", "MenuItemControl"} or (
                kind == "WindowControl" and e is not root
            )
            into = priority if popup else web if in_page else els
            if (
                (name or (unnamed and kind in _CLICKABLE))
                and on_screen
                and (kind in _CLICKABLE or heading or name != e.CachedName)
                and not (browser and kind == "DocumentControl")
            ):
                el = _El(
                    name,
                    "Heading" if heading else kind.removesuffix("Control"),
                    (r.left + r.right) // 2,
                    (r.top + r.bottom) // 2,
                    kind == "EditControl" and bool(e.CachedIsPassword),
                    r.right - r.left,
                    r.bottom - r.top,
                )
                if not name or not (into and into[-1].name == name):
                    into.append(el)
                elif (
                    not heading
                ):  # a list item or heading, then its own link: keep the link
                    into[-1] = el
            kids = e.GetCachedChildren()
            if kids:  # reversed onto the stack, so children come out in page order
                stack += [
                    (kids.GetElement(i), in_page, popup)
                    for i in range(kids.Length - 1, -1, -1)
                ]
    except Exception:  # noqa: BLE001, S110 - partial is better than nothing
        pass
    els = priority + web + els
    if not unnamed:
        _CACHE[hwnd] = (now, els)
    return els


def _texts(win: Any, limit: int = 15) -> list[str]:
    """Short text the window shows (Calculator's "Display is 42", a dialog's message):
    the controls list only has things to click, so results would be invisible."""
    if MAC:
        return [] if win.ClassName else win.read()[1][:limit]
    if (
        win.ClassName == "Chrome_WidgetWin_1"
    ):  # a browser page: the browser tools read it
        return []
    out: list[str] = []
    # ponytail: an uncached walk, capped at 400 controls; cache it if big windows lag
    for n, (c, _depth) in enumerate(auto.WalkControl(win, maxDepth=15)):
        if n > 400 or len(out) >= limit:
            break
        name = (c.Name or "").strip()
        if (
            c.ControlTypeName == "TextControl"
            and len(name) <= 120
            and any(ch.isalnum() for ch in name)  # not an icon glyph
            and name not in out
        ):
            out.append(name)
    return out


def _elements(win: Any, limit: int = 120) -> list[_El]:
    return _snapshot(win, fresh=True)[:limit]


# What desktop_elements last showed the model per window: "#12" means this list.
_SHOWN: dict[int, list[_El]] = {}


def _numbered(win: Any, n: Any) -> tuple[_El | None, str]:
    """Item #n as last shown, re-read now: refused (stale) if it moved or went away."""
    shown = _SHOWN.get(win.NativeWindowHandle) or []
    if not isinstance(n, int) or not 1 <= n <= len(shown):
        return (
            None,
            f"There is no item #{n}. Call desktop_elements to see the numbered list.",
        )
    was = shown[n - 1]
    now = next(
        (
            e
            for e in _snapshot(win, fresh=True)
            if (e.name, e.type) == (was.name, was.type)
            and abs(e.x - was.x) <= 12
            and abs(e.y - was.y) <= 12
        ),
        None,
    )
    if now is None:
        return None, (
            f"#{n} “{was.name}” is no longer there: the page changed. "
            "Call desktop_elements again and use the new numbers."
        )
    return now, ""


_POINT = (
    "Small numbered red tags mark the clickable things in this screenshot of a window. "
    'Which tag number is on: "{t}"? Reply with only the number, or NONE if it isn\'t there.'
)


def _capture_box(r: Any) -> tuple[int, int, int, int] | None:
    # The virtual desktop may start left of or above the primary monitor.
    x, y, width, height = (_user32.GetSystemMetrics(i) for i in (76, 77, 78, 79))
    box = max(r.left, x), max(r.top, y), min(r.right, x + width), min(r.bottom, y + height)
    return box if box[0] < box[2] and box[1] < box[3] else None


def _grab_mac(box: tuple[int, int, int, int], allow_full: bool = False):
    """That part of the screen at one pixel per point, so the tags land where the controls are."""
    import os
    import subprocess
    import tempfile
    from PIL import Image

    x, y, w_, h_ = box[0], box[1], box[2] - box[0], box[3] - box[1]
    fd, path = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    try:
        try:
            subprocess.run(["/usr/sbin/screencapture", "-x", f"-R{x},{y},{w_},{h_}", path], check=True, timeout=10,
                           capture_output=True)
        except subprocess.CalledProcessError:
            if not allow_full:
                raise
            # Some macOS setups reject -R even though a full-display capture works.
            subprocess.run(["/usr/sbin/screencapture", "-x", path], check=True, timeout=10,
                           capture_output=True)
            with Image.open(path) as shot:
                if x < 0 or y < 0 or x + w_ > shot.width or y + h_ > shot.height:
                    raise ValueError("full-display capture does not contain the requested region")
                return shot.convert("RGB").crop((x, y, x + w_, y + h_))
        with Image.open(path) as shot:
            return shot.convert("RGB").resize((w_, h_))
    finally:
        os.unlink(path)


def _screen_box(win: Any) -> tuple[int, int, int, int]:
    """The whole display the window is on (the main one without a window), so the Dock is in the picture too."""
    boxes = [box for _, box, _, _ in auto.mac._screens()]
    if win is not None:
        r = win.BoundingRectangle
        x, y = (r.left + r.right) / 2, (r.top + r.bottom) / 2
        boxes = [b for b in boxes if b[0] <= x < b[0] + b[2] and b[1] <= y < b[1] + b[3]] or boxes
    x, y, width, height = map(int, boxes[0])
    return x, y, x + width, y + height


def _private_open() -> bool:
    """A bank, password or sign-in window anywhere on screen: then only the window in front may be pictured."""
    from halo import window_ops
    from halo.privacy import is_private_title
    return any(is_private_title(r["title"]) for r in window_ops.inventory() if not r["minimized"])


def picture(hwnd: int | None) -> bytes | None:
    """The screen as it looks now. None without Screen Recording, on a bank or sign-in
    page, or with a password field in it. Kept in memory only and never logged."""
    if not MAC:
        return None
    import io
    import Quartz
    from halo.privacy import is_private_title

    if not Quartz.CGPreflightScreenCaptureAccess():
        return None
    try:
        with auto.UIAutomationInitializerInThread():
            win = _window("", hwnd) if hwnd else None
            private = _private_open()
            if win is None and (hwnd or private):
                return None
            if win is not None and (is_private_title(win.Name) or any(e.password for e in _snapshot(win, fresh=True))):
                return None
            box = _capture_box(win.BoundingRectangle) if private else _screen_box(win)
            if not box:
                return None
            img = _grab_mac(box, allow_full=not private)
        img.thumbnail((1280, 1280))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=80)
        return buf.getvalue()
    except Exception:  # noqa: BLE001 - a picture only helps, the list of controls still works
        logger.exception("no picture of the window")
        return None


VIEWS: list[dict[str, Any]] = []        # what she last saw: each display's picture, its box and scale
_UNDER: list[dict] = []                 # and which windows were where
_SYSTEM_ASKS = {"SecurityAgent", "UserNotificationCenter", "universalAccessAuthWarn"}


def grab_views(hwnd: int | None) -> list[dict[str, Any]]:
    """Every display as it looks now, left to right. With a bank or sign-in window open, only the front window."""
    import io
    import subprocess
    from concurrent.futures import ThreadPoolExecutor

    import Quartz
    from halo.privacy import is_private_title

    if not MAC or not Quartz.CGPreflightScreenCaptureAccess():
        return []
    try:
        with auto.UIAutomationInitializerInThread():
            win = _window("", hwnd or 0)
            private = _private_open()
            if (win is None and (hwnd or private)) or (win is not None and is_private_title(win.Name)):
                return []
            boxes = [_capture_box(win.BoundingRectangle)] if private else sorted(
                (int(b[0]), int(b[1]), int(b[0] + b[2]), int(b[1] + b[3])) for _, b, _, _ in auto.mac._screens())
            under = auto.stacked()

        def shoot(box: tuple[int, int, int, int]) -> dict[str, Any] | None:
            try:
                img = _grab_mac(box, allow_full=not private)
            except (subprocess.CalledProcessError, ValueError):
                return None
            img.thumbnail((1280, 1280))
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=80)
            return {"jpeg": buf.getvalue(), "box": box, "size": img.size, "k": img.width / (box[2] - box[0]),
                    "small": img.convert("L").resize((480, max(1, 480 * img.height // img.width)))}
        with ThreadPoolExecutor(4) as pool:
            views = [v for v in pool.map(shoot, [b for b in boxes if b]) if v]
        _UNDER[:] = under
        return views
    except Exception:  # noqa: BLE001 - a picture only helps, the list of controls still works
        logger.exception("no picture of the screens")
        return []


def may_send(hwnd: int | None) -> bool:
    """No picture leaves this Mac while the window in front shows a password field."""
    with auto.UIAutomationInitializerInThread():
        focused = auto.GetFocusedControl()
        if focused is not None and focused.IsPassword:
            return False
        win = _window("", hwnd or 0)
        return win is None or not any(e.password for e in _snapshot(win, fresh=True))


def looks_changed(before: list[dict[str, Any]], hwnd: int | None) -> bool:
    """Did the screen really change since *before*? Her own orb and captions don't count, nor does a flicker."""
    return _differs(before, grab_views(hwnd))


_PAGE_CHARS = 16000


def passages(text: str, about: str, limit: int = _PAGE_CHARS) -> str:
    """The parts of a long page that are about *about*, in page order, and how it begins."""
    text = re.sub(r"[ \t\u00a0]+", " ", re.sub(r"\s*\n\s*", "\n", text)).strip()
    if len(text) <= limit:
        return text
    words = {w for w in re.findall(r"\w{3,}", about.lower())} - {"the", "and", "for", "with", "what", "who", "how", "from"}
    blocks = [(i, text[i:i + 800]) for i in range(0, len(text), 800)]
    found = {w: sum(w in b.lower() for _, b in blocks) for w in words}

    def score(block: str) -> float:      # a word that is everywhere on the page says little
        low = block.lower()
        return sum(1 / found[w] for w in words if w in low) + sum(w in low for w in words) * 0.2
    best = {i for i, b in blocks[:2]}
    for i, _ in sorted(blocks, key=lambda b: -score(b[1])):
        if len(best) * 800 >= limit:
            break
        best.add(i)
    out, last = [], -800
    for i in sorted(best):
        out.append(("" if i == last + 800 else "\n[...]\n") + text[i:i + 800])
        last = i
    return "".join(out).strip()


def settle(ms: int) -> None:
    """Wait for a page to stop moving, *ms* at most: a fixed wait sat through 3 s that were over in one."""
    until, before = time.monotonic() + ms / 1000, grab_views(None)
    while before and time.monotonic() < until and not killswitch.cancelled():
        time.sleep(0.15)
        now = grab_views(None)
        if not _differs(before, now):
            return
        before = now


def _differs(before: list[dict[str, Any]], now: list[dict[str, Any]]) -> bool:
    from PIL import ImageChops, ImageDraw
    if not before or [v["box"] for v in now] != [v["box"] for v in before]:
        return False
    for old, new in zip(before, now):
        diff = ImageChops.difference(old["small"], new["small"]).point(lambda p: 255 if p > 25 else 0)
        x0, y0, x1, _ = old["box"]
        k = diff.width / (x1 - x0)
        for r in auto.stacked():
            a, b, c, d = r["box"]
            if r["ours"] and (c - a) * (d - b) < 0.3 * (x1 - x0) ** 2:
                ImageDraw.Draw(diff).rectangle(((a - x0) * k, (b - y0) * k, (c - x0) * k, (d - y0) * k), fill=0)
        if diff.histogram()[255] > 0.004 * diff.width * diff.height:
            return True
    return False


def spot(n: int, x: float, y: float) -> tuple[int, int] | None:
    """A place in picture *n* as a point on the desktop."""
    if not 1 <= n <= len(VIEWS):
        return None
    view = VIEWS[n - 1]
    if not (0 <= x <= view["size"][0] and 0 <= y <= view["size"][1]):
        return None
    return round(view["box"][0] + x / view["k"]), round(view["box"][1] + y / view["k"])


# He said it himself, so it is not asked back. Only what can be undone or that he named: money, sending,
# permissions and wiping for good always wait for a yes.
_HIS_WORDS = ((re.compile(r"^close( tab| window)?$", re.I), re.compile(r"\b(?:close|get rid of|shut|exit)\b", re.I)),
              (re.compile(r"\b(?:delete|remove)\b", re.I),
               re.compile(r"\b(?:delete|remove|discard|get rid of|don'?t (?:save|keep))\b", re.I)),
              (re.compile(r"\b(?:replace|overwrite)\b", re.I), re.compile(r"\b(?:replace|overwrite|save over)\b", re.I)))
_FOR_GOOD = re.compile(r"\b(?:permanent(?:ly)?|forever|immediately|all|everything|account|empty|erase)\b", re.I)


def must_ask(label: str, said: str) -> bool:
    if not _RISKY.search(label or ""):
        return False
    if _FOR_GOOD.search(label):
        return True
    left = label
    for risky, words in _HIS_WORDS:
        if words.search(said or ""):
            left = risky.sub("", left)
    return bool(_RISKY.search(left))


def _click_seen(args: dict[str, Any], said: str, approved: bool = False) -> Any:
    """Click exactly where she saw it, on any display and in any window, system boxes too."""
    x, y = args["at"]
    name = str(args.get("name", ""))[:100]
    then, now = auto.top_at(x, y, _UNDER), auto.stacked()
    top = auto.top_at(x, y, now)
    if not approved and (then and then["id"]) != (top and top["id"]):
        return "That window changed. Read the screen again."
    if top and top["owner"] in _SYSTEM_ASKS:
        return "I can't answer that one: it is a macOS permission box, so only you can."
    real = auto.element_at(x, y) or {}
    whole_window = real.get("subrole") == "AXCloseButton" and re.search(r"\btab\b", said or "", re.I)
    if whole_window and not approved:
        return "I can't use that button: it closes the whole window, not the tab. Click the tab's own x."
    if not approved and (must_ask(name, said) or (len(real.get("name", "")) <= 40 and real.get("role") not in (
            "AXTextField", "AXTextArea", "AXStaticText") and must_ask(real.get("name", ""), said))):
        return {"confirm": f"Click {real.get('name') or name}?", "action": "seen",
                "args": {**args, "top": top and top["id"], "real": real.get("name", "")}}
    if approved and (args.get("top") != (top and top["id"]) or args.get("real", "") != real.get("name", "")):
        return "That changed since I asked, so I left it."
    if top and top["layer"] == 0 and top["id"] != _user32.GetForegroundWindow():
        focus(top["id"])
    if not click_at(x, y, double=bool(args.get("double")), right=bool(args.get("right")),
                    still=lambda: (auto.top_at(x, y, auto.stacked()) or {}).get("id") == (top and top["id"])):
        return "That window changed. Read the screen again."
    return f"Clicked \u201c{name or real.get('name') or 'it'}\u201d."


def _drag_seen(args: dict[str, Any]) -> str:
    start, end = args["at"], args["end"]
    if auto.top_at(*start, _UNDER) != auto.top_at(*start, auto.stacked()):
        return "That window changed. Read the screen again."
    target = auto.element_at(*end) or {}
    if re.search(r"trash|\bbin\b", target.get("name", "") + " " + str(args.get("to", "")), re.I) or _RISKY.search(target.get("name", "")[:40]):
        return "I don't drag things there. Please do that one yourself."
    _glide(*start)
    if killswitch.cancelled():
        return "Stopped."
    auto.mac.drag(start, end)
    return f"Dragged \u201c{args.get('name') or 'it'}\u201d."


def _scroll_seen(args: dict[str, Any]) -> str:
    _glide(*args["at"])
    for _ in range(int(args.get("ticks", 6))):
        if killswitch.cancelled():
            return "Stopped."
        _user32.mouse_event(0x0800, 0, 0, 120 if args.get("up") else -120, 0)
        time.sleep(0.03)
    return f"Scrolled {'up' if args.get('up') else 'down'}."


def _locate(win: Any, target: str) -> _El | None:
    """Screen point of a described target, by sight. Free vision models can't place
    pixels (1-3 of 12 hits) but can read a number: so every clickable control Windows
    knows, named or not, gets a numbered tag on the screenshot ("set of marks") and the
    model names the tag. Only this window's picture is sent, never logged."""
    import io
    from PIL import ImageDraw, ImageFont, ImageGrab

    if win is not None and not focus(win.NativeWindowHandle):
        return None
    private = MAC and _private_open()
    if win is None and private:
        return None
    box = _screen_box(win) if MAC and not private else _capture_box(win.BoundingRectangle)
    if not box:
        return None
    marks = [e for e in _snapshot(win, fresh=True, unnamed=True) if e.type != "Heading"][:150] if win is not None else []
    if any(e.password for e in marks):
        return None
    if MAC and not private:
        marks += [_El(i["name"], "DockItem", i["x"], i["y"], False, i["w"], i["h"]) for i in auto.dock()
                  if box[0] <= i["x"] < box[2] and box[1] <= i["y"] < box[3]]
    if not marks:
        return None
    CURSOR["hidden"] = True  # Pilot's cursor must not be in the picture
    time.sleep(0.3)
    try:
        if win is not None and _user32.GetForegroundWindow() != win.NativeWindowHandle:
            return None
        img = _grab_mac(box, allow_full=not private) if MAC else ImageGrab.grab(bbox=box, all_screens=True).convert("RGB")
    finally:
        CURSOR["hidden"] = False
    draw, font = ImageDraw.Draw(img), ImageFont.load_default(size=15)
    for n, e in enumerate(marks, 1):
        # in the control's top-left corner: a tag on its centre hid small icons (the
        # bell became "Account menu" 3/3)
        x, y = e.x - e.w // 2 - box[0], e.y - e.h // 2 - box[1]
        tw = draw.textlength(str(n), font=font)
        draw.rectangle((x, y, x + tw + 4, y + 16), fill=(220, 0, 0))
        draw.text((x + 2, y), str(n), fill="white", font=font)
    k = min(1.0, 1600 / img.width)  # ponytail: 1600 px keeps the tags readable
    if k < 1:
        img = img.resize((round(img.width * k), round(img.height * k)))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=85)
    from halo import model as chatgpt
    from halo import config as cfg

    ask = _POINT.format(t=target)
    if MAC:
        ask += f" If it is there but has no tag, reply with its centre instead as x,y in pixels (the picture is {img.width}x{img.height})."
    said = chatgpt.complete("You read numbered tags on screenshots.", ask, 20,
                            model=cfg.PILOT_MODEL, effort="low", image_jpeg=buf.getvalue())
    if MAC and (spot := re.fullmatch(r"\D*(\d+)\s*,\s*(\d+)\D*", said or "")):
        return _El(target, "Spot", round(box[0] + int(spot[1]) / k), round(box[1] + int(spot[2]) / k), False, 2, 2)
    m = re.search(r"\d+", said or "")
    if not m or not 1 <= int(m[0]) <= len(marks):
        return None
    hit = marks[int(m[0]) - 1]
    return hit


def _point(win: Any, app: str, args: dict[str, Any]) -> Any:
    """Find a described target by sight and click it, like Open Skydive's point command."""
    target = str(args.get("target", "")).strip()[:200]
    if not target:
        return "Say what to click."
    if win is not None and any(e.password for e in _snapshot(win, fresh=True)):
        return "A password field is on screen, so I won't send a picture of it. Click it yourself."
    if MAC and not auto.can_see():
        return "I can't see the screen yet. Turn me on under Screen Recording in Privacy and Security."
    hit = _locate(win, target)
    if hit is None:
        return f"I looked but couldn't see “{target}”" + (f" in {win.Name}." if win is not None else " on the screen.")
    if hit.type == "DockItem" and (item := _dock_item(hit.name)):
        return _dock_click(item, bool(args.get("right")))
    if win is None:
        if _RISKY.search(target):
            return f"I won't click {target} by sight. Click it yourself."
        return f"Clicked “{target}”." if click_at(hit.x, hit.y, double=bool(args.get("double")), right=bool(args.get("right"))) else "Stopped."
    payload = {
        "name": target,
        "hwnd": win.NativeWindowHandle,
        "app": app,
        "at": [hit.x, hit.y],
        **({} if hit.type == "Spot" else {"visual": hit}),
        "double": bool(args.get("double")),
        "right": bool(args.get("right")),
    }
    if _RISKY.search(target) or _RISKY.search(hit.name):
        return {
            "confirm": f"Click {hit.name or target} in {win.Name[:55]}? Say yes or cancel.",
            "action": "click",
            "args": payload,
        }
    return execute("click", payload)


_IN_DOCK = re.compile(r"\s*\(?(?:(?:in|on|from) the )?dock(?:item)?\)?\s*$", re.I)


def _dock_item(name: str) -> dict | None:
    want = _IN_DOCK.sub("", name).strip().lower()
    want = {"recycling bin": "trash", "recycle bin": "trash", "bin": "trash", "trash bin": "trash", "trash can": "trash"}.get(want, want)
    return next((i for i in auto.dock() if i["name"].lower() == want), None) if want else None


def _dock_click(item: dict, right: bool, approved: bool = False) -> Any:
    """Click something in the Dock or in the menu it opened. Emptying the Trash and the like wait for a yes."""
    args = {"item": item["name"], "owner": item["owner"], "right": right}
    if not approved and item["owner"] and _RISKY.search(item["name"]):
        return {"confirm": f"{item['name']}? Say yes or cancel.", "action": "dock", "args": args}
    aim(_El(item["name"], item["type"], item["x"], item["y"], False, item["w"], item["h"]))
    if not click_at(item["x"], item["y"], right=right):
        return "Stopped."
    time.sleep(0.6)
    return f"Clicked “{item['name']}” in the Dock."


def _dock_approved(args: dict[str, Any]) -> str:
    """He said yes. The menu has closed since, so open it again; then the app's own "are you sure" is the same yes."""
    if args["owner"] and _dock_item(args["item"]) is None:
        owner = _dock_item(args["owner"])
        if owner is None:
            return f"I couldn't find {args['owner']} in the Dock."
        _dock_click(owner, True, True)
    item = _dock_item(args["item"])
    if item is None:
        return f"I couldn't find “{args['item']}” in the Dock menu."
    done = _dock_click(item, args["right"], True)
    for _ in range(8):
        win = _window("")
        again = _find(win, args["item"]) if win is not None else None
        if again is not None and again.type == "Button":
            return done if click_at(again.x, again.y, hwnd=win.NativeWindowHandle) else "A window asks to be sure. Check it."
        time.sleep(0.25)
    return done


def _is_menu_title(el: _El) -> bool:
    """File, Edit... in the menu bar at the top of a screen, not the items under them."""
    return MAC and any(top <= el.y < top + 40 for _, (_left, top, _w, _h), _, _ in auto.mac._screens())


def _dialogs(win: Any) -> set[str]:
    """Names of the windows open over *win* (a file picker, a prompt)."""
    try:
        return {
            c.Name for c in win.GetChildren() if c.ControlTypeName == "WindowControl"
        }
    except Exception:  # noqa: BLE001 - the window is closing
        return set()


def shown_name(app: str, n: Any) -> str:
    """The name of item #n as last listed for *app* (for logs and tests)."""
    with auto.UIAutomationInitializerInThread():
        win = _window(app)
        shown = _SHOWN.get(win.NativeWindowHandle, []) if win else []
    return shown[n - 1].name if isinstance(n, int) and 1 <= n <= len(shown) else ""


def _find(win: Any, name: str) -> _El | None:
    want = name.lower().strip()
    partial = None
    for el in _snapshot(win, fresh=True):
        label = el.name.lower().strip()
        # the list shows the first 60 letters of a name, so a long video title comes back cut mid-word
        if label == want or (len(want) >= 40 and label.startswith(want)):
            return el
        if re.search(r"(?<!\w)" + re.escape(want) + r"(?!\w)", label):
            if partial is None or len(label) < len(partial.name):
                partial = el
    return partial


def _shifted(win: Any, name: str, expected: list) -> _El | None:
    """The same control after the page moved a little under it (YouTube nudges its rows while it loads).
    Of several with that name, the nearest; none within 160 points counts as gone."""
    kind, x, y = expected
    same = [el for el in _snapshot(win, fresh=True) if el.name == name and el.type == kind]
    near = min(same, key=lambda el: math.dist((el.x, el.y), (x, y)), default=None)
    return near if near and math.dist((near.x, near.y), (x, y)) <= 160 else None


# -- tools -------------------------------------------------------------------------


def run(name: str, args: dict[str, Any], said: str) -> Any:
    with auto.UIAutomationInitializerInThread():
        if MAC and args.get("at") and name in ("desktop_click", "desktop_drag", "desktop_scroll"):
            if name == "desktop_click":
                return _click_seen(args, said)
            return _drag_seen(args) if name == "desktop_drag" else _scroll_seen(args)
        app = str(args.get("app", "") or "")
        win = _window(app, args.get("hwnd", 0))
        if MAC and name == "desktop_click" and (item := _dock_item(str(args.get("name", "")))):
            if win is None or item["owner"] or _IN_DOCK.search(args["name"]) or _find(win, args["name"]) is None:
                return _dock_click(item, bool(args.get("right")))
        if MAC and win is None and name == "desktop_elements" and not app:
            # nothing open in front: the desktop and the Dock are still there to click
            return {"page": {"window": "Desktop", "elements": [], "dock": [i["name"] for i in auto.dock()], "hwnd": 0}}
        if MAC and win is None and name == "desktop_point":
            return _point(None, app, args)
        if win is None:
            return f"I can't see a window for {app or 'the active app'}. Is it open?"
        hwnd = win.NativeWindowHandle
        if args.get("hwnd", hwnd) != hwnd:
            return "That window changed. Read the screen again."
        if name == "desktop_keys":
            combo = str(args.get("keys", "")).strip().lower().replace(" ", "")
            keys = {_VK.get(key, key) for key in combo.split("+")}
            asked = MAC and ((combo in ("cmd+w", "command+w") and re.search(r"\bclose\b", said or "", re.I))
                             or (combo in ("cmd+q", "command+q") and re.search(r"\b(?:quit|exit)\b", said or "", re.I)))
            if ((not asked and any({_VK.get(key, key) for key in risky.split("+")} <= keys for risky in _RISKY_KEYS))
                    or (0x0D in keys and _enter_sends(win))):
                return {
                    "confirm": f"Press {combo} in {(app or 'the active window')[:55]}? Say yes or cancel.",
                    "action": "keys",
                    "args": {"keys": combo, "app": app, "hwnd": hwnd},
                }
            return execute("keys", {"keys": combo, "app": app, "hwnd": hwnd})

        if name == "desktop_elements":
            shown = _SHOWN[win.NativeWindowHandle] = _elements(win)
            items = [f"#{i} {e.type} {e.name[:60]}" for i, e in enumerate(shown, 1)]
            page = {"window": win.Name, "elements": items, "hwnd": hwnd}
            if texts := _texts(win):
                page["text"] = texts
            if MAC:
                page["dock"] = [i["name"] + (f" (menu of {i['owner']})" if i["owner"] else "") for i in auto.dock()]
            return {"page": page}  # untrusted, like a web page

        if name == "desktop_read" and MAC:
            from halo.privacy import is_private_title
            if is_private_title(win.Name) or not may_send(hwnd):
                return "That page looks private, so I'm not reading it."
            text = auto.page_text(win)
            return {"text": passages(text, str(args.get("about", "")))} if text.strip() else "I couldn't read any text there."

        if not focus(hwnd):
            return f"{'macOS' if MAC else 'Windows'} wouldn't let me focus {win.Name}."
        if name == "desktop_click":
            if args.get("id") is not None:
                ctrl, why = _numbered(win, args["id"])
                if ctrl is None:
                    return why
                target = ctrl.name
            else:
                target = str(args.get("name", "")).strip()[:100]
                ctrl = _find(win, target) if target else None
            if ctrl is None:
                return (
                    f"I couldn't find “{target}” in {win.Name}. Try desktop_elements to see "
                    "what's there, or desktop_point to find it by sight."
                )
            payload = {
                "name": ctrl.name,
                "hwnd": hwnd,
                "expected": [ctrl.type, ctrl.x, ctrl.y],
                "in_menu": ctrl.type == "MenuItem" and not _is_menu_title(ctrl),
                "app": app,
                "double": bool(args.get("double")),
                "right": bool(args.get("right")),
            }
            # A text box named "Post body" only takes typing; buttons and links act.
            # Only short action names (buttons, menu items) are risky. A long email subject or
            # list row that merely mentions "pay" or "verify" just opens it.
            if (ctrl.type not in _TEXT_BOXES and len(ctrl.name or target) <= 40
                    and must_ask(ctrl.name or target, said)):
                return {
                    "confirm": f"Click {ctrl.name} in {win.Name[:55]}? Say yes or cancel.",
                    "action": "click",
                    "args": payload,
                }
            aim(ctrl)
            return execute("click", {**payload, "at": [ctrl.x, ctrl.y]})  # this one

        if name in ("desktop_show", "desktop_drag", "desktop_scroll") and MAC:
            return _mouse(name, win, args)

        if name == "desktop_point":
            return _point(win, app, args)

        if name == "desktop_type":
            text, field = (
                str(args.get("text", "")),
                str(args.get("field", "") or "").strip(),
            )
            if re.search(r"pass(word|code)|\bpin\b|otp|cvv|card number", field, re.I):
                return "I don't type passwords, PINs, codes or card numbers. Please type that yourself."
            if args.get("id") is not None:
                ctrl, why = _numbered(win, args["id"])
                if ctrl is None:
                    return why
                field = ctrl.name
            elif field:
                ctrl = _find(win, field)
            if field:
                if ctrl is None:
                    return f"I couldn't find a field called {field} in {win.Name}."
                if ctrl.password:
                    return "That's a password field, so I won't type into it. Please type it yourself."
                aim(ctrl)
                if not click_at(ctrl.x, ctrl.y, hwnd=hwnd):
                    return "That window changed. Read the screen again."
            focused = auto.GetFocusedControl()
            if focused is not None and getattr(focused, "IsPassword", False):
                return "The focused field is a password field, so I won't type into it."
            if GLIDE and not field and focused is not None:  # Pilot: fly to the field
                r = focused.BoundingRectangle
                if r.right > r.left:
                    el = _El(
                        "",
                        "",
                        (r.left + r.right) // 2,
                        (r.top + r.bottom) // 2,
                        False,
                        r.right - r.left,
                        r.bottom - r.top,
                    )
                    aim(el)
                    _glide(el.x, el.y)
            if _enter_sends(win):
                text = " ".join(text.split("\n"))
            if MAC and not killswitch.cancelled() and auto.mac.fill_panel_field(hwnd, text):
                return f"Typed into {field or win.Name}."
            with _keys_to(hwnd):
                typed = type_text(text, hwnd)
            if not typed:
                return "Typing stopped because the window changed. Read the screen again."
            return f"Typed into {field or win.Name}."

    return f"Unknown desktop tool {name}"


def _mouse(name: str, win: Any, args: dict[str, Any]) -> str:
    """Freefall's other pointer moves: show a control, drag one onto another, scroll where the pointer is."""
    first = _find(win, args["name"]) if args.get("name") else None
    if args.get("name") and first is None:
        return f"I couldn't find “{args['name']}” in {win.Name}."
    if name == "desktop_scroll":
        box = win.BoundingRectangle
        spot = (first.x, first.y) if first else ((box.left + box.right) // 2, (box.top + box.bottom) // 2)
        _glide(*spot)
        for _ in range(int(args.get("ticks", 6))):
            if killswitch.cancelled() or _user32.GetForegroundWindow() != win.NativeWindowHandle:
                return "That window changed. Read the screen again."
            _user32.mouse_event(0x0800, 0, 0, 120 if args.get("up") else -120, 0)
            time.sleep(0.03)
        return f"Scrolled {'up' if args.get('up') else 'down'} in {win.Name}."
    if first is None:
        return "Which control?"
    aim(first)
    _glide(first.x, first.y)
    if name == "desktop_show":
        time.sleep(0.6)
        return f"Showed “{first.name}” in {win.Name}."
    second = _find(win, args.get("to", ""))
    if second is None or not args.get("to"):
        return f"I couldn't find “{args.get('to', '')}” in {win.Name}."
    if killswitch.cancelled() or _user32.GetForegroundWindow() != win.NativeWindowHandle:
        return "That window changed. Read the screen again."
    # dropping a file on the Trash or a message on someone is as final as clicking it
    if _RISKY.search(second.name) or re.search(r"trash|bin", second.name, re.I):
        return f"I don't drag things onto {second.name}. Please do that one yourself."
    auto.mac.drag((first.x, first.y), (second.x, second.y))
    return f"Dragged “{first.name}” to “{second.name}”."


def execute(action: str, args: dict[str, Any]) -> str:
    with auto.UIAutomationInitializerInThread():
        if action == "dock":
            return _dock_approved(args)
        if action == "seen":
            return _click_seen(args, "", approved=True)
        win = _window(args.get("app", ""), args.get("hwnd", 0))
        if win is None:
            return "That window is gone."
        hwnd = win.NativeWindowHandle
        if args.get("hwnd", hwnd) != hwnd:
            return "That window changed. Read the screen again."
        if not focus(hwnd):
            return f"{'macOS' if MAC else 'Windows'} wouldn't let me focus {win.Name}."
        if action == "keys":
            with _keys_to(hwnd):
                try:
                    press(args["keys"])
                except ValueError as exc:       # nothing was pressed: say so, and the run can try another way
                    return f"{exc}. Use the menu instead."
            return f"Pressed {args['keys']} in {win.Name}."
        if action == "click":
            if args.get("visual") and args["visual"] not in _snapshot(win, fresh=True, unnamed=True):
                return "That control changed. Read the screen again."
            if args.get("at"):  # just checked: the very item asked for, not a namesake
                ctrl = _El(args["name"], "", *args["at"], False)
            else:  # after a "yes": find it again, it may have moved
                ctrl = _shifted(win, args["name"], args["expected"]) if MAC and args.get("expected") \
                    else _find(win, args["name"])
                if ctrl is None and MAC and args.get("expected"):
                    return "That control changed. Read the screen again."
                if ctrl and not MAC and args.get("expected") and (
                    ctrl.name != args["name"] or [ctrl.type, ctrl.x, ctrl.y] != args["expected"]
                ):
                    return "That control changed. Read the screen again."
            if ctrl is None:
                return f"“{args['name']}” is no longer there."
            # Pilot mode (GLIDE) reads the screen again itself: no checking here,
            # which took ~0.8 s a click.
            before = [] if GLIDE else [e.name for e in _snapshot(win)]
            dialogs = _dialogs(win)
            if not click_at(
                ctrl.x,
                ctrl.y,
                double=args.get("double", False),
                right=args.get("right", False),
                hwnd=hwnd,
                **({"in_menu": True} if MAC and args.get("in_menu") else {}),
            ):
                return "That window changed. Read the screen again."
            # Say whether it worked, so the brain doesn't report "done" on a click
            # that did nothing. Look a few times: GitHub swaps pages after ~1-2 s.
            # ponytail: a page slower than 2.5 s reads as unchanged.
            changed = False
            for _ in range(0 if GLIDE else 5):
                time.sleep(0.5)
                changed = [e.name for e in _snapshot(win, fresh=True)] != before
                if changed:
                    break
            new = _dialogs(win) - dialogs
            if new:  # e.g. Facebook's "Reel" opens Windows' file picker over the page
                return (
                    f"Clicked “{ctrl.name}”; a window “{sorted(new)[0]}” opened over the page. If "
                    "the user didn't ask for that, close it with desktop_keys esc."
                )
            if GLIDE:
                return f"Clicked “{ctrl.name}” in {win.Name}."
            return f"Clicked “{ctrl.name}” in {win.Name}" + (
                "; the page changed. If that was all the user asked, stop and say so."
                if changed
                else ", but nothing on the page changed."
            )
    return f"Unknown desktop action {action}"


if __name__ == "__main__":  # read-only self-check: what's in the active window?
    with auto.UIAutomationInitializerInThread():
        win = _window("")
        print("active window:", win.Name if win else None)
        print([e.name for e in _elements(win, 15)] if win else [])
        print(
            "press parse:",
            [k for k in ("f12", "ctrl+shift+i", "alt+f4")],
            "risky alt+f4:",
            "alt+f4" in _RISKY_KEYS,
        )
