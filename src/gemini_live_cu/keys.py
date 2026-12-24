"""Hotkey normalization shared by the safety gate and the desktop controller.

Both must interpret model-supplied keys identically; otherwise a spelling the
controller accepts (e.g. "cmd+q" or "command") could slip past the gate.
"""

from __future__ import annotations

from collections.abc import Iterable

_KEY_ALIASES = {
    "command": "cmd",
    "super": "cmd",
    "control": "ctrl",
    "option": "alt",
    "opt": "alt",
    "return": "enter",
    "escape": "esc",
    " ": "space",
    "\t": "tab",
    "\n": "enter",
    "\r": "enter",
}


def _canonical_key(key: str) -> str:
    if key in _KEY_ALIASES:  # Whitespace characters, before strip() removes them
        return _KEY_ALIASES[key]
    stripped = key.strip()
    if len(stripped) == 1:
        return stripped  # Preserve case for literal characters
    lowered = stripped.lower()
    return _KEY_ALIASES.get(lowered, lowered)


def expand_keys(keys: Iterable[str]) -> list[str]:
    """Split entries like "cmd+q" and map aliases to canonical key names."""
    expanded: list[str] = []
    for entry in keys:
        entry = str(entry)
        parts = entry.split("+") if "+" in entry and len(entry) > 1 else [entry]
        expanded.extend(key for key in map(_canonical_key, parts) if key)
    return expanded
