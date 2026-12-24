"""Configuration loading and validation for Gemini 4 Live Computer Use."""

from __future__ import annotations

import os
from dataclasses import dataclass
from dotenv import load_dotenv

VALID_THINKING_LEVELS = {"minimal", "low", "medium", "high"}
VALID_KILL_SWITCH_MODES = {"exit", "pause"}
VALID_CONFIRMATION_MODES = {"sensitive", "all", "none"}

# Friendly key names mapped to pynput GlobalHotKeys syntax
_SPECIAL_KEY_MAP = {
    "cmd": "<cmd>",
    "command": "<cmd>",
    "super": "<cmd>",
    "ctrl": "<ctrl>",
    "control": "<ctrl>",
    "alt": "<alt>",
    "option": "<alt>",
    "opt": "<alt>",
    "shift": "<shift>",
    "esc": "<esc>",
    "escape": "<esc>",
    "space": "<space>",
    "enter": "<enter>",
    "return": "<enter>",
    "tab": "<tab>",
    "backspace": "<backspace>",
    "delete": "<delete>",
    "up": "<up>",
    "down": "<down>",
    "left": "<left>",
    "right": "<right>",
    **{f"f{i}": f"<f{i}>" for i in range(1, 21)},
}


def normalize_hotkey(hotkey: str) -> str:
    """Convert friendly hotkey strings like 'cmd+shift+esc' into pynput syntax '<cmd>+<shift>+<esc>'."""
    parts = [part.strip().lower() for part in hotkey.split("+") if part.strip()]
    if not parts:
        raise ValueError("KILL_SWITCH_HOTKEY cannot be empty.")

    normalized: list[str] = []
    for part in parts:
        if part.startswith("<") and part.endswith(">"):
            normalized.append(part)
        elif part in _SPECIAL_KEY_MAP:
            normalized.append(_SPECIAL_KEY_MAP[part])
        elif len(part) == 1:
            normalized.append(part)
        else:
            raise ValueError(
                f"Unrecognized key '{part}' in KILL_SWITCH_HOTKEY='{hotkey}'. "
                "Use keys like cmd, ctrl, alt, shift, esc, f1-f20, or single characters."
            )
    return "+".join(normalized)


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _parse_optional_int(value: str | None) -> int | None:
    if value is None or value.strip() == "":
        return None
    return int(value.strip())


@dataclass(frozen=True)
class AppConfig:
    api_key: str
    model: str = "gemini-4-live"
    api_version: str = "v1beta"
    thinking_level: str = "minimal"
    voice_name: str | None = None

    screen_fps: float = 1.0
    monitor_index: int = 1
    screen_max_width: int = 1280
    jpeg_quality: int = 75
    draw_cursor_overlay: bool = True
    draw_grid_overlay: bool = True

    audio_input_sample_rate: int = 16000
    audio_output_sample_rate: int = 24000
    audio_input_device: int | None = None
    audio_output_device: int | None = None
    mute_mic_while_speaking: bool = True

    kill_switch_hotkey_raw: str = "cmd+shift+esc"
    kill_switch_hotkey: str = "<cmd>+<shift>+<esc>"
    kill_switch_mode: str = "exit"
    corner_failsafe: bool = True

    confirmation_mode: str = "sensitive"
    confirmation_min_delay_sec: float = 1.5

    @classmethod
    def from_env(cls, env_path: str | None = None) -> "AppConfig":
        load_dotenv(dotenv_path=env_path)

        api_key = os.getenv("GEMINI_API_KEY", "").strip()
        if not api_key or api_key == "your_gemini_api_key_here":
            raise ValueError(
                "GEMINI_API_KEY is missing. Copy .env.example to .env and set your API key."
            )

        thinking_level = os.getenv("THINKING_LEVEL", "minimal").strip().lower()
        if thinking_level not in VALID_THINKING_LEVELS:
            raise ValueError(
                f"THINKING_LEVEL must be one of {sorted(VALID_THINKING_LEVELS)}, got '{thinking_level}'."
            )

        kill_switch_hotkey_raw = os.getenv("KILL_SWITCH_HOTKEY", "cmd+shift+esc").strip()
        kill_switch_hotkey = normalize_hotkey(kill_switch_hotkey_raw)

        kill_switch_mode = os.getenv("KILL_SWITCH_MODE", "exit").strip().lower()
        if kill_switch_mode not in VALID_KILL_SWITCH_MODES:
            raise ValueError(
                f"KILL_SWITCH_MODE must be one of {sorted(VALID_KILL_SWITCH_MODES)}, got '{kill_switch_mode}'."
            )

        confirmation_mode = os.getenv("CONFIRMATION_MODE", "sensitive").strip().lower()
        if confirmation_mode not in VALID_CONFIRMATION_MODES:
            raise ValueError(
                f"CONFIRMATION_MODE must be one of {sorted(VALID_CONFIRMATION_MODES)}, got '{confirmation_mode}'."
            )

        voice_name = os.getenv("VOICE_NAME", "").strip() or None

        return cls(
            api_key=api_key,
            model=os.getenv("GEMINI_MODEL", "gemini-4-live").strip() or "gemini-4-live",
            api_version=os.getenv("GEMINI_API_VERSION", "v1beta").strip() or "v1beta",
            thinking_level=thinking_level,
            voice_name=voice_name,
            screen_fps=max(0.2, min(5.0, float(os.getenv("SCREEN_FPS", "1.0")))),
            monitor_index=int(os.getenv("MONITOR_INDEX", "1")),
            screen_max_width=max(640, int(os.getenv("SCREEN_MAX_WIDTH", "1280"))),
            jpeg_quality=max(30, min(95, int(os.getenv("JPEG_QUALITY", "75")))),
            draw_cursor_overlay=_parse_bool(os.getenv("DRAW_CURSOR_OVERLAY"), True),
            draw_grid_overlay=_parse_bool(os.getenv("DRAW_GRID_OVERLAY"), True),
            audio_input_sample_rate=int(os.getenv("AUDIO_INPUT_SAMPLE_RATE", "16000")),
            audio_output_sample_rate=int(os.getenv("AUDIO_OUTPUT_SAMPLE_RATE", "24000")),
            audio_input_device=_parse_optional_int(os.getenv("AUDIO_INPUT_DEVICE")),
            audio_output_device=_parse_optional_int(os.getenv("AUDIO_OUTPUT_DEVICE")),
            mute_mic_while_speaking=_parse_bool(os.getenv("MUTE_MIC_WHILE_SPEAKING"), True),
            kill_switch_hotkey_raw=kill_switch_hotkey_raw,
            kill_switch_hotkey=kill_switch_hotkey,
            kill_switch_mode=kill_switch_mode,
            corner_failsafe=_parse_bool(os.getenv("CORNER_FAILSAFE"), True),
            confirmation_mode=confirmation_mode,
            confirmation_min_delay_sec=max(
                0.0, float(os.getenv("CONFIRMATION_MIN_DELAY_SEC", "1.5"))
            ),
        )
