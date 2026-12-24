"""Desktop action tests. Mouse, keyboard and system commands are faked."""

import unittest
from unittest.mock import MagicMock, patch

from gemini_live_cu import apps
from gemini_live_cu.controller import SCROLL_AMOUNTS, DesktopController
from gemini_live_cu.safety import ConfirmationGate
from gemini_live_cu.screen import ScreenBounds
from gemini_live_cu.tools import ToolDispatcher, build_function_declarations


class ActionTests(unittest.TestCase):
    def setUp(self):
        for target in ("KeyboardController", "MouseController", "time.sleep"):
            patcher = patch(f"gemini_live_cu.controller.{target}")
            patcher.start()
            self.addCleanup(patcher.stop)
        run = patch("gemini_live_cu.apps._run", return_value='ASN:0x0-0x1-"System_Settings": ASN:0x0-0x2-"Zen": ')
        self.run_command = run.start()
        self.addCleanup(run.stop)

        bounds = ScreenBounds(0, 0, 1000, 1000)
        screen = MagicMock(bounds=bounds)
        self.controller = DesktopController(screen, MagicMock(is_stopped=False, is_paused=False))
        self.mouse = self.controller._mouse
        self.mouse.position = (300, 400)
        screen.get_cursor_normalized.side_effect = lambda: bounds.logical_to_normalized(
            *self.mouse.position
        )
        self.gate = ConfirmationGate(min_delay_sec=0)
        self.dispatcher = ToolDispatcher(self.controller, self.gate)

    def call(self, name, **args):
        return self.dispatcher.execute(name, args)[0]

    def test_click_without_coordinates_stays_put(self):
        result = self.call("click", action_description="Click it")
        self.assertEqual((result["status"], result["x"], result["y"]), ("ok", 300, 400))
        self.assertEqual(self.mouse.position, (300, 400))
        self.mouse.click.assert_called_once()

    def test_click_with_coordinates_moves(self):
        self.assertEqual(self.call("click", x=10, y=20)["x"], 10)
        self.assertEqual(self.mouse.position, (10, 20))

    def test_click_with_one_coordinate_is_rejected(self):
        self.assertEqual(self.call("click", x=10)["status"], "error")
        self.mouse.click.assert_not_called()

    def test_confirmed_click_uses_position_from_when_it_was_staged(self):
        staged = self.call("click", action_description="Click Send")
        self.mouse.position = (900, 900)
        self.call("confirm_pending_action", action_id=staged["action_id"])
        self.assertEqual(self.mouse.position, (300, 400))

    def test_scroll_is_stepped(self):
        self.assertEqual(self.call("scroll", direction="down", amount="small")["status"], "ok")
        self.assertEqual(self.mouse.scroll.call_count, SCROLL_AMOUNTS["small"])
        self.assertEqual({c.args for c in self.mouse.scroll.call_args_list}, {(0, -1)})

    def test_scroll_rejects_unknown_amount(self):
        self.assertEqual(self.call("scroll", direction="down", amount="500")["status"], "error")
        self.mouse.scroll.assert_not_called()

    def test_open_app(self):
        result = self.call("open_app", app_name="Zen")
        self.assertEqual(result["open_apps"], ["System Settings", "Zen"])
        self.run_command.assert_any_call("open", "-a", "Zen")
        self.run_command.reset_mock()
        self.assertEqual(self.call("open_app", app_name="/tmp/x.app")["status"], "error")
        self.run_command.assert_not_called()

    def test_open_url(self):
        self.assertEqual(self.call("open_url", url="youtube.com")["url"], "https://youtube.com")
        self.run_command.assert_called_once_with("open", "https://youtube.com")

    def test_normalize_url_rejects_other_schemes(self):
        self.assertEqual(apps.normalize_url("localhost:3000/a"), "https://localhost:3000/a")
        for url in ("file:///etc/passwd", "ssh://host", "", "https://"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                apps.normalize_url(url)

    def test_declarations_build(self):
        names = {d.name for d in build_function_declarations()}
        self.assertLessEqual({"open_app", "open_url", "list_open_apps"}, names)


if __name__ == "__main__":
    unittest.main()
