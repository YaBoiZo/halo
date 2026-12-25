"""The few uiautomation calls Pilot makes, answered from the macOS accessibility tree.

desktop_control.py and pilot_mode.py import this as `auto` when the Windows package is missing.
"""
from __future__ import annotations

import contextlib
import logging
import time
from types import SimpleNamespace

import AppKit
import ApplicationServices as AX

from halo import mac_win32 as mac

logger = logging.getLogger(__name__)
BROWSERS = {"google chrome", "safari", "firefox", "brave browser", "microsoft edge", "arc"}
_TYPES = {"AXButton": "Button", "AXLink": "Hyperlink", "AXMenuItem": "MenuItem", "AXMenuBarItem": "MenuItem",
          "AXRadioButton": "RadioButton", "AXCheckBox": "CheckBox", "AXSwitch": "CheckBox",
          "AXPopUpButton": "ComboBox", "AXComboBox": "ComboBox", "AXMenuButton": "SplitButton",
          "AXTextField": "Edit", "AXSearchField": "Edit", "AXTextArea": "Edit", "AXRow": "ListItem",
          "AXCell": "ListItem", "AXTab": "TabItem", "AXDisclosureTriangle": "TreeItem", "AXHeading": "Heading"}
_ONE_LINE = {"AXTextField", "AXSearchField", "AXComboBox"}
_POPUPS = {"AXMenu", "AXSheet", "AXPopover"}
_READ = ("AXRole", "AXSubrole", "AXTitle", "AXDescription", "AXValue", "AXPlaceholderValue",
         "AXPosition", "AXSize", "AXChildren", "AXVisibleRows")
_SECONDS, _NODES = 3.0, 4000
_QUICK_S = 0.6     # apps like Claude never finish: 3 s a look, and the picture shows what the list misses


@contextlib.contextmanager
def UIAutomationInitializerInThread():
    if not AX.AXIsProcessTrusted():
        raise mac.NeedsPermission("macOS Accessibility permission is off for the program that runs Halo")
    yield


def _many(element) -> dict:
    """All the attributes we need in one call: one call each is about ten times slower."""
    error, values = AX.AXUIElementCopyMultipleAttributeValues(element, _READ, 0, None)
    if error or values is None:
        return {}
    out = {}
    for name, value in zip(_READ, values):
        if name in ("AXPosition", "AXSize"):
            kind = AX.kAXValueCGPointType if name == "AXPosition" else AX.kAXValueCGSizeType
            try:
                ok, value = AX.AXValueGetValue(value, kind, None)
            except (TypeError, ValueError):
                ok = False
            if ok:
                out[name] = value
        elif isinstance(value, (str, list, tuple)) or hasattr(value, "count"):
            out[name] = value
    return out


def _text(node: dict, *keys: str) -> str:
    for key in keys:
        value = node.get(key)
        if isinstance(value, str) and value.strip():
            return " ".join(value.split())[:200]
    return ""


def _label(node: dict, kids) -> str:
    """A list row or a cell has no name of its own: use the first words inside it."""
    if node["AXRole"] in ("AXTextField", "AXTextArea", "AXSearchField", "AXComboBox"):
        # what he typed is not the field's name
        return _text(node, "AXTitle", "AXDescription", "AXPlaceholderValue") or "Text field"
    name = _text(node, "AXTitle", "AXDescription", "AXValue")
    if name or node["AXRole"] not in ("AXRow", "AXCell", "AXLink", "AXButton"):
        return name
    level = list(kids)[:6]
    for _ in range(3):
        nodes = [_many(k) for k in level]
        for n in nodes:
            if found := _text(n, "AXTitle", "AXValue", "AXDescription"):
                return found
        level = [k for n in nodes for k in (n.get("AXChildren") or [])][:8]
    return ""


_LAST_READ: dict[tuple[int, bool], tuple[float, tuple[list[dict], list[str]], float]] = {}


class Window:
    def __init__(self, hwnd: int, element, pid: int):
        self.NativeWindowHandle, self._element, self.pid = hwnd, element, pid
        app = mac._app(pid)
        self.app = str(app.localizedName() or "") if app else ""
        self.ClassName = "Chrome_WidgetWin_1" if self.app.lower() in BROWSERS else ""

    @property
    def Name(self) -> str:
        return str(mac._ax_get(self._element, "AXTitle") or self.app)

    @property
    def BoundingRectangle(self):
        x, y, w, h = mac._ax_box(self._element) or (0, 0, 0, 0)
        return SimpleNamespace(left=int(x), top=int(y), right=int(x + w), bottom=int(y + h))

    def GetChildren(self) -> list:
        """Sheets and dialogs over this window, and the app's other windows."""
        found = [k for k in mac._ax_get(self._element, "AXChildren") or [] if mac._ax_get(k, "AXRole") in _POPUPS]
        found += mac._ax_get(AX.AXUIElementCreateApplication(self.pid), "AXWindows") or []
        return [SimpleNamespace(Name=str(mac._ax_get(k, "AXTitle") or mac._ax_get(k, "AXDescription") or "dialog"),
                                ControlTypeName="WindowControl") for k in found]

    def read(self, unnamed: bool = False, limit: int = 400) -> tuple[list[dict], list[str]]:
        """A read under 0.4 s old, with no click or key since, is used again: one click needed four of them."""
        started, last = time.monotonic(), _LAST_READ.get((self.NativeWindowHandle, unnamed))
        if limit == 400 and last and last[0] > mac.last_input and started - last[2] < 0.4:
            return last[1]
        got = self._read(unnamed, limit)
        if limit == 400:
            _LAST_READ.clear()
            _LAST_READ[(self.NativeWindowHandle, unnamed)] = (started, got, time.monotonic())
        return got

    def _read(self, unnamed: bool, limit: int) -> tuple[list[dict], list[str]]:
        """(controls, short texts), page order. Open menus and dialogs first, then the page, then toolbars
        and the app's menu bar. Each control: name, type, box, password."""
        application = AX.AXUIElementCreateApplication(self.pid)
        AX.AXUIElementSetAttributeValue(application, "AXManualAccessibility", True)   # Electron apps
        if self.ClassName:
            AX.AXUIElementSetAttributeValue(application, "AXEnhancedUserInterface", True)     # Chrome pages
        menu = mac._ax_get(application, "AXMenuBar")
        frame = mac._ax_box(self._element)
        if frame is None:
            return [], []
        popups, web, rest, texts = [], [], [], []
        deadline, seen = time.monotonic() + (_SECONDS if self.ClassName else _QUICK_S), 0
        stack = [(menu, False, False, True)] if menu is not None else []
        stack.append((self._element, False, False, False))
        while stack and seen < _NODES and time.monotonic() < deadline:
            element, in_page, popup, in_menu = stack.pop()
            seen += 1
            node = _many(element)
            role = node.get("AXRole")
            if not role:
                continue
            at, size = node.get("AXPosition"), node.get("AXSize")
            box = (at.x, at.y, size.width, size.height) if at is not None and size is not None else None
            kids = node.get("AXVisibleRows") or node.get("AXChildren") or []
            in_page, popup = in_page or role == "AXWebArea", popup or role in _POPUPS
            # a closed menu has a size of zero, or sits off the screen
            if role == "AXMenu" and (not box or box[2] < 2 or box[3] < 2):
                continue
            middle = box and (box[0] + box[2] / 2, box[1] + box[3] / 2)
            visible = bool(box and box[2] >= 4 and box[3] >= 4 and (in_menu or popup or (
                frame[0] <= middle[0] <= frame[0] + frame[2] and frame[1] <= middle[1] <= frame[1] + frame[3])))
            kind = _TYPES.get(role)
            if node.get("AXSubrole") == "AXTabButton":
                kind = "TabItem"
            secure = node.get("AXSubrole") == "AXSecureTextField"
            if kind and visible:
                name = "Password field" if secure else _label(node, kids)
                if name or unnamed:
                    row = {"name": name, "type": kind, "x": int(middle[0]), "y": int(middle[1]),
                           "w": int(box[2]), "h": int(box[3]), "password": secure}
                    into = popups if popup else web if in_page else rest
                    if not (name and into and into[-1]["name"] == name):
                        into.append(row)
                    elif kind != "Heading":
                        into[-1] = row
            elif role == "AXStaticText" and visible:
                said = _text(node, "AXValue", "AXTitle", "AXDescription")
                if said and len(said) <= 120 and any(c.isalnum() for c in said) and said not in texts:
                    texts.append(said)
            if role in _ONE_LINE and visible and not secure and isinstance(node.get("AXValue"), str) and node["AXValue"].strip():
                texts.append(f"{_label(node, kids)} contains: {' '.join(node['AXValue'].split())[:120]}")
            if role == "AXTextArea" and visible and not secure and isinstance(node.get("AXValue"), str):
                if wrote := " ".join(node["AXValue"].split()):
                    texts.append("Text field contains: " + wrote[-300:])
            if len(popups) + len(web) + len(rest) >= limit:
                break
            stack.extend((k, in_page, popup, in_menu) for k in reversed(list(kids)[:400]))
        return popups + web + rest, texts


def dock() -> list[dict]:
    """The Dock's items, and the open menu of one of them. "owner" is the item a menu belongs to."""
    found = []
    for app in AppKit.NSRunningApplication.runningApplicationsWithBundleIdentifier_("com.apple.dock"):
        for part in mac._ax_get(AX.AXUIElementCreateApplication(app.processIdentifier()), "AXChildren") or []:
            for item in mac._ax_get(part, "AXChildren") or []:
                node = _many(item)
                name = _text(node, "AXTitle", "AXDescription")
                if name:
                    found.append((node, name, "DockItem", ""))
                stack = [k for k in node.get("AXChildren") or []]
                while stack:
                    entry = _many(stack.pop())
                    if entry.get("AXRole") == "AXMenuItem" and _text(entry, "AXTitle"):
                        found.append((entry, _text(entry, "AXTitle"), "MenuItem", name))
                    stack.extend(entry.get("AXChildren") or [])
    out = []
    for node, name, kind, owner in found:
        at, size = node.get("AXPosition"), node.get("AXSize")
        if at is not None and size is not None and size.width >= 4 and size.height >= 4:
            out.append({"name": name, "type": kind, "owner": owner, "x": int(at.x + size.width / 2), "y": int(at.y + size.height / 2),
                        "w": int(size.width), "h": int(size.height)})
    return out


def page_text(win: "Window") -> str:
    """All the words of the page or document in *win*, also what is scrolled out of sight."""
    stack, areas, seen, until = [win._element], [], 0, time.monotonic() + 1.5
    while stack and seen < 3000 and time.monotonic() < until and not areas:
        element = stack.pop(0)
        seen += 1
        role = mac._ax_get(element, "AXRole")
        if role in ("AXWebArea", "AXTextArea"):
            areas.append((role, element))
        else:
            stack.extend(mac._ax_get(element, "AXChildren") or [])
    for role, element in areas:
        if role == "AXTextArea":
            return str(mac._ax_get(element, "AXValue") or "")
        # a browser hands over the whole page in one go; reading it piece by piece takes many seconds
        error, span = AX.AXUIElementCopyParameterizedAttributeValue(element, "AXTextMarkerRangeForUIElement", element, None)
        if not error and span is not None:
            error, text = AX.AXUIElementCopyParameterizedAttributeValue(element, "AXStringForTextMarkerRange", span, None)
            if not error and text:
                return str(text)
        words, stack, until = [], [element], time.monotonic() + 5
        while stack and time.monotonic() < until:
            part = stack.pop()
            if mac._ax_get(part, "AXRole") == "AXStaticText":
                words.append(str(mac._ax_get(part, "AXValue") or ""))
            stack.extend(reversed(mac._ax_get(part, "AXChildren") or []))
        return "\n".join(w for w in words if w.strip())
    return "\n".join(win.read()[1])


def element_at(x: float, y: float) -> dict | None:
    """What is really under this point, in any app or system window: name, role, subrole."""
    system = AX.AXUIElementCreateSystemWide()
    AX.AXUIElementSetMessagingTimeout(system, 0.5)
    error, element = AX.AXUIElementCopyElementAtPosition(system, float(x), float(y), None)
    if error or element is None:
        return None
    node = _many(element)
    if not node.get("AXRole"):
        return None
    return {"name": _label(node, node.get("AXChildren") or []), "role": node["AXRole"], "subrole": node.get("AXSubrole") or ""}


def stacked() -> list[dict]:
    """Every window on screen, front to back, menus and system boxes too. Not Halo's own orb and captions."""
    import os

    import Quartz
    rows = Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements, Quartz.kCGNullWindowID) or []
    out = []
    for r in rows:
        owner, b = str(r.get("kCGWindowOwnerName") or ""), r["kCGWindowBounds"]
        out.append({"id": int(r["kCGWindowNumber"]), "owner": owner, "layer": int(r.get("kCGWindowLayer") or 0),
                    "box": (b["X"], b["Y"], b["X"] + b["Width"], b["Y"] + b["Height"]),
                    "ours": int(r.get("kCGWindowOwnerPID") or 0) == os.getpid() or owner.lower().startswith("halo-cursor"),
                    "screen": owner in ("Dock", "Window Server", "WindowManager")})
    return out


def top_at(x: float, y: float, rows: list[dict]) -> dict | None:
    return next((r for r in rows if not r["ours"] and not r["screen"]
                 and r["box"][0] <= x < r["box"][2] and r["box"][1] <= y < r["box"][3]), None)


_DISCARD = {"delete", "don't save", "discard", "discard changes"}


def save_questions() -> list[dict]:
    """Every open "do you want to keep this document?" question, its app's front window first."""
    found = []
    for owner, pid in mac.open_apps().items():
        for window in mac._ax_get(AX.AXUIElementCreateApplication(pid), "AXWindows") or []:
            for sheet in mac._ax_get(window, "AXChildren") or []:
                if mac._ax_get(sheet, "AXRole") != "AXSheet":
                    continue
                buttons, stack, seen = {}, [sheet], 0
                while stack and seen < 200:
                    element = stack.pop()
                    seen += 1
                    node = _many(element)
                    if node.get("AXRole") == "AXButton":
                        name = _text(node, "AXTitle", "AXDescription").lower().replace("\u2019", "'").rstrip(".\u2026")
                        buttons[name] = element
                    stack.extend(node.get("AXChildren") or [])
                discard = next((buttons[n] for n in buttons if n in _DISCARD), None)
                if discard is not None and "save" in buttons:       # only a real save question has both
                    found.append({"app": owner, "title": str(mac._ax_get(window, "AXTitle") or ""),
                                  "discard": discard})
    return found


def discard(question: dict) -> bool:
    return AX.AXUIElementPerformAction(question["discard"], "AXPress") == 0


def can_see() -> bool:
    """Screen Recording permission. Asks macOS once when it is off."""
    import Quartz
    return bool(Quartz.CGPreflightScreenCaptureAccess() or Quartz.CGRequestScreenCaptureAccess())


def ControlFromHandle(hwnd: int) -> Window | None:
    element, row = mac._ax_window(hwnd), mac._row(hwnd)
    if element is None or not row:
        logger.info("no readable window: app=%s id=%s", row and row.get("kCGWindowOwnerName"), hwnd)
        return None
    return Window(int(hwnd), element, int(row["kCGWindowOwnerPID"]))


def GetFocusedControl():
    element = mac._ax_get(AX.AXUIElementCreateSystemWide(), "AXFocusedUIElement")
    if element is None:
        return None
    x, y, w, h = mac._ax_box(element) or (0, 0, 0, 0)
    return SimpleNamespace(IsPassword=mac._ax_get(element, "AXSubrole") == "AXSecureTextField",
                           OneLine=mac._ax_get(element, "AXRole") in _ONE_LINE,
                           BoundingRectangle=SimpleNamespace(left=int(x), top=int(y), right=int(x + w), bottom=int(y + h)))


def installed_apps() -> dict[str, str]:
    """Lower-case name -> path of every app in the usual folders."""
    import os
    from pathlib import Path
    found: dict[str, str] = {}
    for folder in ("/Applications", "/System/Applications", "/System/Applications/Utilities",
                   "/Applications/Utilities", os.path.expanduser("~/Applications"), "/System/Library/CoreServices"):
        for app in Path(folder).glob("*.app"):
            if folder.endswith("CoreServices") and app.stem != "Finder":
                continue
            found.setdefault(app.stem.lower(), str(app))
            shown = AppKit.NSFileManager.defaultManager().displayNameAtPath_(str(app))
            found.setdefault(str(shown).lower().removesuffix(".app"), str(app))
    return found


def find_app(name: str) -> str | None:
    """Path of the one installed app he means. None when no app, or more than one, fits."""
    want = " ".join(name.lower().removesuffix(".app").split())
    if len(want) < 2:
        return None
    apps = installed_apps()
    if want in apps:
        return apps[want]
    words = want.split()
    hits = {path for title, path in apps.items() if all(word in title.split() for word in words)}
    return hits.pop() if len(hits) == 1 else None
