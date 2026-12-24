"""Real-time bidirectional PCM audio I/O for Gemini 4 Live."""

from __future__ import annotations

import asyncio
import collections
import threading
import time
from typing import Any

import sounddevice as sd


class AudioIO:
    """Streams 16kHz PCM microphone audio in and plays 24kHz PCM speaker audio out."""

    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        input_sample_rate: int = 16000,
        output_sample_rate: int = 24000,
        input_device: int | None = None,
        output_device: int | None = None,
        input_chunk_ms: int = 40,
        mute_mic_while_speaking: bool = True,
        echo_tail_sec: float = 0.35,
    ) -> None:
        self._loop = loop
        self.input_sample_rate = input_sample_rate
        self.output_sample_rate = output_sample_rate
        self.input_device = input_device
        self.output_device = output_device
        self.input_blocksize = int(input_sample_rate * input_chunk_ms / 1000)
        self.mute_mic_while_speaking = mute_mic_while_speaking
        self.echo_tail_sec = echo_tail_sec

        self.input_queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=100)
        self._playback_buffer: collections.deque[bytes] = collections.deque()
        self._playback_partial = bytearray()
        self._playback_lock = threading.Lock()
        self._last_playback_time: float = 0.0

        self._input_stream: sd.RawInputStream | None = None
        self._output_stream: sd.RawOutputStream | None = None

    @property
    def is_speaking(self) -> bool:
        """True while audio is playing or within the post-playback echo tail."""
        with self._playback_lock:
            if self._playback_buffer or self._playback_partial:
                return True
            return (time.monotonic() - self._last_playback_time) < self.echo_tail_sec

    def start(self) -> None:
        """Start microphone input and speaker output audio streams."""
        while not self.input_queue.empty():  # Drop audio left over from a previous session
            self.input_queue.get_nowait()
        self._input_stream = sd.RawInputStream(
            samplerate=self.input_sample_rate,
            blocksize=self.input_blocksize,
            device=self.input_device,
            channels=1,
            dtype="int16",
            callback=self._on_audio_input,
        )
        self._output_stream = sd.RawOutputStream(
            samplerate=self.output_sample_rate,
            blocksize=int(self.output_sample_rate * 0.04),
            device=self.output_device,
            channels=1,
            dtype="int16",
            callback=self._on_audio_output,
        )
        self._input_stream.start()
        self._output_stream.start()

    def stop(self) -> None:
        """Stop and close both audio streams."""
        if self._input_stream is not None:
            self._input_stream.stop()
            self._input_stream.close()
            self._input_stream = None
        if self._output_stream is not None:
            self._output_stream.stop()
            self._output_stream.close()
            self._output_stream = None
        self.clear_playback()

    def enqueue_playback(self, pcm_bytes: bytes) -> None:
        """Append 24kHz int16 mono PCM bytes to the speaker playback buffer."""
        if not pcm_bytes:
            return
        with self._playback_lock:
            self._playback_buffer.append(pcm_bytes)
            self._last_playback_time = time.monotonic()

    def clear_playback(self) -> None:
        """Immediately flush queued playback audio (used on user barge-in)."""
        with self._playback_lock:
            self._playback_buffer.clear()
            self._playback_partial.clear()
            self._last_playback_time = 0.0

    def _on_audio_input(
        self, indata: Any, frames: int, time_info: Any, status: sd.CallbackFlags
    ) -> None:
        del frames, time_info, status
        if self.mute_mic_while_speaking and self.is_speaking:
            chunk = b"\x00" * len(indata)
        else:
            chunk = bytes(indata)
        self._loop.call_soon_threadsafe(self._push_input_chunk, chunk)

    def _push_input_chunk(self, chunk: bytes) -> None:
        if self.input_queue.full():
            try:
                self.input_queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            self.input_queue.put_nowait(chunk)
        except asyncio.QueueFull:
            pass

    def _on_audio_output(
        self, outdata: Any, frames: int, time_info: Any, status: sd.CallbackFlags
    ) -> None:
        del time_info, status
        needed = frames * 2  # int16 mono = 2 bytes per frame
        out = bytearray()

        with self._playback_lock:
            while len(out) < needed:
                if self._playback_partial:
                    take = min(needed - len(out), len(self._playback_partial))
                    out.extend(self._playback_partial[:take])
                    del self._playback_partial[:take]
                elif self._playback_buffer:
                    self._playback_partial.extend(self._playback_buffer.popleft())
                else:
                    break
            if out:
                self._last_playback_time = time.monotonic()

        if len(out) < needed:
            out.extend(b"\x00" * (needed - len(out)))

        outdata[:] = bytes(out)
