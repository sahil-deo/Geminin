"""Double-tap detection and start/stop tests. No real keys, audio or network."""

import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

from pynput.keyboard import Key, KeyCode, Listener

from gemini_live_cu.app import _run_session, _run_until_stopped
from gemini_live_cu.controller import ActionBlockedError, DesktopController
from gemini_live_cu.doubletap import CtrlDoubleTap
from gemini_live_cu.killswitch import KillSwitch


class DoubleTapTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.callback = MagicMock()
        self.detector = CtrlDoubleTap(self.callback, clock=lambda: self.now)

    def tap(self, key=Key.ctrl, hold=0.05, gap=0.1):
        self.detector.press(key)
        self.now += hold
        self.detector.release(key)
        self.now += gap

    def test_each_double_tap_fires_once(self):
        for expected in (0, 1, 1, 2):
            self.tap()
            self.assertEqual(self.callback.call_count, expected)

    def test_left_and_right_ctrl(self):
        self.tap(Key.ctrl_l)
        self.tap(Key.ctrl_r)
        self.callback.assert_called_once()

    def test_slow_or_held_taps_do_not_fire(self):
        self.tap(gap=1.0)
        self.tap(hold=1.0)
        self.tap()
        self.callback.assert_not_called()

    def test_shortcuts_do_not_fire(self):
        c = KeyCode.from_char("c")
        for _ in range(3):  # Ctrl+C repeatedly
            self.detector.press(Key.ctrl)
            self.detector.press(c)
            self.detector.release(c)
            self.detector.release(Key.ctrl)
        self.tap()
        self.tap(c)
        self.tap()
        self.callback.assert_not_called()


class KillSwitchKeyTests(unittest.TestCase):
    def setUp(self):
        self.toggle = MagicMock()
        self.switch = KillSwitch(
            MagicMock(), "<cmd>+<shift>+<esc>", "cmd+shift+esc", mode="pause",
            on_ctrl_double_tap=self.toggle,
        )
        self.switch._listener = Listener()  # Never started; supplies the real canonical()

    def test_injected_taps_ignored(self):
        for injected, expected in ((True, 0), (False, 1)):
            for _ in range(2):
                self.switch._on_press(Key.ctrl, injected)
                self.switch._on_release(Key.ctrl, injected)
            self.assertEqual(self.toggle.call_count, expected)

    def test_kill_hotkey_still_works(self):
        for key in (Key.cmd, Key.shift, Key.esc):
            self.switch._on_press(key, False)
        self.assertTrue(self.switch.is_paused)


class ControllerTests(unittest.TestCase):
    def test_disabled_controller_blocks_actions(self):
        with patch("gemini_live_cu.controller.KeyboardController"), patch(
            "gemini_live_cu.controller.MouseController"
        ) as mouse:
            mouse.return_value.position = (5, 5)
            controller = DesktopController(
                MagicMock(), MagicMock(is_stopped=False, is_paused=False)
            )
            controller.enabled = False
            with self.assertRaises(ActionBlockedError):
                controller.type_text("hi")


class ToggleLoopTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        for target in ("apps.play_sound", "print"):
            patcher = patch(f"gemini_live_cu.app.{target}", create=True)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.toggle, self.stop = asyncio.Event(), asyncio.Event()
        self.events = []
        self.error = None

    async def session(self):
        self.events.append("start")
        if self.error:
            raise self.error
        try:
            await asyncio.Event().wait()
        finally:
            self.events.append("end")

    async def step(self, event=None):
        if event is not None:
            event.set()
        await asyncio.sleep(0.02)

    async def test_toggle_starts_and_stops(self):
        task = asyncio.create_task(
            _run_until_stopped(self.session, self.toggle, self.stop, on_idle=MagicMock())
        )
        await self.step()
        self.assertEqual(self.events, [])
        await self.step(self.toggle)
        self.assertEqual(self.events, ["start"])
        await self.step(self.toggle)
        self.assertEqual(self.events, ["start", "end"])
        await self.step(self.toggle)
        self.assertEqual(self.events, ["start", "end", "start"])
        await self.step(self.stop)
        self.assertEqual(self.events, ["start", "end", "start", "end"])
        await asyncio.wait_for(task, 1)

    async def test_failed_session_returns_to_idle(self):
        self.error = RuntimeError("connection closed")
        task = asyncio.create_task(
            _run_until_stopped(self.session, self.toggle, self.stop, on_idle=MagicMock())
        )
        await self.step()
        with self.assertLogs("gemini_live_cu.app", "ERROR"):
            await self.step(self.toggle)
        self.error = None
        await self.step(self.toggle)
        self.assertEqual(self.events, ["start", "start"])
        await self.step(self.stop)
        await asyncio.wait_for(task, 1)

    async def test_session_goes_quiet_before_connection_closes(self):
        events = self.events

        class Connection:
            async def __aenter__(self):
                return MagicMock()

            async def __aexit__(self, *_):
                events.append(("closing", controller.enabled, server.set_status.call_args.args))

        async def forever(*_):
            await asyncio.Event().wait()

        client, controller = MagicMock(), MagicMock(enabled=False)
        server = MagicMock(start_mic=AsyncMock(), watch_page=forever)
        client.aio.live.connect.return_value = Connection()
        with patch.multiple(
            "gemini_live_cu.app",
            _audio_send_loop=forever, _screen_send_loop=forever, _receive_loop=forever, _decision_loop=forever,
        ):
            task = asyncio.create_task(
                _run_session(
                    client, MagicMock(), None, MagicMock(), server, controller, MagicMock(), self.stop
                )
            )
            await self.step()
            self.assertTrue(controller.enabled)
            server.start_mic.assert_awaited_once()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(events, [("closing", False, ("idle",))])


if __name__ == "__main__":
    unittest.main()
