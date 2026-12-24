"""Screen capture and normalized coordinate mapping for macOS."""

from __future__ import annotations

import io
from dataclasses import dataclass

import mss
import Quartz
from PIL import Image, ImageDraw
from pynput.mouse import Controller as MouseController

from gemini_live_cu import ocr
from gemini_live_cu.server import PAGE_TITLE


@dataclass(frozen=True)
class ScreenBounds:
    """Logical screen bounds in OS coordinate points (matches pynput on macOS)."""

    left: int
    top: int
    width: int
    height: int

    def normalized_to_logical(self, x: float, y: float) -> tuple[int, int]:
        """Map normalized (0..1000, 0..1000) coordinates to logical screen points."""
        clamped_x = max(0.0, min(1000.0, float(x)))
        clamped_y = max(0.0, min(1000.0, float(y)))
        logical_x = int(round(self.left + (clamped_x / 1000.0) * self.width))
        logical_y = int(round(self.top + (clamped_y / 1000.0) * self.height))
        return logical_x, logical_y

    def logical_to_normalized(self, x: float, y: float) -> tuple[float, float]:
        """Map logical screen points back to normalized (0..1000, 0..1000) coordinates."""
        nx = ((float(x) - self.left) / max(1, self.width)) * 1000.0
        ny = ((float(y) - self.top) / max(1, self.height)) * 1000.0
        return round(nx, 1), round(ny, 1)


@dataclass(frozen=True)
class TextMatch:
    """On-screen text and the normalized (0..1000) position to click it at."""

    text: str
    x: float
    y: float


def _is_control_page_at(x: float, y: float, windows: list[dict]) -> bool:
    """Whether the topmost window at a logical screen point is our control page."""
    for window in windows:  # Front to back
        bounds = window["kCGWindowBounds"]
        if (
            window.get("kCGWindowLayer") == 0
            and bounds["X"] <= x < bounds["X"] + bounds["Width"]
            and bounds["Y"] <= y < bounds["Y"] + bounds["Height"]
        ):
            return PAGE_TITLE in (window.get("kCGWindowName") or "")
    return False


class ScreenCapturer:
    """Captures macOS screen frames as resized JPEGs with optional cursor overlay."""

    def __init__(
        self,
        monitor_index: int = 1,
        max_width: int = 1280,
        jpeg_quality: int = 75,
        draw_cursor_overlay: bool = True,
        draw_grid_overlay: bool = True,
    ) -> None:
        self.monitor_index = monitor_index
        self.max_width = max_width
        self.jpeg_quality = jpeg_quality
        self.draw_cursor_overlay = draw_cursor_overlay
        self.draw_grid_overlay = draw_grid_overlay
        self._mouse = MouseController()
        self.bounds = self._detect_bounds()

    def _detect_bounds(self) -> ScreenBounds:
        with mss.mss() as sct:
            if self.monitor_index < 0 or self.monitor_index >= len(sct.monitors):
                raise ValueError(
                    f"MONITOR_INDEX={self.monitor_index} is out of range. "
                    f"Available indices: 0..{len(sct.monitors) - 1}."
                )
            mon = sct.monitors[self.monitor_index]
            return ScreenBounds(
                left=int(mon["left"]),
                top=int(mon["top"]),
                width=int(mon["width"]),
                height=int(mon["height"]),
            )

    def get_cursor_normalized(self) -> tuple[float, float]:
        cx, cy = self._mouse.position
        return self.bounds.logical_to_normalized(cx, cy)

    def find_text(self, query: str) -> list[TextMatch]:
        """Find visible text. Skips the control page, whose log repeats what Gemini looks for."""
        found = ocr.find(query, ocr.read_lines(self._grab()))
        windows = Quartz.CGWindowListCopyWindowInfo(
            Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements,
            Quartz.kCGNullWindowID,
        )
        matches = []
        for match in found:
            x, y = match.x * 1000, match.y * 1000
            if not _is_control_page_at(*self.bounds.normalized_to_logical(x, y), windows or []):
                matches.append(TextMatch(match.text, round(x, 1), round(y, 1)))
        return matches

    def _grab(self) -> Image.Image:
        """Capture the configured monitor at full resolution, without overlays."""
        with mss.mss() as sct:
            mon = sct.monitors[self.monitor_index]
            self.bounds = ScreenBounds(
                left=int(mon["left"]),
                top=int(mon["top"]),
                width=int(mon["width"]),
                height=int(mon["height"]),
            )
            shot = sct.grab(mon)

        return Image.frombytes("RGB", shot.size, shot.rgb)

    def capture_jpeg(self) -> bytes:
        """Capture the configured monitor and return JPEG bytes."""
        img = self._grab()

        if img.width > self.max_width:
            scale = self.max_width / img.width
            new_height = max(1, int(round(img.height * scale)))
            img = img.resize((self.max_width, new_height), Image.Resampling.LANCZOS)

        if self.draw_grid_overlay:
            self._draw_grid(img)

        if self.draw_cursor_overlay:
            self._draw_cursor(img)

        buffer = io.BytesIO()
        img.save(buffer, format="JPEG", quality=self.jpeg_quality, optimize=True)
        return buffer.getvalue()

    def _draw_grid(self, img: Image.Image) -> None:
        """Draw a subtle 0..1000 coordinate grid with labeled ticks along top & left edges."""
        overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        w, h = img.size

        for tick in range(100, 1000, 100):
            x = int(round((tick / 1000.0) * w))
            y = int(round((tick / 1000.0) * h))

            # Subtle translucent gridlines
            draw.line((x, 0, x, h), fill=(0, 255, 255, 65), width=1)
            draw.line((0, y, w, y), fill=(0, 255, 255, 65), width=1)

            # High-contrast numeric labels at top and left edges
            label = str(tick)
            draw.rectangle((x - 14, 2, x + 16, 16), fill=(0, 0, 0, 165))
            draw.text((x - 12, 3), label, fill=(0, 255, 255, 235))

            draw.rectangle((2, y - 7, 30, y + 7), fill=(0, 0, 0, 165))
            draw.text((4, y - 6), label, fill=(0, 255, 255, 235))

        composited = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
        img.paste(composited)

    def _draw_cursor(self, img: Image.Image) -> None:
        cx, cy = self._mouse.position
        rel_x = (cx - self.bounds.left) / max(1, self.bounds.width)
        rel_y = (cy - self.bounds.top) / max(1, self.bounds.height)
        if not (0.0 <= rel_x <= 1.0 and 0.0 <= rel_y <= 1.0):
            return

        px = int(round(rel_x * img.width))
        py = int(round(rel_y * img.height))
        draw = ImageDraw.Draw(img)
        radius = 10
        # Outer white ring + inner red crosshair for contrast on both light and dark UIs
        draw.ellipse(
            (px - radius, py - radius, px + radius, py + radius),
            outline=(255, 255, 255),
            width=3,
        )
        draw.ellipse(
            (px - radius + 2, py - radius + 2, px + radius - 2, py + radius - 2),
            outline=(255, 59, 48),
            width=2,
        )
        draw.line((px - 14, py, px + 14, py), fill=(255, 59, 48), width=2)
        draw.line((px, py - 14, px, py + 14), fill=(255, 59, 48), width=2)
