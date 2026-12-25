"""Clicking what she saw: places in a picture, what may be clicked without asking, and one look per request."""
import contextlib
import sys
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

import pytest

if sys.platform != "darwin":
    pytest.skip("macOS only", allow_module_level=True)

from halo import desktop as dc, mac_ui, pilot

PAGE = '{"window": "Claude", "elements": ["Send (Button)"], "hwnd": 9}'


def row(n, owner, box, layer=0, ours=False):
    return {"id": n, "owner": owner, "layer": layer, "box": box, "ours": ours, "screen": owner == "Dock"}


class Commands(unittest.TestCase):
    def test_places_are_read(self) -> None:
        self.assertEqual(pilot.parse('click "Calendar" 2:640,360 double')[1] | {}, {
            "at": (2, 640, 360), "id": None, "name": "Calendar", "double": True, "right": False})
        self.assertEqual(pilot.parse('click "1:2,3"')[1].get("at"), None)       # a name is not a place
        self.assertEqual(pilot.parse('drag "Force Quit" 2:9,8 to 1:7,6')[1]["end"], (1, 7, 6))
        self.assertEqual(pilot.parse('quit "TextEdit" force'), ("quit", {"text": "TextEdit", "force": True}))

    def test_a_site_is_known_by_its_name(self) -> None:
        for address, name in (("https://en.wikipedia.org/wiki/2026_F1", "wikipedia"), ("youtube.com/results?search_query=a.b", "youtube"),
                              ("https://calendar.google.com", "google"), ("www.github.com", "github")):
            self.assertEqual(pilot._opened_name(address), name)

    def test_a_page_whose_title_does_not_name_its_site(self) -> None:
        rounds = []

        def commands(*_):
            rounds.append(1)
            return ['open "https://x.org/a"\n' if len(rounds) == 1 else 'done "Read it."\n']
        stop = NS(why="", mark=lambda: None, moved=lambda: False, close=lambda: None)
        with patch.object(pilot, "_commands", commands), patch.object(pilot, "_Stop", lambda: stop), patch.object(pilot.time, "sleep"):
            said = "".join(pilot.run("t", "read that page", lambda _c, n, a, _s="": "Opened it." if n != "desktop_elements"
                                     else "no window" if a["app"] else PAGE))
        self.assertEqual(said, "Read it.")

    def test_a_place_on_the_second_display(self) -> None:
        views = [{"box": (0, 0, 1920, 1080), "size": (1280, 720), "k": 1280 / 1920},
                 {"box": (1920, 0, 3840, 1080), "size": (1280, 720), "k": 1280 / 1920}]
        with patch.object(dc, "VIEWS", views):
            self.assertEqual(dc.spot(2, 640, 360), (2880, 540))
            self.assertIsNone(dc.spot(3, 1, 1))
            self.assertIsNone(dc.spot(1, 1500, 10))


class Asking(unittest.TestCase):
    def test_what_he_said_is_not_asked_back(self) -> None:
        for label, said in (("Close", "close this tab"), ("Delete", "just click delete"), ("Delete", "discard the changes"),
                            ("Calendar", "click calendar"), ("Remove", "remove it"), ("Replace", "replace the old one")):
            self.assertFalse(dc.must_ask(label, said), (label, said))

    def test_these_always_wait_for_a_yes(self) -> None:
        for label, said in (("Send", "send it"), ("Buy now", "buy it"), ("Allow", "click allow"), ("Empty Trash", "delete it"),
                            ("Delete All", "delete it"), ("Delete Permanently", "delete this"), ("Delete", "open the folder"),
                            ("Delete and Send", "delete it"), ("Replace", "save it as f1 test"), ("Close", "make it bigger")):
            self.assertTrue(dc.must_ask(label, said), (label, said))


class Clicking(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(patch.object(mac_ui, "UIAutomationInitializerInThread", contextlib.nullcontext))
        self.rows = [row(1, "Halo OS", (0, 0, 3000, 1000), 25, True), row(2, "loginwindow", (100, 100, 400, 400), 8),
                     row(3, "Brave Browser", (0, 0, 1900, 1000))]
        self.enterContext(patch.object(dc, "_UNDER", list(self.rows)))
        self.now = self.enterContext(patch.object(mac_ui, "stacked", return_value=self.rows))
        self.real = self.enterContext(patch.object(mac_ui, "element_at", return_value={"name": "Force Quit", "role": "AXButton", "subrole": ""}))
        self.click = self.enterContext(patch.object(dc, "click_at", return_value=True))
        self.focus = self.enterContext(patch.object(dc, "focus"))
        self.enterContext(patch.object(dc, "_user32")).GetForegroundWindow.return_value = 7

    def go(self, said="force quit it", **more):
        return dc.run("desktop_click", {"name": "Force Quit", "at": (200, 200), **more}, said)

    def test_a_system_window_that_is_in_no_list(self) -> None:
        self.assertTrue(self.go().startswith("Clicked "))
        self.focus.assert_not_called()

    def test_a_window_on_the_other_display_comes_forward_first(self) -> None:
        self.go(at=(1000, 500))
        self.focus.assert_called_once_with(3)

    def test_nothing_is_clicked_when_something_got_in_the_way(self) -> None:
        self.now.return_value = [row(9, "Mail", (0, 0, 900, 900)), *self.rows]
        self.assertIn("changed", self.go())
        self.click.assert_not_called()

    def test_macos_permission_boxes_are_his(self) -> None:
        box = [row(4, "UserNotificationCenter", (100, 100, 400, 400), 8)]
        self.now.return_value = box
        with patch.object(dc, "_UNDER", box):
            self.assertIn("only you can", self.go("click allow"))
        self.click.assert_not_called()

    def test_the_real_button_decides_not_her_name_for_it(self) -> None:
        self.real.return_value = {"name": "Send", "role": "AXButton", "subrole": ""}
        self.assertIn("confirm", self.go(name="blue arrow"))
        self.click.assert_not_called()

    def test_closing_a_tab_never_closes_the_window(self) -> None:
        self.real.return_value = {"name": "", "role": "AXButton", "subrole": "AXCloseButton"}
        self.assertIn("whole window", self.go("close this tab", name="Close"))
        self.click.assert_not_called()

    def test_a_yes_is_only_for_what_was_asked(self) -> None:
        self.real.return_value = {"name": "Send", "role": "AXButton", "subrole": ""}
        held = self.go(name="arrow")
        self.real.return_value = {"name": "Delete", "role": "AXButton", "subrole": ""}
        self.assertIn("left it", dc.execute(held["action"], held["args"]))
        self.click.assert_not_called()


class OneLook(unittest.TestCase):
    def drive(self, reply, said="close the calendar tab", changed=True):
        looks = []

        def commands(*_):
            looks.append(1)
            return [reply if len(looks) == 1 else 'done "Checked."\n']
        view = [{"jpeg": b"x", "box": (0, 0, 1920, 1080), "size": (1280, 720), "k": 1280 / 1920}]
        stop = NS(why="", mark=lambda: None, moved=lambda: False, close=lambda: None)
        with patch.object(pilot, "_commands", commands), patch.object(pilot, "_Stop", lambda: stop), \
                patch.object(pilot, "run_tool", side_effect=lambda _c, n, _a, _s="": PAGE if n == "desktop_elements" else "Clicked it."), \
                patch.object(dc, "grab_views", return_value=view), patch.object(dc, "may_send", return_value=True), \
                patch.object(dc, "looks_changed", return_value=changed), patch.object(pilot.time, "sleep"), \
                patch.object(pilot.window_ops, "inventory", return_value=[]):
            return "".join(pilot.run("t", said)), len(looks)

    def test_done_in_the_same_answer_is_believed_when_the_screen_changed(self) -> None:
        self.assertEqual(self.drive('click "x" 1:5,5\ndone "Closed it."\n'), ("Closed it.", 1))

    def test_and_looked_at_again_when_it_did_not(self) -> None:
        self.assertEqual(self.drive('click "x" 1:5,5\ndone "Closed it."\n', changed=False), ("Checked.", 2))

    def test_quitting_needs_his_words(self) -> None:
        with patch.object(pilot, "_quit", return_value="Verified TextEdit is closed.") as quit_:
            self.drive('quit "TextEdit" force\ndone "Gone."\n', "make it bigger")
            quit_.assert_not_called()
            self.drive('quit "TextEdit" force\ndone "Gone."\n', "quit text edit")
            quit_.assert_called_with("TextEdit", False)
            self.drive('quit "TextEdit" force\ndone "Gone."\n', "force quit text edit")
            quit_.assert_called_with("TextEdit", True)

    def test_no_picture_leaves_with_a_password_field_open(self) -> None:
        with patch.object(mac_ui, "UIAutomationInitializerInThread", contextlib.nullcontext), \
                patch.object(mac_ui, "GetFocusedControl", return_value=NS(IsPassword=True)):
            self.assertFalse(dc.may_send(9))


class Instructions(unittest.TestCase):
    def test_what_she_read_goes_with_her_to_the_next_app(self) -> None:
        asked = []

        def commands(msgs, *_):
            asked.append(msgs[1]["content"])
            return ['remember "Dec 24, 7 PM"\nopen "Notes"\n' if len(asked) == 1 else 'done "Got it."\n']
        stop = NS(why="", mark=lambda: None, moved=lambda: False, close=lambda: None)
        with patch.object(pilot, "_commands", commands), patch.object(pilot, "_Stop", lambda: stop), patch.object(pilot.time, "sleep"):
            "".join(pilot.run("t", "copy my shift to a note", lambda _c, n, _a, _s="": PAGE if n == "desktop_elements" else "Opened Notes."))
        self.assertNotIn("Dec 24", asked[0])
        self.assertIn("Dec 24, 7 PM", asked[1])

    def test_a_whole_page_is_read_and_only_shown_once(self) -> None:
        asked = []

        def commands(msgs, *_):
            asked.append(msgs[1]["content"])
            return [('read "points"\n', 'remember "442 points"\nopen "Notes"\n', 'done "Got it."\n')[len(asked) - 1]]
        stop = NS(why="", mark=lambda: None, moved=lambda: False, close=lambda: None)
        answers = {"desktop_elements": PAGE, "desktop_read": "PAGE:Antonelli 442"}
        with patch.object(pilot, "_commands", commands), patch.object(pilot, "_Stop", lambda: stop), patch.object(pilot.time, "sleep"):
            "".join(pilot.run("t", "note the points", lambda _c, n, _a, _s="": answers.get(n, "Opened Notes.")))
        self.assertIn("Antonelli 442", asked[1])
        self.assertNotIn("Antonelli 442", asked[2])
        self.assertIn("442 points", asked[2])

    def test_a_long_page_keeps_the_part_that_matters(self) -> None:
        text = "Start here.\n" + "filler words about racing\n" * 6000 + "Champion: Antonelli, Mercedes, 442 points\n" + "more filler racing\n" * 6000
        got = dc.passages(text, "who was champion and how many points")
        self.assertIn("Antonelli, Mercedes, 442", got)
        self.assertLess(len(got), 20000)

    def test_private_pages_are_not_read(self) -> None:
        win = NS(Name="Sign in - Bank", NativeWindowHandle=9)
        with patch.object(mac_ui, "UIAutomationInitializerInThread", contextlib.nullcontext), patch.object(dc, "_window", return_value=win), \
                patch.object(mac_ui, "page_text") as words:
            self.assertIn("private", dc.run("desktop_read", {"about": "x"}, ""))
        words.assert_not_called()


@unittest.skipUnless(sys.platform == "darwin", "the Mac cursor")
class CursorOnScreen(unittest.TestCase):
    def shown(self, *rounds: str, take: int = 99, **kw) -> list[dict]:
        from halo import cursor as visuals
        sent, rounds = [], iter(rounds)
        stop = NS(why="", mark=lambda: None, moved=lambda: False, close=lambda: None)
        tool = lambda _c, n, _a, _s="": PAGE if n == "desktop_elements" else "Clicked “Save”."      # noqa: E731
        with patch.object(visuals, "send", sent.append), patch.object(pilot, "_commands", lambda *_: [next(rounds)]), \
                patch.object(pilot, "_Stop", lambda: stop), patch.object(pilot.time, "sleep"):
            run = pilot.run("t", "save it and tell me", tool, **kw)
            for _ in zip(range(take), run):
                pass
            run.close()
        return sent

    def test_it_says_each_step_and_leaves_when_done(self) -> None:
        sent = self.shown('click "Save"\n', 'done "Saved."\n', 'done "Saved."\n', 'done "Saved."\n')
        words = [m.get("text") for m in sent]
        for step in ("Looking at the screen", "Working out the next step", "Clicking Save", "Done"):
            self.assertIn(step, words)
        self.assertEqual((sent[-1]["cursor"], sent[-1]["text"]), ("done", "Done"))
        self.assertLess(sent[-1]["hide_in"], 1)
        self.assertTrue(all("hide_in" in m for m in sent))      # whatever happens, it never stays for good

    def test_a_chat_never_shows_it(self) -> None:
        self.assertEqual([m["cursor"] for m in self.shown("pass\n", may_pass=True)], ["hide"])

    def test_cut_off_halfway_it_leaves(self) -> None:
        self.assertEqual(self.shown('say "One moment."\n', 'say "Still going."\n', take=1)[-1], {"cursor": "hide"})

    def test_labels(self) -> None:
        rows = [{"process": "Calendar"}]
        for line, label in (("press cmd+s", "Pressing Cmd+S"), ("window 1 snap left", "Snapping Calendar left"), ("scroll down", "Scrolling down"),
                            ('open "https://www.github.com/a/b"', "Opening github.com"), ('read "points"', "Reading the page"),
                            ('click "Song" 1:5,5 double', "Double-clicking Song"), ('quit "Chess"', "Quitting Chess")):
            self.assertEqual(" ".join(pilot._doing(*pilot.parse(line), rows)), label)


class Windows(unittest.TestCase):
    def test_a_full_size_window_can_be_snapped(self) -> None:
        """the browser filled the screen, so "put it on the right half" failed four times."""
        from halo import window_ops as ops
        now = [(0, 0, 1920, 1080)]
        work = NS(left=0, top=0, right=1920, bottom=1080)
        with patch.object(ops, "_user") as user, patch.object(ops, "_bounds", side_effect=lambda _h: now[0]):
            user.IsZoomed.side_effect = lambda _h: now[0] == (0, 0, 1920, 1080)
            user.IsIconic.return_value = 0
            user.MonitorFromWindow.return_value = 1
            user.SetWindowPos.side_effect = lambda _h, _a, x, y, w, h, _f: now.__setitem__(0, (x, y, x + w, y + h))
            self.assertTrue(ops._place(5, {"handle": 1, "work": work}, "right", lambda: True))
        self.assertEqual(now[0], (960, 0, 1920, 1080))

    @unittest.skipUnless(sys.platform == "darwin", "a Mac rule")
    def test_a_window_that_only_grows_so_far_counts_as_maximized(self) -> None:
        from halo import window_ops as ops
        for grown, worked in (((0, 0, 1050, 1050), True), ((0, 0, 600, 600), False)):
            now = [(0, 0, 600, 600)]
            with patch.object(ops, "_user") as user, patch.object(ops, "_bounds", side_effect=lambda _h: now[0]), \
                    patch.object(ops, "_wait", side_effect=lambda test, *_: test()):
                user.IsZoomed.return_value = user.IsIconic.return_value = 0
                user.ShowWindowAsync.side_effect = lambda *_: now.__setitem__(0, grown)
                self.assertEqual(ops._show(5, "maximize", lambda: True), worked)

    @unittest.skipUnless(sys.platform == "darwin", "a Mac rule")
    def test_a_minimized_window_is_not_a_failure(self) -> None:
        from halo import window_ops as ops
        gone = []
        with patch.object(ops, "_user") as user, patch.object(ops, "_pid", return_value=7), patch.object(ops, "_bounds", return_value=(0, 0, 9, 9)), \
                patch.object(ops, "inventory", return_value=[{"hwnd": 5, "pid": 7, "process": "TextEdit"}]):
            user.ShowWindowAsync.side_effect = lambda *_: gone.append(1)
            user.IsIconic.side_effect = lambda _h: bool(gone)
            user.IsWindowVisible.side_effect = lambda _h: not gone
            self.assertTrue(ops.execute("minimize", 5)["ok"])

    def test_a_save_box_can_be_read(self) -> None:
        from halo import mac_win32 as mac
        bounds = {"X": 329, "Y": 446, "Width": 390, "Height": 218}
        tree = {("app", "AXWindows"): ["doc"], ("doc", "AXChildren"): ["button", "sheet"], ("sheet", "AXRole"): "AXSheet"}
        boxes = {"doc": (58, 30, 931, 1050), "sheet": (329, 446, 390, 218), "button": (329, 446, 390, 218)}
        with patch.object(mac, "_require_accessibility"), patch.object(mac, "_row", return_value={"kCGWindowOwnerPID": 7, "kCGWindowBounds": bounds}), \
                patch.object(mac.AX, "AXUIElementCreateApplication", return_value="app"), \
                patch.object(mac, "_ax_get", side_effect=lambda e, n: tree.get((e, n))), patch.object(mac, "_ax_box", side_effect=boxes.get):
            self.assertEqual(mac._ax_window(9), "sheet")

    def test_typing_reaches_a_save_box_but_never_another_app(self) -> None:
        from halo import mac_win32 as mac
        tree = {("sys", "AXFocusedUIElement"): "field", ("field", "AXParent"): "sheet", ("sheet", "AXRole"): "AXSheet"}
        for front, parent, direct in ((7, "sheet", 0), (7, None, 7), (8, "sheet", 7)):
            tree[("field", "AXParent")] = parent
            with patch.object(mac, "_row", return_value={"kCGWindowOwnerPID": 7}), patch.object(mac, "_front_pid", return_value=front), \
                    patch.object(mac.AX, "AXUIElementCreateSystemWide", return_value="sys"), \
                    patch.object(mac.AX, "AXUIElementGetPid", return_value=(0, 7)), \
                    patch.object(mac, "_ax_get", side_effect=lambda e, n: tree.get((e, n))), mac.keys_to(5):
                self.assertEqual(mac._keys_for.pid, direct, (front, parent))


if __name__ == "__main__":
    unittest.main()
