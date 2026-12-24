"""Main asyncio Gemini 4 Live voice + screen computer use application."""

from __future__ import annotations

import argparse
import asyncio
import logging
import signal
import sys
from collections.abc import Awaitable, Callable
from typing import Any

from google import genai
from google.genai import types

from gemini_live_cu import apps
from gemini_live_cu.audio import AudioIO
from gemini_live_cu.config import AppConfig
from gemini_live_cu.controller import DesktopController
from gemini_live_cu.killswitch import KillSwitch
from gemini_live_cu.logger import setup_logging
from gemini_live_cu.safety import ConfirmationGate
from gemini_live_cu.screen import ScreenCapturer
from gemini_live_cu.tools import ToolDispatcher, build_function_declarations

logger = logging.getLogger("gemini_live_cu.app")

SYSTEM_INSTRUCTION = """You are a real-time voice-controlled macOS computer use assistant.
You receive a continuous live video feed of the user's macOS screen and live audio from their microphone.

Coordinate system:
- All screen coordinates are normalized to (0..1000, 0..1000), where (0, 0) is the top-left corner and (1000, 1000) is the bottom-right corner of the displayed monitor.
- A cyan coordinate grid with labeled ticks (100..900) is overlaid along the top and left edges of the video feed. ALWAYS read exact (x, y) values from this grid before clicking!
- A red-and-white crosshair on the screen feed shows the current mouse cursor position. Use it to verify your aim and self-correct if a click misses.

Operating rules:
1. Keep spoken responses concise, natural, and helpful. Narrate briefly what you are doing.
2. Only interact with the screen when the user asks you to perform an action.
3. Execute ONE action (or a tight pair like click then type), then inspect the updated screen before deciding the next step. Do NOT blindly fire multiple clicks in a row.
4. Before pressing `cmd+q` or `cmd+w` to close a specific app, make sure that app window is actually focused (click inside its window or title bar first if needed).
5. For sensitive or destructive actions (deleting files, sending messages/emails, submitting forms or payments, quitting apps, running destructive commands), set `requires_confirmation=true`.
6. Whenever a tool returns `status: "confirmation_required"`, STOP calling other tools, immediately ask the user aloud to confirm the exact action, and WAIT for their spoken response.
   - Only call `confirm_pending_action(action_id)` after the user clearly says yes/go ahead/confirm.
   - Call `cancel_pending_action(action_id)` if they say no/cancel/stop or ask for something else instead.
   - Until then every other action returns `status: "skipped_pending_confirmation"` and is NOT executed. Do not retry it before the pending action is confirmed or cancelled.
7. If a tool returns `status: "blocked"` (paused or kill switch triggered), inform the user briefly and stop attempting actions.
8. To open or switch to an app use `open_app`, and to visit a website use `open_url`. Do NOT use Spotlight or Dock clicks for this unless `open_app` fails. If unsure which app is in front, call `list_open_apps`.
9. If the user says the cursor is already on the target, call `click` without x and y.
"""


# Seconds to let macOS finish animating before capturing the post-action frame.
# open_app and open_url also wait inside the controller.
_SETTLE_SEC = {
    "move_mouse": 0.1,
    "scroll": 0.3,
    "drag": 0.4,
    "type_text": 0.3,
    "click": 0.6,
    "press_hotkey": 0.6,
    "open_app": 0.5,
    "open_url": 1.2,
}
_DEFAULT_SETTLE_SEC = 0.6
_ENTER_SETTLE_SEC = 1.0  # Enter often submits a form, loads a page or launches an app
_FOLLOW_UP_FRAME_SEC = 1.0


def _settle_delay(result: dict[str, Any]) -> float:
    """Return how long to wait after an action, given its tool result.

    Uses the result rather than the tool name so that confirm_pending_action waits
    for the action it actually ran.
    """
    action = result.get("action")
    if result.get("press_enter") or (
        action == "press_hotkey" and "enter" in result.get("keys", [])
    ):
        return _ENTER_SETTLE_SEC
    return _SETTLE_SEC.get(action, _DEFAULT_SETTLE_SEC)


def _build_live_config(config: AppConfig) -> types.LiveConnectConfig:
    kwargs: dict[str, Any] = {
        "response_modalities": ["AUDIO"],
        "media_resolution": types.MediaResolution.MEDIA_RESOLUTION_HIGH,
        "system_instruction": types.Content(
            parts=[types.Part.from_text(text=SYSTEM_INSTRUCTION)]
        ),
        "tools": [
            types.Tool(
                function_declarations=build_function_declarations(config.thinking_level)
            )
        ],
        "input_audio_transcription": types.AudioTranscriptionConfig(),
        "output_audio_transcription": types.AudioTranscriptionConfig(),
    }

    if config.thinking_level != "minimal":
        kwargs["thinking_config"] = types.ThinkingConfig(
            thinking_level=config.thinking_level
        )

    if config.voice_name:
        kwargs["speech_config"] = types.SpeechConfig(
            voice_config=types.VoiceConfig(
                prebuilt_voice_config=types.PrebuiltVoiceConfig(
                    voice_name=config.voice_name
                )
            )
        )

    return types.LiveConnectConfig(**kwargs)


async def _audio_send_loop(
    session: Any,
    audio: AudioIO,
    sample_rate: int,
    stop_event: asyncio.Event,
) -> None:
    mime_type = f"audio/pcm;rate={sample_rate}"
    while not stop_event.is_set():
        try:
            chunk = await asyncio.wait_for(audio.input_queue.get(), timeout=0.25)
        except asyncio.TimeoutError:
            continue
        await session.send_realtime_input(
            audio=types.Blob(data=chunk, mime_type=mime_type)
        )


async def _screen_send_loop(
    session: Any,
    screen: ScreenCapturer,
    fps: float,
    refresh_event: asyncio.Event,
    stop_event: asyncio.Event,
) -> None:
    interval = 1.0 / fps
    frames_sent = 0
    while not stop_event.is_set():
        try:
            jpeg_bytes = await asyncio.to_thread(screen.capture_jpeg)
            await session.send_realtime_input(
                video=types.Blob(data=jpeg_bytes, mime_type="image/jpeg")
            )
            frames_sent += 1
            if frames_sent == 1:
                logger.info("First screen frame sent (%d bytes)", len(jpeg_bytes))
        except Exception:
            logger.exception("Screen capture/send error")
            raise
        refresh_event.clear()
        try:
            await asyncio.wait_for(refresh_event.wait(), timeout=interval)
        except asyncio.TimeoutError:
            pass


async def _receive_loop(
    session: Any,
    audio: AudioIO,
    screen: ScreenCapturer,
    dispatcher: ToolDispatcher,
    refresh_event: asyncio.Event,
    stop_event: asyncio.Event,
) -> None:
    while not stop_event.is_set():
        async for response in session.receive():
            if stop_event.is_set():
                return

            if getattr(response, "setup_complete", None) is not None:
                logger.info("Live session setup_complete received")

            if getattr(response, "go_away", None) is not None:
                logger.warning("Server sent go_away: %s", response.go_away)

            server_content = response.server_content
            if server_content is not None:
                if getattr(server_content, "interrupted", False):
                    logger.info("Audio interrupted (barge-in)")
                    audio.clear_playback()

                in_tx = getattr(server_content, "input_transcription", None)
                if in_tx and getattr(in_tx, "text", None):
                    logger.info("[User speech] %s", in_tx.text)

                out_tx = getattr(server_content, "output_transcription", None)
                if out_tx and getattr(out_tx, "text", None):
                    logger.info("[Gemini speech] %s", out_tx.text)

                if getattr(server_content, "interaction_status", None) is not None:
                    logger.info("Interaction status: %s", server_content.interaction_status)

                if getattr(server_content, "turn_complete_reason", None) is not None:
                    logger.info("Turn complete reason: %s", server_content.turn_complete_reason)

                model_turn = server_content.model_turn
                if model_turn and model_turn.parts:
                    for part in model_turn.parts:
                        inline_data = getattr(part, "inline_data", None)
                        if inline_data and inline_data.data:
                            mime = inline_data.mime_type or ""
                            if mime.startswith("audio/"):
                                audio.enqueue_playback(inline_data.data)
                        elif getattr(part, "text", None):
                            is_thought = getattr(part, "thought", False)
                            prefix = "[Gemini thought]" if is_thought else "[Gemini text]"
                            logger.info("%s %s", prefix, part.text)
                        elif getattr(part, "function_call", None) is not None:
                            logger.warning(
                                "Unexpected function_call inside model_turn.parts: %s",
                                part.function_call,
                            )

                if getattr(server_content, "turn_complete", False):
                    logger.debug("Turn complete")

            tool_cancellation = getattr(response, "tool_call_cancellation", None)
            if tool_cancellation is not None:
                logger.warning("Tool call cancelled by server: %s", tool_cancellation)

            tool_call = response.tool_call
            if tool_call and tool_call.function_calls:
                function_responses: list[types.FunctionResponse] = []
                settle_sec = 0.0

                for fc in tool_call.function_calls:
                    fc_args = dict(fc.args or {})
                    logger.info("Tool call: %s(%s)", fc.name, fc_args)
                    result, modified = await asyncio.to_thread(
                        dispatcher.execute, fc.name, fc_args
                    )
                    if result.get("status") == "error":
                        logger.error("Tool result error: %s -> %s", fc.name, result)
                    else:
                        logger.info("Tool result: %s -> %s", fc.name, result)
                    if modified:
                        settle_sec = max(settle_sec, _settle_delay(result))

                    function_responses.append(
                        types.FunctionResponse(
                            id=fc.id,
                            name=fc.name,
                            response=result,
                        )
                    )

                if settle_sec > 0:
                    # Wait for macOS UI animations to settle, then send a fresh frame
                    # BEFORE returning tool results so Gemini sees the updated screen state.
                    await asyncio.sleep(settle_sec)
                    try:
                        fresh_jpeg = await asyncio.to_thread(screen.capture_jpeg)
                        await session.send_realtime_input(
                            video=types.Blob(data=fresh_jpeg, mime_type="image/jpeg")
                        )
                    except Exception:
                        logger.exception("Failed to send post-action screen frame")
                    # Send another frame shortly after, for changes slower than the wait above.
                    asyncio.get_running_loop().call_later(
                        _FOLLOW_UP_FRAME_SEC, refresh_event.set
                    )

                try:
                    await session.send_tool_response(function_responses=function_responses)
                except Exception:
                    logger.exception("Failed to send tool response: %s", function_responses)
                    raise


async def _run_session(
    client: genai.Client,
    config: AppConfig,
    live_config: types.LiveConnectConfig,
    screen: ScreenCapturer,
    audio: AudioIO,
    controller: DesktopController,
    dispatcher: ToolDispatcher,
    stop_event: asyncio.Event,
) -> None:
    """Listen and act until cancelled or the connection ends."""
    refresh_event = asyncio.Event()
    try:
        # Start the mic before connecting so that words spoken meanwhile are buffered.
        audio.start()
        async with client.aio.live.connect(model=config.model, config=live_config) as session:
            try:
                logger.info("Connected to Gemini 4 Live session.")
                controller.enabled = True
                apps.play_sound("Tink")
                print("[Listening] Double-tap Ctrl to stop.")
                async with asyncio.TaskGroup() as tasks:
                    tasks.create_task(
                        _audio_send_loop(session, audio, config.audio_input_sample_rate, stop_event)
                    )
                    tasks.create_task(
                        _screen_send_loop(
                            session, screen, config.screen_fps, refresh_event, stop_event
                        )
                    )
                    tasks.create_task(
                        _receive_loop(session, audio, screen, dispatcher, refresh_event, stop_event)
                    )
            finally:
                # Go quiet before the connection closes, which can take a moment.
                controller.enabled = False
                audio.stop()
    finally:
        controller.enabled = False
        audio.stop()


async def _run_until_stopped(
    session: Callable[[], Awaitable[None]],
    toggle_event: asyncio.Event,
    stop_event: asyncio.Event,
    on_idle: Callable[[], None],
) -> None:
    """Alternate between idle and a running session each time toggle_event is set."""
    stop_waiter = asyncio.ensure_future(stop_event.wait())
    toggle_waiter = asyncio.ensure_future(toggle_event.wait())
    try:
        while True:
            print("[Idle] Not listening. Double-tap Ctrl to start.")
            await asyncio.wait({stop_waiter, toggle_waiter}, return_when=asyncio.FIRST_COMPLETED)
            if stop_event.is_set():
                return
            toggle_event.clear()
            toggle_waiter = asyncio.ensure_future(toggle_event.wait())

            logger.info("Listening started")
            print("[Connecting]")
            session_task = asyncio.ensure_future(session())
            try:
                await asyncio.wait(
                    {session_task, stop_waiter, toggle_waiter},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                if toggle_event.is_set():
                    # Clear before cleanup so that a double-tap during it starts a new session.
                    toggle_event.clear()
                    toggle_waiter = asyncio.ensure_future(toggle_event.wait())
            finally:
                session_task.cancel()
                results = await asyncio.gather(session_task, return_exceptions=True)
                on_idle()

            error = results[0]
            if isinstance(error, Exception):
                logger.error("Session ended unexpectedly", exc_info=error)
                print("[Error] The session ended unexpectedly. See the log file for details.")
            logger.info("Listening stopped")
            apps.play_sound("Pop")
            if stop_event.is_set():
                return
    finally:
        stop_waiter.cancel()
        toggle_waiter.cancel()


async def run_app(config: AppConfig) -> None:
    loop = asyncio.get_running_loop()

    screen = ScreenCapturer(
        monitor_index=config.monitor_index,
        max_width=config.screen_max_width,
        jpeg_quality=config.jpeg_quality,
        draw_cursor_overlay=config.draw_cursor_overlay,
        draw_grid_overlay=config.draw_grid_overlay,
    )
    confirmation_gate = ConfirmationGate(
        mode=config.confirmation_mode,
        min_delay_sec=config.confirmation_min_delay_sec,
    )
    toggle_event = asyncio.Event()

    def on_ctrl_double_tap() -> None:
        # Runs on the key listener thread. Block actions at once; a session re-enables them.
        controller.enabled = False
        loop.call_soon_threadsafe(toggle_event.set)

    killswitch = KillSwitch(
        loop=loop,
        hotkey=config.kill_switch_hotkey,
        hotkey_display=config.kill_switch_hotkey_raw,
        mode=config.kill_switch_mode,
        corner_failsafe=config.corner_failsafe,
        on_trigger=lambda _reason: confirmation_gate.clear_all(),
        on_ctrl_double_tap=on_ctrl_double_tap,
    )
    controller = DesktopController(screen=screen, killswitch=killswitch)
    dispatcher = ToolDispatcher(
        controller=controller, confirmation_gate=confirmation_gate
    )
    audio = AudioIO(
        loop=loop,
        input_sample_rate=config.audio_input_sample_rate,
        output_sample_rate=config.audio_output_sample_rate,
        input_device=config.audio_input_device,
        output_device=config.audio_output_device,
        mute_mic_while_speaking=config.mute_mic_while_speaking,
    )

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, killswitch.stop_event.set)
        except NotImplementedError:
            pass

    client = genai.Client(
        api_key=config.api_key,
        http_options={"api_version": config.api_version},
    )
    live_config = _build_live_config(config)

    logger.info("Starting Gemini 4 Live Computer Use (%s)", config.model)
    logger.info(
        "Monitor %d: %dx%d @ (%d, %d) | %.1f FPS | thinking=%s | confirm=%s | kill=%s (%s)",
        config.monitor_index,
        screen.bounds.width,
        screen.bounds.height,
        screen.bounds.left,
        screen.bounds.top,
        config.screen_fps,
        config.thinking_level,
        config.confirmation_mode,
        config.kill_switch_hotkey_raw,
        config.kill_switch_mode,
    )

    print("=" * 60)
    print(f"Gemini 4 Live Computer Use ({config.model})")
    print(
        f"Monitor {config.monitor_index}: {screen.bounds.width}x{screen.bounds.height} "
        f"@ ({screen.bounds.left}, {screen.bounds.top}) | {config.screen_fps} FPS"
    )
    print(f"Thinking level:    {config.thinking_level}")
    print(f"Confirmation mode: {config.confirmation_mode}")
    print(
        f"Kill switch:       {config.kill_switch_hotkey_raw} (mode: {config.kill_switch_mode})"
    )
    if config.corner_failsafe:
        print("Corner failsafe:   enabled (slam mouse to top-left 0,0)")
    print("Log file:          logs/gemini_live_cu.log")
    print("=" * 60)
    print("Double-tap Ctrl to start or stop listening. Press Ctrl+C or your kill switch to quit.\n")

    async def session() -> None:
        await _run_session(
            client, config, live_config, screen, audio, controller, dispatcher, killswitch.stop_event
        )

    controller.enabled = False
    killswitch.start()
    try:
        await _run_until_stopped(
            session, toggle_event, killswitch.stop_event, on_idle=confirmation_gate.clear_all
        )
    finally:
        killswitch.stop()
        print("\n[Stopped] Clean shutdown complete.")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Voice-controlled macOS computer use assistant powered by Gemini 4 Live."
    )
    parser.add_argument(
        "--env",
        default=None,
        help="Optional path to a .env file (defaults to .env in current directory).",
    )
    parser.add_argument(
        "--kill-switch",
        default=None,
        help="Override kill switch hotkey (e.g. 'cmd+shift+esc', 'ctrl+alt+k', 'f12').",
    )
    parser.add_argument(
        "--kill-mode",
        choices=["exit", "pause"],
        default=None,
        help="Override kill switch mode: 'exit' or 'pause'.",
    )
    parser.add_argument(
        "--confirm",
        choices=["sensitive", "all", "none"],
        default=None,
        help="Override voice confirmation mode.",
    )
    parser.add_argument(
        "--thinking",
        choices=["minimal", "low", "medium", "high"],
        default=None,
        help="Override Gemini 4 Live thinking level (default: minimal).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    setup_logging()
    args = parse_args(argv)
    try:
        config = AppConfig.from_env(env_path=args.env)
        overrides: dict[str, Any] = {}
        if args.kill_switch:
            from gemini_live_cu.config import normalize_hotkey

            overrides["kill_switch_hotkey_raw"] = args.kill_switch
            overrides["kill_switch_hotkey"] = normalize_hotkey(args.kill_switch)
        if args.kill_mode:
            overrides["kill_switch_mode"] = args.kill_mode
        if args.confirm:
            overrides["confirmation_mode"] = args.confirm
        if args.thinking:
            overrides["thinking_level"] = args.thinking
        if overrides:
            from dataclasses import replace

            config = replace(config, **overrides)

        asyncio.run(run_app(config))
    except KeyboardInterrupt:
        pass
    except Exception:
        logger.exception("Fatal error in gemini-live-cu")
        sys.exit(1)


if __name__ == "__main__":
    main()
