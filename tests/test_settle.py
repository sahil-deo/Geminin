"""Post-action frame timing tests, using a fake Live session."""

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from gemini_live_cu.app import _receive_loop, _settle_delay


class SettleDelayTests(unittest.TestCase):
    def test_delay_depends_on_action(self):
        move = _settle_delay({"action": "move_mouse"})
        click = _settle_delay({"action": "click"})
        enter = _settle_delay({"action": "type_text", "press_enter": True})
        self.assertLess(move, click)
        self.assertLess(click, enter)
        self.assertEqual(enter, _settle_delay({"action": "press_hotkey", "keys": ["enter"]}))
        self.assertGreater(_settle_delay({"action": "unknown"}), 0)


class ReceiveLoopTests(unittest.IsolatedAsyncioTestCase):
    async def run_calls(self, outcomes):
        """Run one tool-call message; return the ordered events and the refresh event."""
        events = []
        stop, refresh = asyncio.Event(), asyncio.Event()
        calls = [SimpleNamespace(id=str(i), name="click", args={}) for i in range(len(outcomes))]
        response = SimpleNamespace(
            server_content=None, tool_call=SimpleNamespace(function_calls=calls)
        )

        async def receive():
            yield response

        async def respond(**_):
            events.append("response")
            stop.set()

        session = MagicMock()
        session.receive = receive
        session.send_realtime_input = AsyncMock(side_effect=lambda **_: events.append("frame"))
        session.send_tool_response = AsyncMock(side_effect=respond)
        screen = MagicMock()
        screen.capture_jpeg.return_value = b"jpeg"
        dispatcher = MagicMock()
        dispatcher.execute.side_effect = outcomes

        with patch(
            "gemini_live_cu.app.asyncio.sleep",
            AsyncMock(side_effect=lambda sec: events.append(sec)),
        ), patch("gemini_live_cu.app._FOLLOW_UP_FRAME_SEC", 0.01):
            await _receive_loop(
                session, MagicMock(), screen, dispatcher, asyncio.Lock(), refresh, stop
            )
        return events, refresh

    async def test_waits_longest_delay_then_frame_then_response(self):
        events, refresh = await self.run_calls(
            [({"action": "move_mouse"}, True), ({"action": "open_url"}, True)]
        )
        self.assertEqual(events, [_settle_delay({"action": "open_url"}), "frame", "response"])
        self.assertFalse(refresh.is_set())
        await asyncio.wait_for(refresh.wait(), timeout=1)

    async def test_no_wait_or_frame_when_nothing_changed(self):
        events, _ = await self.run_calls([({"status": "confirmation_required", "action_id": "a1"}, False)])
        self.assertEqual(events, ["response"])


if __name__ == "__main__":
    unittest.main()
