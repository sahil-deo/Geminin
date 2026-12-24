"""Local control page: serves it and exchanges audio and events with it over a WebSocket.

The page owns the microphone and speaker, which gives us the browser's echo cancellation,
so the user can talk over Gemini. Everything here runs on the asyncio event loop.

Binary messages are mono int16 PCM: 16 kHz microphone audio from the page, 24 kHz speech
to it. Text messages are JSON objects with a "type".
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import deque
from collections.abc import Callable
from http import HTTPStatus
from pathlib import Path
from typing import Any

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.exceptions import ConnectionClosed
from websockets.http11 import Request, Response

from gemini_live_cu import apps

logger = logging.getLogger("gemini_live_cu.server")

MIC_SAMPLE_RATE = 16000
PAGE_TITLE = "Gemini Live control"  # Must match <title> in web/index.html

_WEB_DIR = Path(__file__).parent / "web"
_FILES = {
    "/": ("index.html", "text/html"),
    "/app.js": ("app.js", "text/javascript"),
    "/mic-worklet.js": ("mic-worklet.js", "text/javascript"),
    "/style.css": ("style.css", "text/css"),
}
_REPLACED_CODE = 4000  # Tells the old page not to reconnect
_PAGE_WAIT_SEC = 15.0
_MIC_WAIT_SEC = 60.0  # The user may have to answer a permission prompt


class PageError(RuntimeError):
    """A problem with the control page, worded for the user."""


class _Page:
    def __init__(self, connection: ServerConnection) -> None:
        self.connection = connection
        self.outbox: asyncio.Queue[str | bytes] = asyncio.Queue()
        self.closed = asyncio.Event()


class ControlServer:
    def __init__(self, port: int, on_toggle: Callable[[], None]) -> None:
        self._port = port
        self._on_toggle = on_toggle
        self._server: Server | None = None
        self._page: _Page | None = None
        self._page_joined = asyncio.Event()
        self._mic_result: asyncio.Future[None] | None = None

        self.mic_queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=100)  # 4 seconds
        self.decisions: asyncio.Queue[tuple[str, bool]] = asyncio.Queue()

        # Kept so that a reloaded page can show where things stand.
        self._status: dict[str, Any] = {"type": "status", "status": "idle", "error": None}
        self._pending: dict[str, Any] = {"type": "pending", "action": None}
        self._history: deque[dict[str, Any]] = deque(maxlen=1000)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._port}"

    async def start(self) -> None:
        # The page can control this Mac, so accept connections from this computer only and,
        # through the Origin check, from our own page only rather than any open website.
        self._server = await serve(
            self._handle_page,
            "127.0.0.1",
            self._port,
            origins=[self.url, f"http://localhost:{self._port}"],
            process_request=self._handle_request,
            compression=None,
            max_size=2**16,
        )

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def ensure_page(self, grace_sec: float = 0.0) -> None:
        """Wait for a page, opening one if none connects within grace_sec."""
        if self._page_joined.is_set():
            return
        try:
            await asyncio.wait_for(self._page_joined.wait(), grace_sec)
            return
        except asyncio.TimeoutError:
            await asyncio.to_thread(apps.open_url, self.url)
        try:
            await asyncio.wait_for(self._page_joined.wait(), _PAGE_WAIT_SEC)
        except asyncio.TimeoutError:
            raise PageError(f"Open {self.url} in your browser, then start again.") from None

    async def start_mic(self) -> None:
        """Ask the page to open the microphone and wait until it has."""
        await self.ensure_page()
        page = self._page
        if page is None:
            raise PageError("The control page was closed.")
        while not self.mic_queue.empty():  # Left over from a previous session
            self.mic_queue.get_nowait()
        while not self.decisions.empty():
            self.decisions.get_nowait()
        self._mic_result = asyncio.get_running_loop().create_future()
        self._send({"type": "listen"})
        closed = asyncio.ensure_future(page.closed.wait())
        try:
            done, _ = await asyncio.wait(
                {self._mic_result, closed},
                timeout=_MIC_WAIT_SEC,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if self._mic_result in done:
                self._mic_result.result()
            elif closed in done:
                raise PageError("The control page was closed.")
            else:
                raise PageError("The control page did not get access to the microphone in time.")
        finally:
            closed.cancel()
            self._mic_result = None

    async def watch_page(self) -> None:
        """Raise PageError when the current page goes away."""
        if self._page is not None:
            await self._page.closed.wait()
        raise PageError("The control page was closed or reloaded.")

    def play(self, pcm: bytes) -> None:
        if self._page is not None and pcm:
            self._page.outbox.put_nowait(pcm)

    def clear_playback(self) -> None:
        self._send({"type": "interrupted"})

    def set_status(self, status: str, error: str | None = None) -> None:
        """Status is idle, connecting or listening. Idle also releases the microphone."""
        self._status = {"type": "status", "status": status, "error": error}
        self._send(self._status)

    def set_pending(self, action: dict[str, Any] | None) -> None:
        """Show the action awaiting approval, or None."""
        event = {"type": "pending", "action": action}
        if event != self._pending:
            self._pending = event
            self._send(event)

    def record(self, event: dict[str, Any]) -> None:
        """Send an event for the log and keep it for pages that connect later."""
        event = {**event, "at": time.time()}
        self._history.append(event)
        self._send(event)

    def _send(self, event: dict[str, Any]) -> None:
        if self._page is not None:
            self._page.outbox.put_nowait(json.dumps(event))

    def _handle_request(self, connection: ServerConnection, request: Request) -> Response | None:
        if request.headers.get("Host") not in {
            f"127.0.0.1:{self._port}",
            f"localhost:{self._port}",
        }:
            return connection.respond(HTTPStatus.FORBIDDEN, "Forbidden\n")
        path = request.path.partition("?")[0]
        if path == "/ws":
            return None
        if path not in _FILES:
            return connection.respond(HTTPStatus.NOT_FOUND, "Not found\n")
        name, content_type = _FILES[path]
        response = connection.respond(
            HTTPStatus.OK, (_WEB_DIR / name).read_text(encoding="utf-8")
        )
        del response.headers["Content-Type"]
        response.headers["Content-Type"] = f"{content_type}; charset=utf-8"
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; script-src 'self'; style-src 'self'; img-src data:; "
            f"connect-src 'self' ws://127.0.0.1:{self._port} ws://localhost:{self._port}; "
            "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
        )
        return response

    async def _handle_page(self, connection: ServerConnection) -> None:
        if connection.request is None or connection.request.path != "/ws":
            return
        page = _Page(connection)
        previous, self._page = self._page, page
        self._page_joined.set()
        self._send({"type": "history", "events": list(self._history)})
        self._send(self._status)
        self._send(self._pending)
        sender = asyncio.create_task(self._send_outbox(page))
        try:
            if previous is not None:
                previous.closed.set()
                await previous.connection.close(_REPLACED_CODE, "Opened in another tab")
            async for message in connection:
                self._handle_message(message)
        except ConnectionClosed:
            pass
        finally:
            sender.cancel()
            page.closed.set()
            if self._page is page:
                self._page = None
                self._page_joined.clear()

    @staticmethod
    async def _send_outbox(page: _Page) -> None:
        try:
            while True:
                await page.connection.send(await page.outbox.get())
        except ConnectionClosed:
            pass

    def _handle_message(self, message: str | bytes) -> None:
        if isinstance(message, bytes):
            if self.mic_queue.full():
                self.mic_queue.get_nowait()
            self.mic_queue.put_nowait(message)
            return
        event = json.loads(message)
        kind = event.get("type")
        if kind == "toggle":
            self._on_toggle()
        elif kind == "mic":
            if self._mic_result is not None and not self._mic_result.done():
                error = event.get("error")
                if error:
                    self._mic_result.set_exception(PageError(str(error)))
                else:
                    self._mic_result.set_result(None)
        elif kind == "decision":
            self.decisions.put_nowait((str(event.get("id")), event.get("approve") is True))
        else:
            logger.warning("Unknown message from the control page: %s", kind)
