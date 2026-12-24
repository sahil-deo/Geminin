"""Customizable global kill switch and corner failsafe."""

from __future__ import annotations

import asyncio
import threading
from typing import Any, Callable

from pynput import keyboard

from gemini_live_cu.doubletap import CtrlDoubleTap


class KillSwitch:
    """Listens for a customizable global hotkey to immediately stop or pause actions."""

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        hotkey: str,
        hotkey_display: str,
        mode: str = "exit",
        corner_failsafe: bool = True,
        on_trigger: Callable[[str], None] | None = None,
        on_ctrl_double_tap: Callable[[], None] | None = None,
    ) -> None:
        self._loop = loop
        self.hotkey = hotkey
        self.hotkey_display = hotkey_display
        self.mode = mode
        self.corner_failsafe = corner_failsafe
        self._on_trigger = on_trigger

        self.stop_event = asyncio.Event()
        self._paused = False
        self._lock = threading.Lock()
        self._listener: keyboard.Listener | None = None
        # Both share one listener: running several at once is unreliable on macOS.
        self._hotkey = keyboard.HotKey(keyboard.HotKey.parse(hotkey), self._handle_hotkey)
        self._double_tap = CtrlDoubleTap(on_ctrl_double_tap) if on_ctrl_double_tap else None

    @property
    def is_stopped(self) -> bool:
        return self.stop_event.is_set()

    @property
    def is_paused(self) -> bool:
        with self._lock:
            return self._paused

    def is_execution_blocked(self) -> bool:
        return self.is_stopped or self.is_paused

    def start(self) -> None:
        """Start listening for global keys in a background thread."""
        self._listener = keyboard.Listener(on_press=self._on_press, on_release=self._on_release)
        self._listener.daemon = True
        self._listener.start()

    def stop(self) -> None:
        """Stop the global hotkey listener."""
        if self._listener is not None:
            self._listener.stop()
            self._listener = None

    def trigger(self, reason: str) -> None:
        """Programmatically trigger the kill switch."""
        if self.mode == "exit":
            print(f"\n[KILL SWITCH] Triggered ({reason}) -> Stopping immediately.")
            self._loop.call_soon_threadsafe(self.stop_event.set)
        else:
            with self._lock:
                self._paused = not self._paused
                state = "PAUSED" if self._paused else "RESUMED"
            print(f"\n[KILL SWITCH] Triggered ({reason}) -> Computer actions {state}.")

        if self._on_trigger is not None:
            self._on_trigger(reason)

    def check_corner_failsafe(self, x: float, y: float) -> bool:
        """Trigger kill switch if cursor is slammed into the top-left corner (0, 0)."""
        if self.corner_failsafe and x <= 2 and y <= 2:
            self.trigger("top-left corner failsafe")
            return True
        return False

    # Injected events are ignored so that keys pressed by Gemini cannot trigger anything.
    def _on_press(self, key: Any, injected: bool = False) -> None:
        if injected or self._listener is None:
            return
        self._hotkey.press(self._listener.canonical(key))
        if self._double_tap is not None:
            self._double_tap.press(key)

    def _on_release(self, key: Any, injected: bool = False) -> None:
        if injected or self._listener is None:
            return
        self._hotkey.release(self._listener.canonical(key))
        if self._double_tap is not None:
            self._double_tap.release(key)

    def _handle_hotkey(self) -> None:
        self.trigger(f"hotkey {self.hotkey_display}")
