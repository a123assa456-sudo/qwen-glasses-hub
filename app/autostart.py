"""Windows Registry Run-key management for auto-start on boot."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from app import APP_NAME
from app.paths import is_frozen

if os.name == "nt":
    import winreg
else:  # pragma: no cover
    winreg = None

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _build_launch_command() -> str:
    if is_frozen():
        return f'"{Path(sys.executable).resolve()}" --no-window'
    root = Path(__file__).resolve().parent.parent
    python_exe = Path(sys.executable).resolve()
    pythonw = python_exe.with_name("pythonw.exe")
    runner = pythonw if pythonw.is_file() else python_exe
    return f'"{runner}" -m app.main --no-window --cwd "{root}"'


def is_autostart_enabled() -> bool:
    if winreg is None:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, APP_NAME)
            return bool(val)
    except OSError:
        return False


def set_autostart(enabled: bool) -> bool:
    if winreg is None:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, _build_launch_command())
            else:
                try:
                    winreg.DeleteValue(key, APP_NAME)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        return False
