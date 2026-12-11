"""Tests for local CLI detection and strict uninstalled gating."""

from __future__ import annotations

import sys
from pathlib import Path

from app.cli_detector import detect_all_engines, detect_single_engine
from app.config import ConfigManager
from app.database import Database
from app.notifiers.manager import NotificationManager
from app.qq_bridge import QQClientManager
from app.task_manager import TaskManager


def test_detect_missing_and_valid_custom_cli(tmp_path: Path) -> None:
    missing_engine = {
        "id": "nonexistent_tool",
        "name": "Missing",
        "custom_path": str(tmp_path / "does_not_exist.exe"),
    }
    res_missing = detect_single_engine(missing_engine, search_paths=[])
    assert res_missing.installed is False
    assert res_missing.resolved_path == ""

    valid_engine = {
        "id": "custom_py",
        "name": "Python Mock",
        "custom_path": sys.executable,
    }
    res_valid = detect_single_engine(valid_engine, search_paths=[])
    assert res_valid.installed is True
    assert Path(res_valid.resolved_path).exists()
    assert "Python" in res_valid.version or res_valid.version != ""


def test_uninstalled_engine_is_auto_disabled(tmp_path: Path) -> None:
    cfg_mgr = ConfigManager(tmp_path / "config.json")
    cfg = cfg_mgr.get()
    engines = cfg["engines"]
    # Force-enable an engine with an invalid custom path
    for e in engines:
        if e["id"] == "codex":
            e["enabled"] = True
            e["custom_path"] = str(tmp_path / "missing_codex.exe")
    cfg_mgr.update({"engines": engines})

    db = Database(tmp_path / "hub.db")
    qq = QQClientManager(cfg_mgr)
    nm = NotificationManager(cfg_mgr, qq)
    tm = TaskManager(cfg_mgr, db, nm)

    dets = tm.refresh_detections_sync()
    assert dets["codex"].installed is False

    refreshed_codex = next(e for e in cfg_mgr.get()["engines"] if e["id"] == "codex")
    assert refreshed_codex["enabled"] is False


def test_detect_all_engines_returns_every_engine(tmp_path: Path) -> None:
    cfg_mgr = ConfigManager(tmp_path / "config.json")
    engines = cfg_mgr.get()["engines"]
    dets = detect_all_engines(engines)
    assert set(dets.keys()) == {e["id"] for e in engines}


def test_skips_extensionless_posix_script_and_hits_cmd(tmp_path: Path, monkeypatch) -> None:
    from app.cli_detector import get_last_detection_logs

    monkeypatch.setattr("app.cli_detector._glob_special_candidates", lambda _eid: [])
    # Simulate npm folder containing extensionless 'codex' + valid 'codex.cmd'
    (tmp_path / "codex").write_text("#!/bin/sh\necho posix\n", encoding="utf-8")
    (tmp_path / "codex.cmd").write_text("@echo off\r\necho codex-cli 9.9.9\r\n", encoding="utf-8")

    logs: list[str] = []
    res = detect_single_engine(
        {"id": "codex", "name": "OpenAI Codex", "custom_path": ""},
        search_paths=[str(tmp_path)],
        logs_out=logs,
    )
    assert res.installed is True
    assert res.resolved_path.lower().endswith("codex.cmd")
    assert "9.9.9" in res.version
    assert len(logs) >= 1

    # Also verify get_last_detection_logs is populated after detect_all_engines
    detect_all_engines([{"id": "codex", "name": "OpenAI Codex", "custom_path": str(tmp_path / "codex.cmd")}])
    assert any("codex" in line for line in get_last_detection_logs())


def test_read_npmrc_prefixes(tmp_path: Path, monkeypatch) -> None:
    from app.cli_detector import _read_npmrc_prefixes

    npm_prefix = tmp_path / "custom_npm"
    npm_prefix.mkdir()
    (tmp_path / ".npmrc").write_text(f'prefix="{npm_prefix}"\n', encoding="utf-8")
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    prefixes = _read_npmrc_prefixes()
    assert str(npm_prefix) in prefixes
