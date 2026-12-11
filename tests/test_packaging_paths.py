"""Tests for installer-mode path resolution, cloudflared lookup, and high-DPI icons."""

from __future__ import annotations

import struct
import sys
from pathlib import Path

from app import paths
from app.icon_gen import ensure_app_ico, generate_ico_bytes
from app.tunnel import TunnelManager


def test_source_mode_paths(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.delenv("QWEN_HUB_DATA_DIR", raising=False)
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    assert paths.is_installed_mode() is False
    assert paths.get_default_workdir() == paths.get_app_root() / "workspace"


def test_frozen_portable_vs_installed_mode(monkeypatch, tmp_path: Path) -> None:
    app_dir = tmp_path / "AppRoot"
    app_dir.mkdir()
    fake_exe = app_dir / "QwenGlassesHub.exe"
    fake_exe.write_bytes(b"")
    local_app = tmp_path / "LocalAppData"

    monkeypatch.delenv("QWEN_HUB_DATA_DIR", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(local_app))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_exe), raising=False)

    # Writable frozen folder without marker -> portable mode
    assert paths.is_installed_mode() is False
    assert paths.get_data_dir() == app_dir / "data"
    assert paths.get_default_workdir() == app_dir / "workspace"

    # With .installed marker -> installed mode
    (app_dir / paths.INSTALLED_MARKER).write_text("installed=1\n", encoding="utf-8")
    assert paths.is_installed_mode() is True
    assert paths.get_data_dir() == local_app / "QwenGlassesHub" / "data"
    assert paths.get_default_workdir() == Path.home() / "QwenGlassesWorkspace"

    # portable.flag overrides .installed marker
    (app_dir / paths.PORTABLE_MARKER).write_text("portable=1\n", encoding="utf-8")
    assert paths.is_installed_mode() is False
    assert paths.get_data_dir() == app_dir / "data"

    # QWEN_HUB_DATA_DIR overrides everything
    custom_data = tmp_path / "CustomData"
    monkeypatch.setenv("QWEN_HUB_DATA_DIR", str(custom_data))
    assert paths.get_data_dir() == custom_data.resolve()


def test_find_cloudflared_prefers_user_then_bundled(monkeypatch, tmp_path: Path) -> None:
    user_bin = tmp_path / "user_bin"
    bundled_bin = tmp_path / "bundled_bin"
    user_bin.mkdir()
    bundled_bin.mkdir()

    monkeypatch.setattr("app.tunnel.get_bin_dir", lambda: user_bin)
    monkeypatch.setattr("app.tunnel.get_bundled_bin_dir", lambda: bundled_bin)
    monkeypatch.setattr("app.tunnel.shutil.which", lambda _name: "")

    tm = TunnelManager()
    assert tm.find_cloudflared() == ""

    bundled_exe = bundled_bin / "cloudflared.exe"
    bundled_exe.write_bytes(b"bundled")
    assert tm.find_cloudflared() == str(bundled_exe)

    user_exe = user_bin / "cloudflared.exe"
    user_exe.write_bytes(b"user")
    assert tm.find_cloudflared() == str(user_exe)


def test_generate_ico_has_multi_dpi_entries(tmp_path: Path) -> None:
    ico_bytes = generate_ico_bytes()
    reserved, img_type, count = struct.unpack("<HHH", ico_bytes[:6])
    assert reserved == 0
    assert img_type == 1
    assert count == 7

    # Last entry should represent 256x256 (stored as width=0, height=0 in ICO header)
    last_entry = ico_bytes[6 + (count - 1) * 16 : 6 + count * 16]
    w, h = struct.unpack("<BB", last_entry[:2])
    assert (w, h) == (0, 0)

    ico_path = tmp_path / "app.ico"
    ensure_app_ico(ico_path, overwrite=True)
    assert ico_path.is_file()
    assert ico_path.read_bytes() == ico_bytes
