# Gemini 4 Live — Voice Computer Use (macOS)

A Python desktop assistant powered by **`gemini-4-live`** (Gemini Live API) that listens to your voice, watches your live screen feed, and controls your mouse & keyboard via normalized `(x, y)` coordinates — with a **customizable global kill switch** and **voice confirmation** for sensitive actions.

## Features
- **Double-tap Ctrl to Start/Stop:** The app starts idle, with the microphone, screen feed and Gemini connection off. Tap `Ctrl` twice quickly to start listening (you hear a sound once connected) and twice again to stop. Each start is a new conversation.
- **Real-time Voice + Live Screen Feed:** Streams 16 kHz PCM microphone audio and ~1 FPS JPEG screen frames (with a red/white crosshair showing the live cursor position) directly to `gemini-4-live`, with 24 kHz PCM spoken responses and instant barge-in.
- **`(x, y)` Mouse & Keyboard Control:** Normalized `0–1000` coordinate mapping to macOS logical points (Retina-safe) for `move_mouse`, `click`, `drag`, `scroll`, `type_text`, and `press_hotkey`. Clicks and scrolls can also use the current cursor position.
- **Direct App & Web Control:** `open_app`, `open_url` (http/https only), and `list_open_apps`, so opening things does not depend on Spotlight or Dock clicks.
- **Customizable Kill Switch:** Set any global hotkey via `KILL_SWITCH_HOTKEY` (e.g. `cmd+shift+esc`, `ctrl+alt+k`, `f12`) or CLI `--kill-switch`, with `exit` or `pause` modes plus an optional top-left corner `(0, 0)` failsafe.
- **Programmatic Voice Confirmation:** Gated actions (sensitive/destructive actions by default, or all actions if `CONFIRMATION_MODE=all`) are staged with an `action_id` and blocked until Gemini asks you aloud and you confirm.

## macOS Permissions Required
Before running, grant your terminal app (e.g. Terminal, iTerm2, VS Code, Cursor) permissions in **System Settings → Privacy & Security**:
1. **Screen Recording** (for live screen capture)
2. **Accessibility** (for mouse/keyboard control & global kill switch hotkey)
3. **Microphone** (for voice commands)

## Setup

```bash
# 1. Create virtualenv and install dependencies
uv sync

# 2. Configure your API key and preferences
cp .env.example .env
# Edit .env and set GEMINI_API_KEY=...
```

## Run

```bash
uv run gemini-live-cu
```

Then double-tap `Ctrl` to start talking. If this also opens macOS Dictation, change its shortcut in **System Settings → Keyboard → Dictation**.

### CLI Overrides
```bash
# Custom kill switch hotkey and pause mode
uv run gemini-live-cu --kill-switch "ctrl+alt+k" --kill-mode pause

# Require voice confirmation before EVERY mouse/keyboard action
uv run gemini-live-cu --confirm all
```
