"""Remember which window is in front, and bring it back before running an approved action.

Approving on the control page puts the browser in front, so without this an approved
keystroke would go to the browser instead of the window the user approved it for.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from typing import Any

import ApplicationServices as AX

from gemini_live_cu import apps

_SWITCH_TIMEOUT_SEC = 1.5


class FocusError(RuntimeError):
    """The window an action was meant for could not be brought back."""


@dataclass(frozen=True)
class FocusTarget:
    pid: int
    window: Any | None  # AXUIElement


def _front_pid() -> int | None:
    try:
        output = apps.run("lsappinfo", "info", "-only", "pid", apps.run("lsappinfo", "front").strip())
    except (RuntimeError, OSError):
        return None
    match = re.search(r"=(\d+)", output)
    return int(match.group(1)) if match else None


def _attribute(element: Any, name: str) -> Any | None:
    error, value = AX.AXUIElementCopyAttributeValue(element, name, None)
    return value if error == 0 else None


def capture() -> FocusTarget | None:
    """Return the focused window, or None if it cannot be determined."""
    pid = _front_pid()
    if pid is None:
        return None
    return FocusTarget(pid, _attribute(AX.AXUIElementCreateApplication(pid), "AXFocusedWindow"))


def restore(target: FocusTarget | None, forbidden_title: str) -> None:
    """Focus the target window. Raises FocusError if that fails or its title is forbidden."""
    if target is None:
        raise FocusError("Could not tell which window this action was meant for.")
    app = AX.AXUIElementCreateApplication(target.pid)
    if target.window is not None:
        AX.AXUIElementPerformAction(target.window, "AXRaise")
        AX.AXUIElementSetAttributeValue(target.window, "AXMain", True)
    AX.AXUIElementSetAttributeValue(app, "AXFrontmost", True)

    deadline = time.monotonic() + _SWITCH_TIMEOUT_SEC
    while _front_pid() != target.pid:
        if time.monotonic() > deadline:
            raise FocusError("Could not switch back to the app this action was meant for.")
        time.sleep(0.05)
    time.sleep(0.15)

    window = _attribute(app, "AXFocusedWindow")
    title = _attribute(window, "AXTitle") if window is not None else None
    if title and forbidden_title in str(title):
        raise FocusError(
            "The control page itself is in front, so the action would affect it. "
            "Keep the control page in its own window and bring the intended window to the front."
        )
