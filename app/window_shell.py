"""Desktop window shell launcher using native Edge/Chrome App Mode or default browser."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import webbrowser
from pathlib import Path

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


def _find_edge() -> str:
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        shutil.which("msedge") or "",
    ]
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return ""


def _find_chrome() -> str:
    candidates = [
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.join(os.environ.get("LOCALAPPDATA", ""), r"Google\Chrome\Application\chrome.exe"),
        shutil.which("chrome") or "",
    ]
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return ""


def open_desktop_window(url: str) -> subprocess.Popen[bytes] | None:
    """Open the desktop GUI as a standalone frameless app window without address/tab bar."""
    base_cache = os.environ.get("LOCALAPPDATA", "").strip() or tempfile.gettempdir()
    profile_dir = Path(base_cache) / "QwenGlassesHub" / "window_profile"
    profile_dir.mkdir(parents=True, exist_ok=True)

    edge = _find_edge()
    if edge:
        try:
            return subprocess.Popen(
                [
                    edge,
                    f"--app={url}",
                    f"--user-data-dir={profile_dir}",
                    "--window-size=1320,860",
                    "--no-first-run",
                    "--no-default-browser-check",
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass

    chrome = _find_chrome()
    if chrome:
        try:
            return subprocess.Popen(
                [
                    chrome,
                    f"--app={url}",
                    f"--user-data-dir={profile_dir}",
                    "--window-size=1320,860",
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass

    webbrowser.open(url)
    return None
