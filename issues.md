# Known Issues & Improvement Backlog

Audit of `gemini-live-cu` based on the current codebase and runtime logs (`logs/gemini_live_cu.log`).

---

## High Priority

### 1. Thinking mode (`low`/`medium`/`high`) fails with server-side system errors
- **Files:** `src/gemini_live_cu/tools.py`, `src/gemini_live_cu/app.py`
- **Evidence:** In `logs/gemini_live_cu.log` (lines 1–49), every session running with `thinking=low` (which sets tool `behavior="NON_BLOCKING"`) never receives a `tool_call`. Instead, `InteractionStatus.IN_PROGRESS` is immediately followed by Gemini saying *"A system error occurred, so please try again in a moment."*
- **Impact:** Forces the app to run with `thinking=minimal`, significantly degrading spatial reasoning, multi-step planning, and adherence to system instructions.
- **Suggested Fix:** Investigate `google-genai` Live API `NON_BLOCKING` tool schema / `FunctionResponse` `scheduling` requirements for `gemini-4-live` when `thinking_config` is enabled, and log full raw response payloads on `IN_PROGRESS` / error turns.

### 2. Missing OS-level macOS tools (over-reliance on brittle Spotlight & raw clicks)
- **Status (2026-12-25):** Added `open_app` (also focuses), `open_url` and `list_open_apps`, plus a 0.5s wait before Enter in `type_text`. Not added: `quit_app`; quitting still goes through `cmd+q`.
- **Files:** `src/gemini_live_cu/tools.py`, `src/gemini_live_cu/controller.py`
- **Evidence:** In `logs/gemini_live_cu.log` (lines 172–216), asking to open the Zen browser caused Gemini to repeatedly press `cmd+space` and blindly type `Zen` + `Enter`, launching **System Settings** over and over instead of checking Spotlight's top match.
- **Impact:** Basic tasks like launching/focusing apps or opening URLs fail repeatedly.
- **Suggested Fix:** Add native macOS tools alongside GUI controls:
  - `open_app(app_name)` (via `open -a <app_name>`)
  - `focus_app(app_name)` / `quit_app(app_name)` (via AppleScript / `osascript`)
  - `open_url(url)` (via `open <url>`)
  - `list_open_apps()` so the model knows what is actually running and focused.

### 3. Broken scrolling — huge instantaneous jumps instead of smooth scrolling
- **Status (2026-12-25):** Fixed: `scroll` takes a direction and `small`/`medium`/`large` (200/450/800 px) and sends small steps.
- **Files:** `src/gemini_live_cu/tools.py`, `src/gemini_live_cu/controller.py`
- **Evidence:** In `logs/gemini_live_cu.log` (lines 266–286), *"Just scroll a bit"* produced `scroll(dy=-500)`, and *"Scroll slowly and gradually"* produced `scroll(dy=-200)`.
- **Root Cause:** `tools.py` describes `dy` as *"Vertical scroll steps"* without specifying scale or range, so the model guesses pixel values. `controller.py` then sends `self._mouse.scroll(dx, dy)` in a single instantaneous call with no clamping or animation.
- **Suggested Fix:**
  - Document a clear small range in the tool schema (e.g. `-10..10` or `amount: "small" | "medium" | "large"`).
  - Implement smooth, stepped scrolling in `DesktopController.scroll()` (sending small increments over `duration_sec`, similar to `drag()`), with a sensible upper clamp.

### 4. Coordinate grid overlay occludes the left Dock / vertical browser sidebar
- **Files:** `src/gemini_live_cu/screen.py`
- **Root Cause:** `_draw_grid()` draws opaque dark label rectangles at `x = 2..30` along the entire left edge, directly covering left-aligned macOS Docks and vertical browser sidebars (e.g., Zen browser tabs/bookmarks).
- **Impact:** The model cannot clearly see sidebar/dock icons and repeatedly misclicks (`x=14, y=440`, `x=15, y=570`, `x=45, y=680`).
- **Suggested Fix:**
  - Move or make left-edge grid labels semi-transparent / inset, or place them on the right/bottom edges or make the grid toggleable on demand.
  - Increase `screen_max_width` (e.g., `1440` or `1600`) and `jpeg_quality` (e.g., `85`) for sharper small icons and text.

### 5. No way to click the current cursor position or read cursor coordinates in tool responses
- **Status (2026-12-25):** Fixed: `x`/`y` are optional on `click` and `scroll`, and mouse results return the actual cursor position (except `drag`).
- **Files:** `src/gemini_live_cu/tools.py`, `src/gemini_live_cu/controller.py`
- **Evidence:** In `logs/gemini_live_cu.log` (lines 230–234), the user said *"Right now it is on the Zen one. Just click it"*, and Gemini still guessed new coordinates `(95, 684)` and moved the mouse *away* from the icon.
- **Suggested Fix:** Make `x` and `y` optional on `click` (defaulting to current cursor position when omitted) and return the resulting normalized cursor position in tool responses.

---

## Medium Priority

### 6. Barge-in is disabled by default due to `mute_mic_while_speaking=True`
- **Status (2026-12-25):** Fixed: audio moved to a local control page, whose browser provides echo cancellation. The microphone is never muted; `audio.py` and its settings are gone. Not yet tried in a live session.
- **Files:** `src/gemini_live_cu/config.py`, `src/gemini_live_cu/audio.py`, `README.md`
- **Root Cause:** `README.md` advertises *"instant barge-in"*, but `config.py` defaults `mute_mic_while_speaking` to `True`, which feeds silence (`b"\x00"`) into the input stream whenever Gemini is speaking plus a `0.35s` echo tail.
- **Impact:** The user cannot interrupt Gemini mid-sentence to correct a wrong action.
- **Suggested Fix:** Support proper acoustic echo cancellation (AEC) or macOS Voice Processing I/O (or document headphones + `MUTE_MIC_WHILE_SPEAKING=false` for barge-in).

### 7. Blindly firing multiple actions / ignoring `confirmation_required`
- **Status (2026-12-25):** Confirmation part fixed: `ToolDispatcher` skips every other action while one is awaiting confirmation, including across separate tool calls. Still open: typing without focusing the right field first.
- **Files:** `src/gemini_live_cu/app.py`, `src/gemini_live_cu/tools.py`
- **Evidence:**
  - In `logs/gemini_live_cu.log` (lines 140–152), when `cmd+q` returned `confirmation_required`, the model ignored the stop instruction and fired `cmd+space` and `type_text("Zen")` in the same turn.
  - At line 298, the model called `type_text("youtube.com", press_enter=True)` without focusing the browser address bar (`cmd+l`) first.
- **Suggested Fix:** If any tool call in a batch returns `confirmation_required`, short-circuit and skip executing remaining tool calls in that same `tool_call.function_calls` batch, returning a `"skipped_pending_confirmation"` status for the rest.

### 8. Fixed `0.35s` post-action frame delay is often too short
- **Status (2026-12-25):** Fixed: the wait depends on the action (0.1s for mouse moves up to about 2s for `open_url`), and a follow-up frame is requested 1s later. Waits are estimates, not yet tuned in a live session.
- **Files:** `src/gemini_live_cu/app.py`
- **Root Cause:** After any screen-modifying tool call, `_receive_loop` sleeps a hardcoded `0.35s` before capturing the updated frame.
- **Impact:** App launches, page navigations, and macOS window animations haven't settled yet, so Gemini sees a stale frame and thinks its action failed.
- **Suggested Fix:** Use action-aware settle delays (e.g., shorter for `move_mouse`, longer for `press_hotkey`/`open_app`/clicks that trigger navigation) or send a second follow-up frame ~1s later.

### 9. Safety gate normalization mismatch & noisy `cmd+w` gating
- **Status (2026-12-25):** Bypass fixed: the gate and controller share `keys.py`, which also covers aliases such as `command`. Keyword matching now uses word boundaries. Decided to keep gating `cmd+w` while misclicks and focus errors remain common.
- **Files:** `src/gemini_live_cu/safety.py`
- **Root Cause:**
  1. `ConfirmationGate.evaluate()` checks `frozenset(raw_keys)` directly without splitting `"+"`-delimited strings (unlike `DesktopController.press_hotkey()`), so passing `["cmd+q"]` bypasses `SENSITIVE_HOTKEYS`.
  2. `cmd+w` (closing a single browser tab) is in `SENSITIVE_HOTKEYS`, causing slow spoken confirmation loops for routine tab-closing requests.
- **Suggested Fix:** Share key-expansion logic between `controller.py` and `safety.py`, and consider making `SENSITIVE_HOTKEYS` configurable (or removing `cmd+w` from the default destructive list).

---

## Low Priority

### 10. `pynput.keyboard.type()` reliability on macOS
- **Files:** `src/gemini_live_cu/controller.py`
- **Issue:** `pynput`'s `keyboard.type()` can drop characters or mishandle symbols/URLs on macOS under fast typing.
- **Suggested Fix:** Add a small inter-keystroke delay or support clipboard-paste (`pbcopy` + `cmd+v`, restoring the previous clipboard) for longer text/URLs.

### 11. `mss.mss()` re-instantiated on every frame capture
- **Files:** `src/gemini_live_cu/screen.py`
- **Issue:** `capture_jpeg()` opens and closes a new `mss.mss()` context and re-queries `sct.monitors` on every single frame.
- **Suggested Fix:** Reuse an `mss` instance per capture thread (or only refresh monitor bounds periodically) to reduce per-frame overhead.

---

## Reported in live use

### 12. Gemini narrates every action
- **Status (2026-12-25):** Instructions rewritten: it works silently and speaks only to answer, ask for confirmation, clarify, or report that something could not be done. This relies on the model following them. Not yet confirmed live.

### 13. Clicks land on the wrong item (e.g. the wrong WhatsApp chat)
- **Status (2026-12-25):** `click` accepts `text`, located with on-device text recognition (`ocr.py`) instead of estimated coordinates. Icons without text still rely on estimates. Not yet confirmed live.
