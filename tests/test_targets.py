import contextlib
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from halo import desktop as dc


class PilotTargets(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(patch.object(dc.auto, "UIAutomationInitializerInThread", contextlib.nullcontext))
        if dc.MAC:
            self.enterContext(patch.object(dc.auto, "can_see", return_value=True))
        self.win = SimpleNamespace(NativeWindowHandle=42, Name="Notepad")
        self.window = self.enterContext(patch.object(dc, "_window", return_value=self.win))
        self.focus = self.enterContext(patch.object(dc, "focus", return_value=True))
        self.keys = self.enterContext(patch.object(dc, "press"))
        self.click = self.enterContext(patch.object(dc, "click_at"))

    def test_stale_screen_refuses_keyboard_mouse_and_text(self) -> None:
        for tool in ("desktop_keys", "desktop_click", "desktop_type", "desktop_point"):
            result = dc.run(tool, {"hwnd": 33}, "")
            self.assertIn("window changed", result)
        self.focus.assert_not_called()
        self.click.assert_not_called()
        self.keys.assert_not_called()

    def test_missing_app_does_not_fall_back_to_foreground(self) -> None:
        self.window.return_value = None
        self.assertIn("gone", dc.execute("keys", {"keys": "ctrl+a", "app": "Notepad"}))
        self.keys.assert_not_called()

    def test_risky_key_confirmation_pins_original_window(self) -> None:
        hold = dc.run("desktop_keys", {"keys": "alt+f4"}, "")
        self.assertIn("confirm", hold)
        self.win.NativeWindowHandle = 99
        self.assertIn("changed", dc.execute(hold["action"], hold["args"]))
        self.keys.assert_not_called()

    def test_key_aliases_still_require_approval(self) -> None:
        for combo in ("control+w", "del", "shift+ctrl+w"):
            self.assertIn("confirm", dc.run("desktop_keys", {"keys": combo}, ""))
        self.keys.assert_not_called()

    def test_confirmation_cannot_click_another_close_button(self) -> None:
        close = dc._El("Close", "Button", 100, 200, False)
        with patch.object(dc, "_snapshot", side_effect=[[close], [close._replace(x=500)]]):
            hold = dc.run("desktop_click", {"name": "Close"}, "")
            self.assertIn("confirm", hold)
            self.assertIn("changed", dc.execute(hold["action"], hold["args"]))
        self.click.assert_not_called()

    def test_named_lookup_uses_fresh_positions_and_word_boundaries(self) -> None:
        ctrl = dc._El("Unmute", "Button", 10, 20, False)
        with patch.object(dc, "_snapshot", return_value=[ctrl]) as snapshot:
            self.assertEqual(dc._find(self.win, "Unmute"), ctrl)
            snapshot.assert_called_once_with(self.win, fresh=True)
            self.assertIsNone(dc._find(self.win, "mute"))

    def test_focus_failure_blocks_input(self) -> None:
        self.focus.return_value = False
        self.assertIn("focus", dc.run("desktop_click", {"name": "Text editor"}, ""))
        self.assertIn("focus", dc.run("desktop_keys", {"keys": "ctrl+a"}, ""))
        self.click.assert_not_called()
        self.keys.assert_not_called()

    def test_lost_focus_stops_typing(self) -> None:
        typed = patch.object(dc.auto.mac, "type_char") if dc.MAC else contextlib.nullcontext()
        with patch.object(dc, "_user32") as user, typed as char:
            user.GetForegroundWindow.side_effect = [42, 99]
            self.assertFalse(dc.type_text("abc", 42))
            if dc.MAC:
                char.assert_called_once_with("a")
            else:
                self.assertEqual(user.SendInput.call_count, 2)

    def test_virtual_desktop_includes_portrait_and_negative_coordinates(self) -> None:
        with patch.object(dc, "_user32") as user:
            user.GetSystemMetrics.side_effect = [-1080, -400, 4080, 2320] * 3
            for x in (-1080, 1920):
                rect = SimpleNamespace(left=x, top=-400, right=x+1080, bottom=1520)
                self.assertEqual(dc._capture_box(rect), (x, -400, x+1080, 1520))
            rect.left = 3100
            self.assertIsNone(dc._capture_box(rect))

    def test_visual_confirmation_rechecks_the_target(self) -> None:
        hit = dc._El("Delete", "Button", 10, 20, False)
        with patch.object(dc, "_snapshot", return_value=[]), patch.object(dc, "_locate", return_value=hit):
            hold = dc.run("desktop_point", {"target": "trash icon"}, "")
            self.assertIn("Delete", hold["confirm"])
            self.assertIn("changed", dc.execute(hold["action"], hold["args"]))
        self.click.assert_not_called()


def test_zoom_keys_work_and_an_unknown_key_presses_nothing(monkeypatch):
    import pytest
    from halo import desktop
    sent = []
    monkeypatch.setattr(desktop._user32, "keybd_event", lambda vk, _s, up, _e: sent.append((vk, up)), raising=False)
    for combo in ("cmd+plus", "cmd++", "cmd+="):
        sent.clear()
        desktop.press(combo)
        assert (0xBB, 0) in sent and len(sent) == 4
    sent.clear()
    with pytest.raises(ValueError):
        desktop.press("cmd+banana")
    assert sent == []
