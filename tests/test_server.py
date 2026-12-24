"""Control page server tests, with a real local WebSocket client."""

import asyncio
import json
import socket
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from gemini_live_cu import server as server_module
from gemini_live_cu.app import _decision_loop
from gemini_live_cu.server import PAGE_TITLE, ControlServer, PageError


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class ServerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.port = free_port()
        self.toggle = MagicMock()
        self.server = ControlServer(self.port, self.toggle)
        await self.server.start()
        self.addAsyncCleanup(self.server.stop)

    def page(self, **options):
        options.setdefault("origin", self.server.url)
        return connect(f"ws://127.0.0.1:{self.port}/ws", **options)

    async def next(self, ws, kind):
        while True:
            message = await asyncio.wait_for(ws.recv(), 2)
            if isinstance(message, bytes):
                if kind is bytes:
                    return message
            elif json.loads(message)["type"] == kind:
                return json.loads(message)

    async def fetch(self, path, host=None):
        request = urllib.request.Request(self.server.url + path)
        if host:
            request.add_header("Host", host)

        def get():
            with urllib.request.urlopen(request, timeout=2) as response:
                return response.headers, response.read().decode()

        return await asyncio.to_thread(get)

    async def test_serves_files(self):
        headers, body = await self.fetch("/")
        self.assertIn(f"<title>{PAGE_TITLE}</title>", body)
        self.assertEqual(headers.get_all("Content-Type"), ["text/html; charset=utf-8"])
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        for path in ("/app.js", "/mic-worklet.js", "/style.css"):
            await self.fetch(path)

    async def test_rejects_unknown_paths_and_hosts(self):
        for path, host, code in (
            ("/../config.py", None, 404), ("/.env", None, 404), ("/", "evil.example", 403),
        ):
            with self.subTest(path=path, host=host):
                with self.assertRaises(urllib.error.HTTPError) as caught:
                    await self.fetch(path, host)
                self.assertEqual(caught.exception.code, code)
                caught.exception.close()

    async def test_rejects_other_websites(self):
        for origin in ("https://evil.example", None):
            with self.subTest(origin=origin), self.assertRaises(InvalidStatus):
                async with self.page(origin=origin):
                    pass

    async def test_mic_audio_both_ways(self):
        async with self.page() as ws:
            task = asyncio.create_task(self.server.start_mic())
            await self.next(ws, "listen")
            await ws.send(json.dumps({"type": "mic"}))
            await asyncio.wait_for(task, 2)
            await ws.send(b"\x01\x02")
            self.assertEqual(await asyncio.wait_for(self.server.mic_queue.get(), 2), b"\x01\x02")
            self.server.play(b"\x03\x04")
            self.assertEqual(await self.next(ws, bytes), b"\x03\x04")

    async def test_mic_error_is_reported(self):
        async with self.page() as ws:
            task = asyncio.create_task(self.server.start_mic())
            await self.next(ws, "listen")
            await ws.send(json.dumps({"type": "mic", "error": "blocked"}))
            with self.assertRaisesRegex(PageError, "blocked"):
                await asyncio.wait_for(task, 2)

    async def test_closing_page_ends_session(self):
        async with self.page() as ws:
            await self.next(ws, "history")
            watcher = asyncio.create_task(self.server.watch_page())
            await asyncio.sleep(0)
        with self.assertRaises(PageError):
            await asyncio.wait_for(watcher, 2)

    async def test_toggle_decision_and_restored_state(self):
        self.server.record({"type": "say", "who": "user", "text": "hi"})
        self.server.set_pending({"id": "a1", "description": "Quit", "reason": "r"})
        async with self.page() as ws:
            self.assertEqual((await self.next(ws, "history"))["events"][0]["text"], "hi")
            self.assertEqual((await self.next(ws, "pending"))["action"]["id"], "a1")
            await ws.send(json.dumps({"type": "toggle"}))
            await ws.send(json.dumps({"type": "decision", "id": "a1", "approve": True}))
            decision = await asyncio.wait_for(self.server.decisions.get(), 2)
            self.assertEqual(decision, ("a1", True))
            self.toggle.assert_called_once()

    async def test_second_page_replaces_first(self):
        async with self.page() as first, self.page() as second:
            await self.next(second, "history")
            with self.assertRaises(ConnectionClosed) as caught:
                while True:
                    await asyncio.wait_for(first.recv(), 2)
            self.assertEqual(caught.exception.rcvd.code, 4000)
            self.server.set_status("listening")
            self.assertEqual((await self.next(second, "status"))["status"], "idle")
            self.assertEqual((await self.next(second, "status"))["status"], "listening")

    async def test_page_opened_only_when_missing(self):
        with patch("gemini_live_cu.server.apps.open_url") as open_url:
            async with self.page() as ws:
                await self.next(ws, "history")
                await self.server.ensure_page()
                open_url.assert_not_called()
            await asyncio.sleep(0.05)
            with patch.object(server_module, "_PAGE_WAIT_SEC", 0.05):
                with self.assertRaises(PageError):
                    await self.server.ensure_page()
            open_url.assert_called_once_with(self.server.url)


class DecisionTests(unittest.IsolatedAsyncioTestCase):
    async def decide(self, action_id, approve, result):
        server = MagicMock(decisions=asyncio.Queue())
        server.decisions.put_nowait((action_id, approve))
        dispatcher = MagicMock(pending=SimpleNamespace(action_id="a1", description="Quit", reason=""))

        def run(*_):
            dispatcher.pending = None
            return result, False

        dispatcher.decide.side_effect = run
        session = MagicMock(send_realtime_input=AsyncMock())
        task = asyncio.create_task(
            _decision_loop(session, server, MagicMock(), dispatcher, asyncio.Lock(), asyncio.Event())
        )
        await asyncio.sleep(0.05)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return dispatcher, server, session.send_realtime_input

    async def test_approval_runs_action_and_tells_gemini(self):
        dispatcher, server, tell = await self.decide("a1", True, {"status": "ok"})
        dispatcher.decide.assert_called_once_with("a1", True)
        server.record.assert_called_once_with(
            {"type": "resolved", "pending_id": "a1", "state": "done"}
        )
        server.set_pending.assert_called_with(None)
        self.assertIn("approved", tell.call_args.kwargs["text"])

    async def test_cancel(self):
        _, server, tell = await self.decide("a1", False, {"status": "cancelled"})
        self.assertEqual(server.record.call_args.args[0]["state"], "cancelled")
        self.assertIn("cancelled", tell.call_args.kwargs["text"])

    async def test_stale_click_does_nothing(self):
        dispatcher, _, tell = await self.decide("old", True, {"status": "ok"})
        dispatcher.decide.assert_not_called()
        tell.assert_not_called()


if __name__ == "__main__":
    unittest.main()
