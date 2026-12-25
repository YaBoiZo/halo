"""Pilot on macOS, against a made-up window: no permission and no real clicks needed."""
import contextlib
import sys
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

import pytest

if sys.platform != "darwin":
    pytest.skip("macOS only", allow_module_level=True)

from halo import desktop as dc, mac_ui, pilot


def node(role, title="", box=(10, 10, 80, 20), kids=(), **more):
    return {"AXRole": role, "AXTitle": title, "AXPosition": NS(x=box[0], y=box[1]),
            "AXSize": NS(width=box[2], height=box[3]), "AXChildren": list(kids), **more}


class ReadTests(unittest.TestCase):
    def read(self, *kids, browser=False, menu=None):
        window = node("AXWindow", "Demo", (0, 0, 400, 300), kids)
        with patch.object(mac_ui.mac, "_app", return_value=None), patch.object(mac_ui, "_many", side_effect=lambda n: n), \
                patch.object(mac_ui.mac, "_ax_box", return_value=(0, 0, 400, 300)), \
                patch.object(mac_ui.mac, "_ax_get", side_effect=lambda e, name: menu if name == "AXMenuBar" else None), \
                patch.object(mac_ui.AX, "AXUIElementCreateApplication"), \
                patch.object(mac_ui.AX, "AXUIElementSetAttributeValue"):
            return mac_ui.Window(1, window, 2)._read(False, 400)

    def test_controls_texts_and_off_screen(self) -> None:
        rows, texts = self.read(node("AXButton", "Save"), node("AXStaticText", AXValue="42"),
                                node("AXButton", "Far away", (900, 10, 80, 20)), node("AXButton"))
        self.assertEqual([(r["name"], r["type"], r["x"], r["y"]) for r in rows], [("Save", "Button", 50, 20)])
        self.assertEqual(texts, ["42"])

    def test_password_is_flagged_and_its_value_never_read(self) -> None:
        rows, texts = self.read(node("AXTextField", AXSubrole="AXSecureTextField", AXValue="hunter2"))
        self.assertTrue(rows[0]["password"])
        self.assertNotIn("hunter2", str(rows) + str(texts))

    def test_what_is_in_a_one_line_box_is_read(self) -> None:
        _, texts = self.read(node("AXTextField", "Save As", AXValue="Untitled 3"))
        self.assertEqual(texts, ["Save As contains: Untitled 3"])

    def test_dialog_comes_before_the_page_and_closed_menus_are_left_out(self) -> None:
        menu = node("AXMenuBar", kids=[node("AXMenuBarItem", "File", kids=[
            node("AXMenu", box=(0, 0, 0, 0), kids=[node("AXMenuItem", "Hidden")])])])
        rows, _ = self.read(node("AXButton", "Under"), node("AXSheet", kids=[node("AXButton", "Cancel")]), menu=menu)
        self.assertEqual([r["name"] for r in rows], ["Cancel", "Under", "File"])

    def test_row_takes_the_first_words_inside_it(self) -> None:
        rows, _ = self.read(node("AXRow", kids=[node("AXCell", kids=[node("AXStaticText", AXValue="Groceries")])]))
        self.assertEqual(rows[0]["name"], "Groceries")


class GateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(patch.object(mac_ui, "UIAutomationInitializerInThread", contextlib.nullcontext))
        self.win = NS(NativeWindowHandle=5, Name="Alex", app="Messages")
        self.enterContext(patch.object(dc, "_window", return_value=self.win))
        self.enterContext(patch.object(dc, "focus", return_value=True))
        self.press = self.enterContext(patch.object(dc, "press"))
        self.typed = self.enterContext(patch.object(dc, "type_text", return_value=True))
        self.enterContext(patch.object(mac_ui, "GetFocusedControl", return_value=None))

    def test_enter_in_a_chat_waits_for_yes_and_typing_cannot_send(self) -> None:
        self.assertIn("confirm", dc.run("desktop_keys", {"keys": "enter"}, ""))
        dc.run("desktop_type", {"text": "hi\nthere\n"}, "")
        self.assertNotIn("\n", self.typed.call_args.args[0])
        self.press.assert_not_called()

    def test_enter_elsewhere_is_fine_but_mac_danger_keys_wait(self) -> None:
        self.win.app, self.win.Name = "Calculator", "Calculator"
        self.assertIn("Pressed", dc.run("desktop_keys", {"keys": "enter"}, ""))
        for keys in ("cmd+q", "command+w", "cmd+backspace", "cmd+shift+q", "cmd+enter", "cmd+shift+d"):
            self.assertIn("confirm", dc.run("desktop_keys", {"keys": keys}, ""), keys)

    def test_password_focus_blocks_typing(self) -> None:
        with patch.object(mac_ui, "GetFocusedControl", return_value=NS(IsPassword=True)):
            self.assertIn("password", dc.run("desktop_type", {"text": "abc"}, ""))
        self.typed.assert_not_called()


class OpenTests(unittest.TestCase):
    def test_only_a_real_installed_app_is_opened(self) -> None:
        with patch("subprocess.run", return_value=NS(returncode=0)) as run:
            self.assertEqual(pilot._open_app("calculator"), "Opened calculator.")
            self.assertTrue(run.call_args.args[0][-1].endswith("Calculator.app"))
            run.reset_mock()
            self.assertIn("couldn't find", pilot._open_app("nonsense; rm -rf"))
            run.assert_not_called()


class FreefallTests(unittest.TestCase):
    def test_keys_reach_only_the_window_being_worked_in(self) -> None:
        """a sum meant for Calculator was typed into the user's chat."""
        mac = mac_ui.mac
        with patch.object(mac, "_row", return_value={"kCGWindowOwnerPID": 77}), patch.object(mac, "Quartz") as q, \
                patch.object(mac, "_require_accessibility"):
            with mac.keys_to(5):
                mac.type_char("1")
            q.CGEventPost.assert_not_called()
            self.assertEqual({c.args[0] for c in q.CGEventPostToPid.call_args_list}, {77})
            mac.type_char("1")
            self.assertEqual(q.CGEventPost.call_count, 2)

    def test_pointer_position_is_read_whichever_way_it_is_asked(self) -> None:
        """it read 0,0, so every flight began in the corner and grabbing the mouse didn't stop her."""
        import ctypes
        from ctypes import wintypes
        pair, point = (ctypes.c_long * 2)(), wintypes.POINT()
        with patch.object(mac_ui.mac, "_cursor", return_value=(-812.4, 640.9)):
            mac_ui.mac._User32().GetCursorPos(pair)
            mac_ui.mac._User32().GetCursorPos(ctypes.byref(point))
        self.assertEqual((pair[0], pair[1], point.x, point.y), (-812, 640, -812, 640))

    def test_new_commands(self) -> None:
        self.assertEqual(pilot.parse('drag "a.txt" to "Photos"'), ("drag", {"text": "a.txt", "to": "Photos"}))
        self.assertIsNone(pilot.parse('drag "a.txt"'))
        self.assertEqual(pilot.parse('show "Export"'), ("show", {"text": "Export"}))
        self.assertEqual(pilot.parse('scroll down "Group chat"'), ("scroll", {"keys": "pagedown", "name": "Group chat"}))

    def test_a_run_of_clicks_asks_the_model_once_even_with_a_repeated_digit(self) -> None:
        keys = [f"{k} (Button)" for k in "0123456789+=CMPQRSTU"]
        page = 'x\n{"window": "Calculator", "elements": %s, "hwnd": 9, "text": ["%s"]}'
        clicks, rounds = [], []

        def tool(_conv, name, args, _said=""):
            if name == "desktop_elements":
                return page % (str(keys).replace("'", '"'), "11+22 = 33" if len(clicks) == 6 else "".join(clicks))
            clicks.append(args["name"])
            return "Clicked it."

        def commands(*_):
            rounds.append(1)
            return ['click "1"\nclick "1"\nclick "+"\nclick "2"\nclick "2"\nclick "="\ndone "11 + 22 = 33"\n']

        with patch.object(pilot, "_commands", commands), patch.object(pilot, "_Stop", lambda: NS(
                why="", mark=lambda: None, moved=lambda: False, close=lambda: None)):
            said = "".join(pilot.run("t", "add 11 and 22", tool))
        self.assertEqual((clicks, len(rounds), said), (list("11+22="), 1, "11 + 22 = 33"))

    def test_a_changed_window_ends_the_run_of_clicks(self) -> None:
        page = 'x\n{"window": "%s", "elements": ["A (Button)", "B (Button)"], "hwnd": 9}'
        self.assertTrue(pilot._same_controls(page % "One", page % "One"))
        self.assertFalse(pilot._same_controls(page % "One", page % "Two"))

    def test_an_answer_is_not_said_twice(self) -> None:
        page = 'x\n{"window": "Settings", "elements": ["Appearance (Button)"], "hwnd": 9}'
        lines = ['show "Appearance"\nsay "Appearance is in the sidebar."\n', 'done "Appearance is in the sidebar on the left."\n']
        with patch.object(pilot, "_commands", lambda *_: [lines.pop(0)]), patch.object(pilot, "_Stop", lambda: NS(
                why="", mark=lambda: None, moved=lambda: False, close=lambda: None)):
            said = "".join(pilot.run("t", "show me Appearance", lambda _c, name, _a, _s="": page if name == "desktop_elements" else "Showed it."))
        self.assertEqual(said.strip(), "Appearance is in the sidebar.")

    def test_select_all_needs_to_be_asked_for(self) -> None:
        page, pressed = 'x\n{"window": "Doc", "elements": ["Text field (Edit)"], "hwnd": 9}', []

        def tool(_c, name, args, _s=""):
            if name == "desktop_keys":
                pressed.append(args["keys"])
            return page if name == "desktop_elements" else "Typed it."
        for said in ("type hello", "replace the text with hello"):
            with patch.object(pilot, "_commands", lambda *_: ['press cmd+a\ntype "hello"\n']), \
                    patch.object(pilot, "_Stop", lambda: NS(why="", mark=lambda: None, moved=lambda: False, close=lambda: None)):
                list(pilot.run("t", said, tool))
            self.assertEqual(bool(pressed), said.startswith("replace"))
        with patch.object(pilot, "_in_one_line", return_value=True), patch.object(pilot, "_commands", lambda *_: ['press cmd+a\n']), \
                patch.object(pilot, "_Stop", lambda: NS(why="", mark=lambda: None, moved=lambda: False, close=lambda: None)):
            pressed.clear()
            list(pilot.run("t", "save it as budget", tool))
        self.assertTrue(pressed)        # a file name may be replaced

    def test_menu_moves_never_touch_the_menu_bar_again(self) -> None:
        moves = []
        def where(pt):
            pt[0], pt[1] = 100, 12
        with patch.object(dc, "_user32") as user, patch.object(dc.killswitch, "cancelled", return_value=False), \
                patch.object(dc.auto.mac, "_screens", return_value=[(1, (0, 0, 1920, 1080), None, True)]), \
                patch.object(dc.time, "sleep"):
            user.GetCursorPos.side_effect = where
            user.SetCursorPos.side_effect = lambda x, y: moves.append((x, y))
            dc._menu_path(180, 70)
        self.assertEqual(moves[-1], (180, 70))
        self.assertTrue(all(x == 100 for x, y in moves if y < 40))

    def test_a_link_that_moved_a_little_is_still_the_link(self) -> None:
        rows = [dc._El("Lofi", "Hyperlink", 500, 900, False), dc._El("Lofi", "Hyperlink", 502, 330, False)]
        with patch.object(dc, "_snapshot", return_value=rows):
            self.assertIs(dc._shifted(None, "Lofi", ["Hyperlink", 500, 300]), rows[1])
            self.assertIsNone(dc._shifted(None, "Lofi", ["Hyperlink", 500, 620]))
            self.assertIsNone(dc._shifted(None, "Lofi", ["Button", 500, 300]))

    def test_a_link_bubble_is_not_the_window_in_front(self) -> None:
        from halo import mac_win32 as mac
        def row(n, x, y, w, h):
            return {"kCGWindowNumber": n, "kCGWindowOwnerPID": 5, "kCGWindowLayer": 0,
                    "kCGWindowBounds": {"X": x, "Y": y, "Width": w, "Height": h}}
        rows = [row(1, 0, 900, 300, 24), row(2, 200, 80, 700, 300), row(3, 0, 0, 1900, 1000)]
        with patch.object(mac, "_front_pid", return_value=5), patch.object(mac, "_ax_get", return_value="w"), \
                patch.object(mac.Quartz, "CGWindowListCopyWindowInfo", return_value=rows), \
                patch.object(mac, "_ax_box", return_value=(0, 0, 1900, 1000)):
            self.assertEqual(dc._user32.GetForegroundWindow(), 3)

    def test_a_long_title_cut_short_is_found(self) -> None:
        title = "2 HOURS Rainy Lofi Music Midnight Focus Beats for Work & Study"
        with patch.object(dc, "_snapshot", return_value=[dc._El(title, "Hyperlink", 5, 5, False)]):
            self.assertEqual(dc._find(None, title[:55]).name, title)
            self.assertIsNone(dc._find(None, "2 HOURS Rai"))

    def test_nothing_is_dragged_to_the_trash(self) -> None:
        box = dc._El("a", "", 5, 5, False, 4, 4)
        with patch.object(dc, "_find", side_effect=[box, box._replace(name="Trash")]), patch.object(dc, "_glide"), \
                patch.object(dc, "_user32") as user, patch.object(dc.auto.mac, "drag") as drag, \
                patch.object(dc.killswitch, "cancelled", return_value=False):
            user.GetForegroundWindow.return_value = 9
            dc._mouse("desktop_drag", NS(Name="Finder", NativeWindowHandle=9), {"name": "a", "to": "Trash"})
        drag.assert_not_called()


if __name__ == "__main__":
    unittest.main()


def test_macos_names_are_loaded_before_any_thread_needs_them():
    import subprocess
    import sys
    code = ("import halo, ApplicationServices as AX, Quartz; "
            "assert 'AXUIElementCopyAttributeValue' in vars(AX) and 'CGEventPost' in vars(Quartz)")
    subprocess.run([sys.executable, "-c", code], check=True, timeout=30)


def test_a_save_box_name_is_filled_in_and_anything_else_is_typed(monkeypatch):
    from halo import mac_win32 as mac
    field = {"AXRole": "AXTextField", "AXValue": "Untitled"}
    monkeypatch.setattr(mac, "_row", lambda _h: {"kCGWindowOwnerPID": 7})
    monkeypatch.setattr(mac, "_in_a_panel", lambda _p: True)
    monkeypatch.setattr(mac, "_ax_get", lambda el, name: field if name == "AXFocusedUIElement" else el.get(name))

    class FakeAX:
        AXUIElementCreateSystemWide = staticmethod(lambda: {})
        AXUIElementSetAttributeValue = staticmethod(lambda el, _name, value: el.update(AXValue=value))

    monkeypatch.setattr(mac, "AX", FakeAX)
    assert mac.fill_panel_field(1, "Halo note") and field["AXValue"] == "Halo note"
    field["AXSubrole"] = "AXSecureTextField"
    assert not mac.fill_panel_field(1, "secret") and field["AXValue"] == "Halo note"
    del field["AXSubrole"]
    monkeypatch.setattr(mac, "_in_a_panel", lambda _p: False)
    assert not mac.fill_panel_field(1, "hello") and field["AXValue"] == "Halo note"
