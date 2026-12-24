"""Find text on screen with macOS's on-device text recognition (Vision framework)."""

from __future__ import annotations

import io
import re
from dataclasses import dataclass
from difflib import SequenceMatcher

import objc
from Foundation import NSData
from PIL import Image

_MIN_SIMILARITY = 0.8  # Tolerates recognition errors and names spelled as heard
_MIN_SIMILAR_LENGTH = 5  # Shorter words must match exactly: "end" is not "Send"

_vision: dict[str, object] = {}


@dataclass(frozen=True)
class TextLine:
    """A line of text with its box as fractions (0..1) of the image, from the top left."""

    text: str
    left: float
    top: float
    width: float
    height: float


@dataclass(frozen=True)
class Match:
    text: str  # The whole line
    x: float  # Centre of the matching part, as fractions of the image
    y: float


def _load_vision() -> dict[str, object]:
    if not _vision:
        objc.registerMetaDataForSelector(
            b"VNImageRequestHandler",
            b"performRequests:error:",
            {"retval": {"type": objc._C_NSBOOL}, "arguments": {3: {"type_modifier": objc._C_OUT}}},
        )
        objc.loadBundle("Vision", _vision, "/System/Library/Frameworks/Vision.framework")
    return _vision


def read_lines(image: Image.Image) -> list[TextLine]:
    """Return the text lines found in the image.

    The accurate mode sometimes skips lines entirely. The fast mode finds them, and reads
    small text well when enlarged, so it fills the gaps.
    """
    lines = _recognize(image, fast=False)
    enlarged = image.resize((image.width * 2, image.height * 2), Image.Resampling.LANCZOS)
    for extra in _recognize(enlarged, fast=True):
        x, y = extra.left + extra.width / 2, extra.top + extra.height / 2
        if not any(
            line.left <= x <= line.left + line.width and line.top <= y <= line.top + line.height
            for line in lines
        ):
            lines.append(extra)
    return lines


def _recognize(image: Image.Image, fast: bool) -> list[TextLine]:
    vision = _load_vision()
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", compress_level=1)
    data = NSData.dataWithData_(buffer.getvalue())
    with objc.autorelease_pool():
        request = vision["VNRecognizeTextRequest"].alloc().init()
        request.setRecognitionLevel_(1 if fast else 0)
        request.setUsesLanguageCorrection_(False)  # It would "correct" names
        handler = vision["VNImageRequestHandler"].alloc().initWithData_options_(data, {})
        ok, error = handler.performRequests_error_([request], None)
        if not ok:
            raise RuntimeError(f"Text recognition failed: {error}")
        lines = []
        for observation in request.results() or []:
            candidates = observation.topCandidates_(1)
            if not candidates:
                continue
            (left, bottom), (width, height) = observation.boundingBox()
            lines.append(
                TextLine(str(candidates[0].string()), left, 1 - bottom - height, width, height)
            )
        return lines


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def _part(line: TextLine, start: int, end: int) -> Match:
    """Match covering characters start..end, assuming evenly spaced characters."""
    middle = (start + end) / 2 / max(1, len(line.text))
    return Match(line.text, line.left + line.width * middle, line.top + line.height / 2)


def find(query: str, lines: list[TextLine]) -> list[Match]:
    """Return the best kind of match: whole lines, else parts of lines, else similar text."""
    wanted = _normalize(query)
    if not wanted:
        return []
    whole = [_part(line, 0, len(line.text)) for line in lines if _normalize(line.text) == wanted]
    if whole:
        return whole

    pattern = re.compile(
        r"(?<!\w)" + r"\s+".join(map(re.escape, query.split())) + r"(?!\w)", re.IGNORECASE
    )
    parts = [_part(line, *m.span()) for line in lines if (m := pattern.search(line.text))]
    if parts:
        return parts

    if len(wanted) < _MIN_SIMILAR_LENGTH:
        return []
    scored = []
    word_count = len(wanted.split())
    for line in lines:
        words = list(re.finditer(r"\S+", line.text))
        best: tuple[float, Match] | None = None
        for i in range(max(1, len(words) - word_count + 1)):
            window = words[i : i + word_count]
            if not window:
                continue
            start, end = window[0].start(), window[-1].end()
            score = SequenceMatcher(None, wanted, _normalize(line.text[start:end])).ratio()
            if score >= _MIN_SIMILARITY and (best is None or score > best[0]):
                best = (score, _part(line, start, end))
        if best is not None:
            scored.append(best)
    top = max((score for score, _ in scored), default=0)
    return [match for score, match in scored if score >= top - 0.02]
