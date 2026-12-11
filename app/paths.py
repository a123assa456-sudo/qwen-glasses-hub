"""Path resolution for both source runs and PyInstaller frozen bundles."""

from __future__ import annotations

import os
import sys
from pathlib import Path

INSTALLED_MARKER = ".installed"
PORTABLE_MARKER = "portable.flag"


def is_frozen() -> bool:
    """Return True when running from a PyInstaller bundle."""
    return bool(getattr(sys, "frozen", False))


def is_installed_mode() -> bool:
    """Return True when running as an installed desktop app (not source or portable)."""
    if not is_frozen():
        return False
    app_root = get_app_root()
    if (app_root / PORTABLE_MARKER).is_file():
        return False
    if (app_root / INSTALLED_MARKER).is_file():
        return True

    # Fallback: treat Program Files or non-writable installation dirs as installed mode
    pf_roots = [
        os.environ.get("ProgramFiles", ""),
        os.environ.get("ProgramFiles(x86)", ""),
        os.environ.get("ProgramW6432", ""),
    ]
    resolved_root = str(app_root.resolve()).lower()
    for pf in pf_roots:
        pf_clean = pf.strip().lower()
        if pf_clean and resolved_root.startswith(pf_clean):
            return True

    probe = app_root / ".write_probe"
    try:
        probe.write_text("", encoding="utf-8")
        probe.unlink()
        return False
    except OSError:
        return True


def get_bundle_dir() -> Path:
    """Return directory containing bundled read-only assets (e.g. static/)."""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def get_app_root() -> Path:
    """Return portable application root directory."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def get_static_dir() -> Path:
    """Return path to frontend static assets."""
    bundle_dir = get_bundle_dir()
    candidate = bundle_dir / "app" / "static"
    if candidate.exists():
        return candidate
    candidate2 = bundle_dir / "static"
    if candidate2.exists():
        return candidate2
    return Path(__file__).resolve().parent / "static"


def get_data_dir() -> Path:
    """Return writable data directory (per-user AppData when installed, portable otherwise)."""
    override = os.environ.get("QWEN_HUB_DATA_DIR", "").strip()
    if override:
        path = Path(override).expanduser().resolve()
    elif is_installed_mode():
        local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
        base = Path(local_app_data) if local_app_data else (Path.home() / "AppData" / "Local")
        path = base / "QwenGlassesHub" / "data"
    else:
        path = get_app_root() / "data"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_default_workdir() -> Path:
    """Return default CLI task workspace directory."""
    if is_installed_mode():
        return Path.home() / "QwenGlassesWorkspace"
    return get_app_root() / "workspace"


def get_bundled_bin_dir() -> Path:
    """Return read-only bundled helper binary directory next to the executable."""
    return get_app_root() / "bin"


def get_config_path() -> Path:
    """Return path to config.json."""
    override = os.environ.get("QWEN_HUB_CONFIG_PATH", "").strip()
    if override:
        p = Path(override).expanduser().resolve()
        p.parent.mkdir(parents=True, exist_ok=True)
        return p
    return get_data_dir() / "config.json"


def get_db_path() -> Path:
    """Return path to SQLite database file."""
    override = os.environ.get("QWEN_HUB_DB_PATH", "").strip()
    if override:
        p = Path(override).expanduser().resolve()
        p.parent.mkdir(parents=True, exist_ok=True)
        return p
    return get_data_dir() / "hub.db"


def get_bin_dir() -> Path:
    """Return directory for helper binaries such as cloudflared.exe."""
    p = get_data_dir() / "bin"
    p.mkdir(parents=True, exist_ok=True)
    return p


def get_qq_dir() -> Path:
    """Return directory for managed QQ runtime files."""
    p = get_data_dir() / "qq"
    p.mkdir(parents=True, exist_ok=True)
    return p


def get_logs_dir() -> Path:
    """Return directory for runtime logs."""
    p = get_data_dir() / "logs"
    p.mkdir(parents=True, exist_ok=True)
    return p


def get_artifacts_dir() -> Path:
    """Return directory for archived task input/output attachments."""
    p = get_data_dir() / "artifacts"
    p.mkdir(parents=True, exist_ok=True)
    return p
