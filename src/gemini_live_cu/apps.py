"""Launch macOS apps and URLs and list running apps via system commands."""

from __future__ import annotations

import re
import subprocess
import threading
from urllib.parse import urlsplit

_COMMAND_TIMEOUT_SEC = 10.0


def run(*argv: str) -> str:
    """Run a command and return its output. Raises RuntimeError if it fails."""
    result = subprocess.run(argv, capture_output=True, text=True, timeout=_COMMAND_TIMEOUT_SEC)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or f"{argv[0]} exited with {result.returncode}")
    return result.stdout


def play_sound(name: str) -> None:
    """Play a built-in macOS alert sound (e.g. "Tink") without waiting for it."""
    argv = ["afplay", f"/System/Library/Sounds/{name}.aiff"]
    threading.Thread(target=subprocess.run, args=(argv,), daemon=True).start()


def open_app(app_name: str) -> None:
    """Launch an installed app by name, or bring it to the front if already running."""
    name = app_name.strip()
    if not name or "/" in name:
        raise ValueError("app_name must be an app name such as 'Safari', not a path.")
    run("open", "-a", name)


def normalize_url(url: str) -> str:
    """Return an http(s) URL, defaulting to https. Other schemes can launch files or apps."""
    url = url.strip()
    if "://" not in url:
        url = f"https://{url}"
    parts = urlsplit(url)
    if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
        raise ValueError("Only http and https web addresses can be opened.")
    return url


def open_url(url: str) -> str:
    """Open a web address in the default browser and return the URL used."""
    normalized = normalize_url(url)
    run("open", normalized)
    return normalized


def list_open_apps() -> list[str]:
    """Return the names of running apps that appear in the Dock, frontmost first."""
    names = re.findall(r'-"([^"]*)"', run("lsappinfo", "visibleProcessList"))
    # lsappinfo prints spaces as underscores; some names carry a left-to-right mark.
    return [name.replace("_", " ").strip("\u200e ") for name in names]
