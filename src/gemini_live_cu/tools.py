"""Gemini 4 Live NON_BLOCKING tool declarations and execution dispatcher."""

from __future__ import annotations

import logging
from typing import Any

from google.genai import types

from gemini_live_cu.controller import (
    SCROLL_AMOUNTS,
    SCROLL_DIRECTIONS,
    ActionBlockedError,
    AmbiguousTextError,
    DesktopController,
    TextNotFoundError,
)
from gemini_live_cu.focus import FocusError
from gemini_live_cu.safety import ConfirmationGate, PendingAction

logger = logging.getLogger("gemini_live_cu.tools")


def build_function_declarations(thinking_level: str = "minimal") -> list[types.FunctionDeclaration]:
    """Build FunctionDeclarations for Gemini 4 Live computer use.

    In 'minimal' mode we use BLOCKING tools for direct synchronous execution.
    In 'low'/'medium'/'high' thinking modes, Gemini 4 Live requires NON_BLOCKING tools.
    """
    behavior = "BLOCKING" if thinking_level == "minimal" else "NON_BLOCKING"
    coord_props = {
        "x": {
            "type": "NUMBER",
            "description": "Normalized horizontal coordinate from 0 (left edge) to 1000 (right edge).",
        },
        "y": {
            "type": "NUMBER",
            "description": "Normalized vertical coordinate from 0 (top edge) to 1000 (bottom edge).",
        },
    }
    safety_props = {
        "action_description": {
            "type": "STRING",
            "description": "Short plain-English description of what this action does (e.g., 'Click the Send button').",
        },
        "requires_confirmation": {
            "type": "BOOLEAN",
            "description": (
                "Set true if this action is destructive, irreversible, sends a message/email, "
                "submits a form/payment, closes an app, or runs a risky command."
            ),
        },
    }

    return [
        types.FunctionDeclaration(
            name="move_mouse",
            description="Move the mouse cursor to normalized (x, y) coordinates on screen without clicking.",
            behavior=behavior,
            parameters={
                "type": "OBJECT",
                "properties": {**coord_props},
                "required": ["x", "y"],
            },
        ),
        types.FunctionDeclaration(
            name="click",
            description=(
                "Click something on screen. If the target shows any text (a chat name, button, "
                "link, tab or menu item), ALWAYS pass that text: it is located exactly, which is "
                "far more accurate than estimating x and y. Use x and y alone only for targets "
                "without text, such as icons. Omit text, x and y to click at the current cursor "
                "position."
            ),
            behavior=behavior,
            parameters={
                "type": "OBJECT",
                "properties": {
                    "text": {
                        "type": "STRING",
                        "description": (
                            "Text visible on the target, copied exactly as shown on screen, e.g. "
                            "'Aneeket Deo'. Keep it short and distinctive."
                        ),
                    },
                    **coord_props,
                    "button": {
                        "type": "STRING",
                        "enum": ["left", "right", "middle"],
                        "description": "Mouse button to click (default: left).",
                    },
                    "clicks": {
                        "type": "INTEGER",
                        "description": "Number of clicks: 1 for single click, 2 for double click, 3 for triple click.",
                    },
                    **safety_props,
                },
                "required": ["action_description"],
            },
        ),
        types.FunctionDeclaration(
            name="drag",
            description="Click and drag from normalized (x1, y1) to (x2, y2).",
            behavior=behavior,
            parameters={
                "type": "OBJECT",
                "properties": {
                    "x1": {"type": "NUMBER", "description": "Start X (0..1000)."},
                    "y1": {"type": "NUMBER", "description": "Start Y (0..1000)."},
                    "x2": {"type": "NUMBER", "description": "End X (0..1000)."},
                    "y2": {"type": "NUMBER", "description": "End Y (0..1000)."},
                    **safety_props,
                },
                "required": ["x1", "y1", "x2", "y2", "action_description"],
            },
        ),
        types.FunctionDeclaration(
            name="scroll",
            description=(
                "Scroll smoothly at normalized (x, y), or at the current cursor position if both "
                "are omitted. Use 'small' when the user asks to scroll a bit or slowly."
            ),
            behavior=behavior,
            parameters={
                "type": "OBJECT",
                "properties": {
                    **coord_props,
                    "direction": {
                        "type": "STRING",
                        "enum": list(SCROLL_DIRECTIONS),
                        "description": "Direction to move through the content.",
                    },
                    "amount": {
                        "type": "STRING",
                        "enum": list(SCROLL_AMOUNTS),
                        "description": (
                            "small = a few lines, medium = about half a screen, "
                            "large = most of a screen (default: medium)."
                        ),
                    },
                    **safety_props,
                },
                "required": ["direction", "action_description"],
            },
        ),
        types.FunctionDeclaration(
            name="type_text",
            description="Type text into the currently focused field.",
            behavior=behavior,
            parameters={
                "type": "OBJECT",
                "properties": {
                    "text": {"type": "STRING", "description": "Exact text to type."},
                    "press_enter": {
                        "type": "BOOLEAN",
                        "description": "Whether to press Enter after typing (default: false).",
                    },
                    **safety_props,
                },
                "required": ["text", "action_description"],
            },
        ),
        types.FunctionDeclaration(
            name="press_hotkey",
            description=(
                "Press a key or keyboard shortcut on macOS, e.g. ['cmd', 'space'], ['cmd', 'c'], "
                "['enter'], ['esc'], ['cmd', 'shift', 'n']."
            ),
            behavior=behavior,
            parameters={
                "type": "OBJECT",
                "properties": {
                    "keys": {
                        "type": "ARRAY",
                        "items": {"type": "STRING"},
                        "description": "Ordered list of keys (modifiers first, final key last).",
                    },
                    **safety_props,
                },
                "required": ["keys", "action_description"],
            },
        ),
        types.FunctionDeclaration(
            name="open_app",
            description=(
                "Open a macOS app by name, or bring it to the front if it is already running. "
                "Returns the open apps, frontmost first."
            ),
            behavior=behavior,
            parameters={
                "type": "OBJECT",
                "properties": {
                    "app_name": {
                        "type": "STRING",
                        "description": "App name, e.g. 'Safari', 'Zen', 'System Settings'.",
                    },
                    **safety_props,
                },
                "required": ["app_name", "action_description"],
            },
        ),
        types.FunctionDeclaration(
            name="open_url",
            description="Open an http(s) web address in the user's default browser.",
            behavior=behavior,
            parameters={
                "type": "OBJECT",
                "properties": {
                    "url": {"type": "STRING", "description": "Web address, e.g. 'youtube.com'."},
                    **safety_props,
                },
                "required": ["url", "action_description"],
            },
        ),
        types.FunctionDeclaration(
            name="list_open_apps",
            description="List the running apps, frontmost first. Does not change anything on screen.",
            behavior=behavior,
            parameters={"type": "OBJECT", "properties": {}},
        ),
        types.FunctionDeclaration(
            name="confirm_pending_action",
            description=(
                "Execute a previously staged action ONLY AFTER the user has explicitly confirmed it aloud."
            ),
            behavior=behavior,
            parameters={
                "type": "OBJECT",
                "properties": {
                    "action_id": {
                        "type": "STRING",
                        "description": "The action_id returned when confirmation was requested.",
                    },
                },
                "required": ["action_id"],
            },
        ),
        types.FunctionDeclaration(
            name="cancel_pending_action",
            description="Cancel a previously staged action when the user declines or says stop/no.",
            behavior=behavior,
            parameters={
                "type": "OBJECT",
                "properties": {
                    "action_id": {
                        "type": "STRING",
                        "description": "The action_id returned when confirmation was requested.",
                    },
                },
                "required": ["action_id"],
            },
        ),
    ]


def _optional_float(value: Any) -> float | None:
    return None if value is None else float(value)


class ToolDispatcher:
    """Routes Gemini 4 Live tool calls through the voice confirmation gate and desktop controller."""

    def __init__(
        self,
        controller: DesktopController,
        confirmation_gate: ConfirmationGate,
    ) -> None:
        self._controller = controller
        self._gate = confirmation_gate

    @property
    def pending(self) -> PendingAction | None:
        return self._gate.current_pending()

    def execute(self, name: str, args: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        """Execute a tool call from Gemini. Returns (response_dict, did_modify_screen)."""
        return self._execute(name, args, clicked=False)

    def decide(self, action_id: str, approve: bool) -> tuple[dict[str, Any], bool]:
        """Apply the user's click on Approve or Cancel. Returns the same as execute()."""
        name = "confirm_pending_action" if approve else "cancel_pending_action"
        return self._execute(name, {"action_id": action_id}, clicked=True)

    def _execute(
        self, name: str, args: dict[str, Any], clicked: bool
    ) -> tuple[dict[str, Any], bool]:
        try:
            if name == "confirm_pending_action":
                action_id = str(args.get("action_id", "")).strip()
                pending, error = self._gate.pop_for_confirmation(action_id, clicked)
                if pending is None:
                    return {"status": "error", "message": error}, False
                self._restore_focus(pending, clicked)
                result = self._run_desktop_action(pending.tool_name, pending.args)
                result["confirmed_action_id"] = action_id
                return result, True

            if name == "cancel_pending_action":
                action_id = str(args.get("action_id", "")).strip()
                cancelled = self._gate.cancel(action_id)
                return {
                    "status": "cancelled" if cancelled else "not_found",
                    "action_id": action_id,
                }, False

            if name == "list_open_apps":
                return self._controller.list_open_apps(), False

            # Any other action could change focus or on-screen state, making the staged
            # action land somewhere the user did not approve.
            blocking = self._gate.current_pending()
            if blocking is not None:
                logger.warning(
                    "Tool '%s' skipped: action %s is awaiting confirmation",
                    name,
                    blocking.action_id,
                )
                return {
                    "status": "skipped_pending_confirmation",
                    "action_id": blocking.action_id,
                    "action_description": blocking.description,
                    "instruction": (
                        "This action was NOT executed because an earlier action is awaiting the "
                        "user's spoken confirmation. Wait for their answer, then call "
                        "confirm_pending_action(action_id) if they say yes, or "
                        "cancel_pending_action(action_id) if they say no or ask for something else."
                    ),
                }, False

            needs_confirm, reason = self._gate.evaluate(name, args)
            if needs_confirm:
                if (
                    name in {"click", "scroll"}
                    and not args.get("text")
                    and args.get("x") is None
                    and args.get("y") is None
                ):
                    # Pin the target now, in case the cursor moves before the user confirms.
                    args = {**args, **self._controller.cursor()}
                pending = self._gate.stage_action(
                    name, args, reason, focus=self._controller.capture_focus()
                )
                logger.warning(
                    "Confirmation required | id=%s | tool=%s | desc=%s | reason=%s",
                    pending.action_id,
                    name,
                    pending.description,
                    reason,
                )
                return {
                    "status": "confirmation_required",
                    "action_id": pending.action_id,
                    "action_description": pending.description,
                    "reason": reason,
                    "instruction": (
                        "Ask the user aloud to confirm this exact action before proceeding. "
                        "Wait for their spoken answer. Call confirm_pending_action(action_id) ONLY if "
                        "they explicitly say yes/confirm, or cancel_pending_action(action_id) if they say no."
                    ),
                }, False

            result = self._run_desktop_action(name, args)
            return result, True

        except (TextNotFoundError, AmbiguousTextError) as exc:
            logger.info("Tool '%s' did not click: %s", name, exc)
            return {"status": "error", "message": str(exc)}, False
        except ActionBlockedError as exc:
            logger.warning("Tool '%s' blocked: %s", name, exc)
            return {"status": "blocked", "message": str(exc)}, False
        except Exception as exc:
            logger.exception("Tool '%s' failed with args=%s", name, args)
            return {
                "status": "error",
                "error_type": type(exc).__name__,
                "message": str(exc),
            }, False

    def _restore_focus(self, pending: PendingAction, clicked: bool) -> None:
        try:
            self._controller.restore_focus(pending.focus)
        except FocusError:
            # Keystrokes go to whatever is in front, so the right window is essential. After a
            # spoken yes with no known window, nothing suggests that the focus has moved.
            uses_keyboard = pending.tool_name in {"press_hotkey", "type_text"}
            if uses_keyboard and (clicked or pending.focus is not None):
                raise

    def _run_desktop_action(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if name == "move_mouse":
            return self._controller.move_mouse(x=float(args["x"]), y=float(args["y"]))
        if name == "click":
            return self._controller.click(
                x=_optional_float(args.get("x")),
                y=_optional_float(args.get("y")),
                button=str(args.get("button", "left")),
                clicks=int(args.get("clicks", 1)),
                text=str(args.get("text") or "").strip() or None,
            )
        if name == "drag":
            return self._controller.drag(
                x1=float(args["x1"]),
                y1=float(args["y1"]),
                x2=float(args["x2"]),
                y2=float(args["y2"]),
            )
        if name == "scroll":
            return self._controller.scroll(
                direction=str(args["direction"]),
                amount=str(args.get("amount", "medium")),
                x=_optional_float(args.get("x")),
                y=_optional_float(args.get("y")),
            )
        if name == "type_text":
            return self._controller.type_text(
                text=str(args["text"]),
                press_enter=bool(args.get("press_enter", False)),
            )
        if name == "press_hotkey":
            keys = [str(k) for k in args.get("keys", [])]
            return self._controller.press_hotkey(keys=keys)
        if name == "open_app":
            return self._controller.open_app(app_name=str(args["app_name"]))
        if name == "open_url":
            return self._controller.open_url(url=str(args["url"]))
        raise ValueError(f"Unknown tool: '{name}'")
