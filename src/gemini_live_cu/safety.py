"""Voice confirmation gate for sensitive or destructive desktop actions."""

from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from gemini_live_cu.keys import expand_keys


# Canonical key names (see keys.py). A hotkey is gated if it contains any of these
# combinations, so variants with extra keys such as cmd+shift+q are gated too.
SENSITIVE_HOTKEYS = (
    frozenset({"cmd", "q"}),
    frozenset({"cmd", "w"}),
    frozenset({"cmd", "backspace"}),
    frozenset({"cmd", "delete"}),
    frozenset({"cmd", "enter"}),
    frozenset({"ctrl", "c"}),
)

# Label -> regex. Word boundaries keep "platform is" from matching "rm ".
SENSITIVE_TEXT_PATTERNS = {
    "rm": re.compile(r"\bs?rm\s"),
    "sudo": re.compile(r"\bsudo\s"),
    "kill": re.compile(r"\bp?kill\s"),
    "killall": re.compile(r"\bkillall\s"),
    "shutdown": re.compile(r"shutdown"),
    "reboot": re.compile(r"reboot"),
    "mkfs": re.compile(r"mkfs"),
    "dd if=": re.compile(r"\bdd\s+if="),
    "drop table": re.compile(r"drop\s+table"),
    "delete from": re.compile(r"delete\s+from"),
    "chmod 777": re.compile(r"chmod\s+777"),
}

SENSITIVE_DESCRIPTION_KEYWORDS = (
    "delete",
    "remove",
    "trash",
    "send",
    "submit",
    "pay",
    "payment",
    "purchase",
    "buy",
    "checkout",
    "transfer",
    "order",
    "quit",
    "shutdown",
    "restart",
    "format",
    "erase",
    "post",
    "publish",
    "uninstall",
)

# Match at the start of a word (optionally after "re"), so "sending" and "resend"
# match "send" but "information" does not match "format".
_DESCRIPTION_KEYWORD_RE = re.compile(
    rf"\b(?:re)?({'|'.join(SENSITIVE_DESCRIPTION_KEYWORDS)})"
)


@dataclass
class PendingAction:
    action_id: str
    tool_name: str
    args: dict[str, Any]
    description: str
    reason: str
    focus: Any = None  # Window that was in front when the action was staged
    created_at: float = field(default_factory=time.monotonic)


class ConfirmationGate:
    """Enforces spoken user confirmation before executing gated actions."""

    def __init__(
        self,
        mode: str = "sensitive",
        min_delay_sec: float = 1.5,
        expiry_sec: float = 120.0,
    ) -> None:
        self.mode = mode
        self.min_delay_sec = min_delay_sec
        self.expiry_sec = expiry_sec
        self._pending: dict[str, PendingAction] = {}

    def evaluate(
        self,
        tool_name: str,
        args: dict[str, Any],
    ) -> tuple[bool, str]:
        """Return (requires_confirmation, reason) for a proposed desktop action."""
        if self.mode == "none":
            return False, ""

        if tool_name == "move_mouse":
            return False, ""

        # The text on a clicked button says what it does even if the description does not.
        description = str(args.get("action_description", "")).strip()
        if tool_name == "click" and args.get("text"):
            description = f"{description} {args['text']}"

        if self.mode == "all":
            return True, "Confirmation mode is set to 'all'."

        if bool(args.get("requires_confirmation", False)):
            return True, "Model flagged this action as sensitive."

        if tool_name == "press_hotkey":
            key_set = {key.lower() for key in expand_keys(args.get("keys", []))}
            if any(combo <= key_set for combo in SENSITIVE_HOTKEYS):
                return True, f"Hotkey {'+'.join(sorted(key_set))} is flagged as sensitive."

        if tool_name == "type_text":
            text_lower = str(args.get("text", "")).lower()
            for label, pattern in SENSITIVE_TEXT_PATTERNS.items():
                if pattern.search(text_lower):
                    return True, f"Text contains sensitive pattern '{label}'."

        match = _DESCRIPTION_KEYWORD_RE.search(description.lower())
        if match:
            return True, f"Action description mentions sensitive keyword '{match.group(1)}'."

        return False, ""

    def current_pending(self) -> PendingAction | None:
        """Return the unexpired action awaiting confirmation, if any."""
        self._purge_expired()
        return next(iter(list(self._pending.values())), None)

    def stage_action(
        self,
        tool_name: str,
        args: dict[str, Any],
        reason: str,
        focus: Any = None,
    ) -> PendingAction:
        """Store an action awaiting spoken confirmation and return its record."""
        self._purge_expired()
        action_id = uuid.uuid4().hex[:8]
        description = str(args.get("action_description", "")).strip() or f"{tool_name}({args})"
        pending = PendingAction(
            action_id=action_id,
            tool_name=tool_name,
            args=dict(args),
            description=description,
            reason=reason,
            focus=focus,
        )
        self._pending[action_id] = pending
        return pending

    def pop_for_confirmation(
        self, action_id: str, clicked: bool = False
    ) -> tuple[PendingAction | None, str]:
        """Validate and pop a pending action once the user has confirmed it.

        A click on the control page is certainly the user, so it skips the minimum delay.
        """
        self._purge_expired()
        pending = self._pending.get(action_id)
        if pending is None:
            return None, f"No pending action found with id '{action_id}' (it may have expired or been cancelled)."

        elapsed = time.monotonic() - pending.created_at
        if not clicked and elapsed < self.min_delay_sec:
            remaining = round(self.min_delay_sec - elapsed, 2)
            return (
                None,
                f"Too fast ({elapsed:.2f}s elapsed). Ask the user aloud and wait for their spoken confirmation "
                f"(at least {remaining}s remaining) before calling confirm_pending_action.",
            )

        return self._pending.pop(action_id), ""

    def cancel(self, action_id: str) -> bool:
        """Cancel and remove a pending action."""
        self._purge_expired()
        return self._pending.pop(action_id, None) is not None

    def clear_all(self) -> None:
        self._pending.clear()

    def _purge_expired(self) -> None:
        now = time.monotonic()
        expired = [
            aid for aid, act in self._pending.items() if (now - act.created_at) > self.expiry_sec
        ]
        for aid in expired:
            del self._pending[aid]
