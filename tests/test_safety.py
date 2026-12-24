"""Safety gate and dispatcher tests. The controller is faked, so no real input is sent."""

import unittest
from unittest.mock import MagicMock, patch

from gemini_live_cu.controller import DesktopController
from gemini_live_cu.focus import FocusError
from gemini_live_cu.keys import expand_keys
from gemini_live_cu.safety import ConfirmationGate
from gemini_live_cu.tools import ToolDispatcher


class GateTests(unittest.TestCase):
    def setUp(self):
        self.gate = ConfirmationGate()

    def gated(self, tool, **args):
        return self.gate.evaluate(tool, args)[0]

    def test_sensitive_hotkey_spellings(self):
        for keys in (
            ["cmd", "q"], ["cmd+q"], ["command", "q"], ["Command + Q"], ["super+q"],
            ["cmd", "shift", "q"], ["cmd", "a", "q"], ["cmd", "w"], ["cmd", "return"],
            ["cmd", "\n"], ["control+c"], ["cmd", "shift", "delete"],
        ):
            with self.subTest(keys=keys):
                self.assertTrue(self.gated("press_hotkey", keys=keys))

    def test_ordinary_hotkeys(self):
        for keys in (["cmd", "c"], ["cmd+space"], ["enter"], ["cmd", "t"], ["q"]):
            with self.subTest(keys=keys):
                self.assertFalse(self.gated("press_hotkey", keys=keys))

    def test_text_patterns(self):
        for text in ("rm -rf x", "/bin/rm x", "ls; rm x", "sudo ls", "pkill foo", "killall Dock"):
            with self.subTest(text=text):
                self.assertTrue(self.gated("type_text", text=text))
        for text in ("the platform is ready", "confirm it", "skill set"):
            with self.subTest(text=text):
                self.assertFalse(self.gated("type_text", text=text))

    def test_description_keywords(self):
        for desc in ("Send the email", "Sending a reply", "Resend invite", "Delete file", "Payment"):
            with self.subTest(desc=desc):
                self.assertTrue(self.gated("click", action_description=desc))
        for desc in ("Click the Information tab", "Drag the window border"):
            with self.subTest(desc=desc):
                self.assertFalse(self.gated("click", action_description=desc))


class DispatcherTests(unittest.TestCase):
    def setUp(self):
        self.controller = MagicMock()
        self.controller.press_hotkey.side_effect = lambda keys: {"status": "ok"}
        self.controller.type_text.side_effect = lambda **kw: {"status": "ok"}
        self.gate = ConfirmationGate(min_delay_sec=0)
        self.dispatcher = ToolDispatcher(self.controller, self.gate)

    def stage_quit(self):
        result, _ = self.dispatcher.execute("press_hotkey", {"keys": ["cmd+q"]})
        self.assertEqual(result["status"], "confirmation_required")
        return result["action_id"]

    def type_zen(self):
        return self.dispatcher.execute("type_text", {"text": "Zen"})

    def test_other_actions_skipped_until_confirmed(self):
        action_id = self.stage_quit()
        result, modified = self.type_zen()
        self.assertEqual(result["status"], "skipped_pending_confirmation")
        self.assertEqual(result["action_id"], action_id)
        self.assertFalse(modified)
        self.controller.press_hotkey.assert_not_called()
        self.controller.type_text.assert_not_called()

        self.dispatcher.execute("confirm_pending_action", {"action_id": action_id})
        self.controller.press_hotkey.assert_called_once()
        self.assertEqual(self.type_zen()[0]["status"], "ok")

    def test_cancel_unblocks_without_executing(self):
        action_id = self.stage_quit()
        self.dispatcher.execute("cancel_pending_action", {"action_id": action_id})
        self.assertEqual(self.type_zen()[0]["status"], "ok")
        self.controller.press_hotkey.assert_not_called()

    def test_expiry_unblocks(self):
        self.stage_quit()
        self.gate.expiry_sec = -1
        self.assertEqual(self.type_zen()[0]["status"], "ok")


class ApprovalTests(DispatcherTests):
    """Clicks on the control page, and which window approved actions go to."""

    def test_click_skips_minimum_delay_but_voice_does_not(self):
        self.gate.min_delay_sec = 60
        action_id = self.stage_quit()
        result, _ = self.dispatcher.execute("confirm_pending_action", {"action_id": action_id})
        self.assertEqual(result["status"], "error")
        self.assertEqual(self.dispatcher.decide(action_id, True)[0]["status"], "ok")
        self.controller.press_hotkey.assert_called_once()

    def test_click_cancel(self):
        self.assertEqual(self.dispatcher.decide(self.stage_quit(), False)[0]["status"], "cancelled")
        self.controller.press_hotkey.assert_not_called()

    def test_original_window_restored_first(self):
        self.dispatcher.decide(self.stage_quit(), True)
        names = [c[0] for c in self.controller.mock_calls]
        self.assertEqual(names, ["capture_focus", "restore_focus", "press_hotkey"])
        self.controller.restore_focus.assert_called_once_with(
            self.controller.capture_focus.return_value
        )

    def test_keystroke_refused_if_window_cannot_be_restored(self):
        self.controller.restore_focus.side_effect = FocusError("gone")
        result, modified = self.dispatcher.decide(self.stage_quit(), True)
        self.assertEqual((result["status"], modified), ("error", False))
        self.controller.press_hotkey.assert_not_called()

    def test_spoken_yes_allowed_when_window_was_never_known(self):
        self.controller.capture_focus.return_value = None
        self.controller.restore_focus.side_effect = FocusError("unknown")
        action_id = self.stage_quit()
        result, _ = self.dispatcher.execute("confirm_pending_action", {"action_id": action_id})
        self.assertEqual(result["status"], "ok")


class KeyTests(unittest.TestCase):
    def test_expand_keys(self):
        self.assertEqual(expand_keys(["Command+Q"]), ["cmd", "Q"])
        self.assertEqual(expand_keys(["cmd", "+"]), ["cmd", "+"])
        self.assertEqual(expand_keys([" "]), ["space"])
        self.assertEqual(expand_keys(["", "  "]), [])

    def test_controller_uses_expanded_keys(self):
        with patch("gemini_live_cu.controller.KeyboardController") as keyboard, patch(
            "gemini_live_cu.controller.MouseController"
        ) as mouse:
            mouse.return_value.position = (5, 5)
            controller = DesktopController(
                MagicMock(), MagicMock(is_stopped=False, is_paused=False)
            )
            self.assertEqual(controller.press_hotkey(["command+t"])["keys"], ["cmd", "t"])
            keyboard.return_value.tap.assert_called_once_with("t")
            with self.assertRaises(ValueError):
                controller.press_hotkey([])


if __name__ == "__main__":
    unittest.main()
