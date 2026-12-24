"""macOS mouse and keyboard controller using normalized (0..1000) coordinates."""

from __future__ import annotations

import time
from math import hypot
from typing import Any

from pynput.keyboard import Controller as KeyboardController
from pynput.keyboard import Key
from pynput.mouse import Button
from pynput.mouse import Controller as MouseController

from gemini_live_cu import apps, focus
from gemini_live_cu.keys import expand_keys
from gemini_live_cu.killswitch import KillSwitch
from gemini_live_cu.screen import ScreenCapturer, TextMatch
from gemini_live_cu.server import PAGE_TITLE

_KEY_MAP: dict[str, Key] = {
    "cmd": Key.cmd,
    "command": Key.cmd,
    "super": Key.cmd,
    "ctrl": Key.ctrl,
    "control": Key.ctrl,
    "alt": Key.alt,
    "option": Key.alt,
    "opt": Key.alt,
    "shift": Key.shift,
    "enter": Key.enter,
    "return": Key.enter,
    "esc": Key.esc,
    "escape": Key.esc,
    "tab": Key.tab,
    "space": Key.space,
    "backspace": Key.backspace,
    "delete": Key.delete,
    "up": Key.up,
    "down": Key.down,
    "left": Key.left,
    "right": Key.right,
    "home": Key.home,
    "end": Key.end,
    "page_up": Key.page_up,
    "page_down": Key.page_down,
    "caps_lock": Key.caps_lock,
    "f1": Key.f1,
    "f2": Key.f2,
    "f3": Key.f3,
    "f4": Key.f4,
    "f5": Key.f5,
    "f6": Key.f6,
    "f7": Key.f7,
    "f8": Key.f8,
    "f9": Key.f9,
    "f10": Key.f10,
    "f11": Key.f11,
    "f12": Key.f12,
}

_BUTTON_MAP: dict[str, Button] = {
    "left": Button.left,
    "right": Button.right,
    "middle": Button.middle,
}

# (dx, dy) as macOS interprets them: positive is up and left. pynput passes both through.
SCROLL_DIRECTIONS: dict[str, tuple[int, int]] = {
    "up": (0, 1),
    "down": (0, -1),
    "left": (1, 0),
    "right": (-1, 0),
}
# Number of single-unit scroll events; pynput sends 10 px per unit on macOS.
SCROLL_AMOUNTS: dict[str, int] = {"small": 20, "medium": 45, "large": 80}
_SCROLL_INTERVAL_SEC = 0.012

# Lets search results (e.g. Spotlight) catch up with the typed text before Enter.
_ENTER_DELAY_SEC = 0.5
_LAUNCH_SETTLE_SEC = 0.8

# Several matches for a text: (x, y) must be this close to one, and clearly closer than to others.
_TEXT_NEAR = 60.0
_TEXT_MARGIN = 2.0


class TextNotFoundError(ValueError):
    """The requested text is not visible on screen."""


class AmbiguousTextError(ValueError):
    """The requested text is visible in several places."""


class ActionBlockedError(RuntimeError):
    """Raised when the kill switch or pause state blocks an action."""


class DesktopController:
    """Executes mouse and keyboard actions on macOS with kill-switch checks."""

    def __init__(self, screen: ScreenCapturer, killswitch: KillSwitch) -> None:
        self._screen = screen
        self._killswitch = killswitch
        self.enabled = True  # Cleared while not listening, to stop any action in progress
        self._mouse = MouseController()
        self._keyboard = KeyboardController()

    def _guard(self) -> None:
        cx, cy = self._mouse.position
        self._killswitch.check_corner_failsafe(cx, cy)
        if self._killswitch.is_stopped:
            raise ActionBlockedError("Kill switch is active; session is stopping.")
        if not self.enabled:
            raise ActionBlockedError("The user stopped listening.")
        if self._killswitch.is_paused:
            raise ActionBlockedError(
                f"Computer actions are paused. Press {self._killswitch.hotkey_display} to resume."
            )

    def _resolve_key(self, key_name: str) -> Key | str:
        normalized = key_name.strip().lower()
        if normalized in _KEY_MAP:
            return _KEY_MAP[normalized]
        if len(key_name) == 1:
            return key_name
        raise ValueError(f"Unsupported key: '{key_name}'")

    def capture_focus(self) -> focus.FocusTarget | None:
        return focus.capture()

    def restore_focus(self, target: focus.FocusTarget | None) -> None:
        self._guard()
        focus.restore(target, forbidden_title=PAGE_TITLE)

    def cursor(self) -> dict[str, float]:
        """Return the current cursor position in normalized coordinates."""
        x, y = self._screen.get_cursor_normalized()
        return {"x": x, "y": y}

    def _move_to(self, x: float | None, y: float | None) -> None:
        """Move to normalized (x, y); stay at the current position if both are omitted."""
        if x is None and y is None:
            return
        if x is None or y is None:
            raise ValueError("Provide both x and y, or neither to use the current cursor position.")
        self._mouse.position = self._screen.bounds.normalized_to_logical(x, y)

    def move_mouse(self, x: float, y: float) -> dict[str, Any]:
        self._guard()
        self._move_to(x, y)
        time.sleep(0.03)
        return {"status": "ok", "action": "move_mouse", **self.cursor()}

    def click(
        self,
        x: float | None = None,
        y: float | None = None,
        button: str = "left",
        clicks: int = 1,
        text: str | None = None,
    ) -> dict[str, Any]:
        """Click visible text if given, else (x, y), else the current cursor position."""
        self._guard()
        found: dict[str, Any] = {}
        if text:
            match = self._locate_text(text, x, y)
            x, y = match.x, match.y
            found = {"clicked_text": match.text}
        btn = _BUTTON_MAP.get(button.strip().lower(), Button.left)
        self._move_to(x, y)
        time.sleep(0.05)
        self._guard()
        self._mouse.click(btn, max(1, min(3, int(clicks))))
        return {
            "status": "ok",
            "action": "click",
            "button": button,
            "clicks": clicks,
            **found,
            **self.cursor(),
        }

    def _locate_text(self, text: str, x: float | None, y: float | None) -> TextMatch:
        """Return the one place to click text, using (x, y) to choose between several."""
        matches = self._screen.find_text(text)
        if not matches:
            raise TextNotFoundError(
                f"Nothing was clicked: '{text}' is not visible on screen. Check the exact wording, "
                "scroll to it or search for it. Use x and y alone only if the target has no text."
            )
        if len(matches) == 1:
            return matches[0]
        if x is not None and y is not None:
            ranked = sorted((hypot(m.x - x, m.y - y), i) for i, m in enumerate(matches))
            (nearest, index), (runner_up, _) = ranked[:2]
            if nearest <= _TEXT_NEAR and runner_up >= nearest * _TEXT_MARGIN:
                return matches[index]
        places = "; ".join(f"'{m.text}' at x={m.x:.0f}, y={m.y:.0f}" for m in matches[:8])
        raise AmbiguousTextError(
            f"Nothing was clicked: '{text}' is visible in several places: {places}. "
            "Call click again with the same text and the x and y of the right one."
        )

    def drag(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        duration_sec: float = 0.25,
    ) -> dict[str, Any]:
        self._guard()
        sx, sy = self._screen.bounds.normalized_to_logical(x1, y1)
        ex, ey = self._screen.bounds.normalized_to_logical(x2, y2)
        self._mouse.position = (sx, sy)
        time.sleep(0.04)
        self._mouse.press(Button.left)
        try:
            steps = max(5, int(duration_sec / 0.02))
            for i in range(1, steps + 1):
                self._guard()
                t = i / steps
                ix = int(round(sx + (ex - sx) * t))
                iy = int(round(sy + (ey - sy) * t))
                self._mouse.position = (ix, iy)
                time.sleep(duration_sec / steps)
        finally:
            self._mouse.release(Button.left)
        return {
            "status": "ok",
            "action": "drag",
            "from": [x1, y1],
            "to": [x2, y2],
        }

    def scroll(
        self,
        direction: str,
        amount: str = "medium",
        x: float | None = None,
        y: float | None = None,
    ) -> dict[str, Any]:
        """Scroll smoothly in small increments at (x, y), or at the cursor if omitted."""
        if direction not in SCROLL_DIRECTIONS:
            raise ValueError(f"direction must be one of {list(SCROLL_DIRECTIONS)}.")
        if amount not in SCROLL_AMOUNTS:
            raise ValueError(f"amount must be one of {list(SCROLL_AMOUNTS)}.")
        self._guard()
        self._move_to(x, y)
        time.sleep(0.03)
        dx, dy = SCROLL_DIRECTIONS[direction]
        for _ in range(SCROLL_AMOUNTS[amount]):
            self._guard()
            self._mouse.scroll(dx, dy)
            time.sleep(_SCROLL_INTERVAL_SEC)
        return {
            "status": "ok",
            "action": "scroll",
            "direction": direction,
            "amount": amount,
            **self.cursor(),
        }

    def open_app(self, app_name: str) -> dict[str, Any]:
        self._guard()
        apps.open_app(app_name)
        time.sleep(_LAUNCH_SETTLE_SEC)
        return {"status": "ok", "action": "open_app", "open_apps": apps.list_open_apps()}

    def open_url(self, url: str) -> dict[str, Any]:
        self._guard()
        opened = apps.open_url(url)
        time.sleep(_LAUNCH_SETTLE_SEC)
        return {"status": "ok", "action": "open_url", "url": opened}

    def list_open_apps(self) -> dict[str, Any]:
        return {"status": "ok", "action": "list_open_apps", "open_apps": apps.list_open_apps()}

    def type_text(self, text: str, press_enter: bool = False) -> dict[str, Any]:
        self._guard()
        self._keyboard.type(text)
        if press_enter:
            time.sleep(_ENTER_DELAY_SEC)
            self._guard()
            self._keyboard.tap(Key.enter)
        return {
            "status": "ok",
            "action": "type_text",
            "characters": len(text),
            "press_enter": press_enter,
        }

    def press_hotkey(self, keys: list[str]) -> dict[str, Any]:
        self._guard()
        expanded_keys = expand_keys(keys)
        if not expanded_keys:
            raise ValueError("keys list cannot be empty.")
        resolved = [self._resolve_key(k) for k in expanded_keys]
        modifiers = resolved[:-1]
        final_key = resolved[-1]

        for mod in modifiers:
            self._keyboard.press(mod)
            time.sleep(0.02)
        try:
            self._guard()
            self._keyboard.tap(final_key)
        finally:
            for mod in reversed(modifiers):
                self._keyboard.release(mod)
        lower_keys = {k.strip().lower() for k in expanded_keys}
        if "space" in lower_keys or "tab" in lower_keys:
            time.sleep(0.35)
        return {"status": "ok", "action": "press_hotkey", "keys": expanded_keys}
