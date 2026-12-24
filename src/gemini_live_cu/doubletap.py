"""Detect a double-tap of the Ctrl key."""

from __future__ import annotations

import time
from typing import Any, Callable

from pynput.keyboard import Key

_CTRL_KEYS = {Key.ctrl, Key.ctrl_l, Key.ctrl_r}


class CtrlDoubleTap:
    """Calls back when Ctrl is tapped twice quickly with no other key involved.

    Fires when the second tap is released, so shortcuts such as Ctrl+C never count.
    """

    def __init__(
        self,
        callback: Callable[[], None],
        max_hold_sec: float = 0.3,
        max_gap_sec: float = 0.4,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._callback = callback
        self._max_hold_sec = max_hold_sec
        self._max_gap_sec = max_gap_sec
        self._clock = clock
        self._pressed_at: float | None = None
        self._last_tap_at: float | None = None

    def press(self, key: Any) -> None:
        if key not in _CTRL_KEYS:
            self._pressed_at = None
            self._last_tap_at = None
            return
        now = self._clock()
        if self._last_tap_at is not None and now - self._last_tap_at > self._max_gap_sec:
            self._last_tap_at = None
        self._pressed_at = now

    def release(self, key: Any) -> None:
        if key not in _CTRL_KEYS or self._pressed_at is None:
            return
        now = self._clock()
        held_sec = now - self._pressed_at
        self._pressed_at = None
        if held_sec > self._max_hold_sec:
            self._last_tap_at = None
        elif self._last_tap_at is None:
            self._last_tap_at = now
        else:
            self._last_tap_at = None
            self._callback()
