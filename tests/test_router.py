"""Tests for keyword routing, prefix stripping, strict mode, and installed filtering."""

from __future__ import annotations

import time
from app.cli_detector import DetectionResult
from app.config import default_config
from app.router import route_instruction


def _dets(installed_ids: set[str]) -> dict[str, DetectionResult]:
    out = {}
    for eid in ("agy", "codex", "workbuddy", "doubao", "qwen"):
        out[eid] = DetectionResult(
            engine_id=eid,
            installed=eid in installed_ids,
            resolved_path=f"C:/bin/{eid}.exe" if eid in installed_ids else "",
            version="1.0.0" if eid in installed_ids else "",
            source="test",
            checked_at=time.time(),
        )
    return out


def test_prefix_rule_and_strip_keyword() -> None:
    cfg = default_config()
    for e in cfg["engines"]:
        if e["id"] == "workbuddy":
            e["enabled"] = True
    cfg["routing"]["rules"] = [
        {
            "id": "r1",
            "name": "代码审查",
            "enabled": True,
            "match_type": "prefix",
            "keywords": "检查代码,排查问题",
            "strip_keyword": True,
            "workdir": "E:/proj",
            "prompt_template": "请审查：{instruction}",
            "engine_ids": [],
        }
    ]
    decision = route_instruction("检查代码：登录接口报错", cfg, _dets({"workbuddy"}))
    assert decision.matched is True
    assert decision.blocked is False
    assert decision.matched_keyword == "检查代码"
    assert decision.workdir == "E:/proj"
    assert decision.rendered_prompt == "请审查：登录接口报错"
    assert [e["id"] for e in decision.selected_engines] == ["workbuddy"]


def test_strict_mode_blocks_unmatched() -> None:
    cfg = default_config()
    cfg["routing"]["strict_keyword_mode"] = True
    for e in cfg["engines"]:
        if e["id"] == "qwen":
            e["enabled"] = True
    decision = route_instruction("随便聊聊天今天天气", cfg, _dets({"qwen"}))
    assert decision.matched is False
    assert decision.blocked is True
    assert "严格关键词模式" in decision.block_reason


def test_uninstalled_rule_engine_filtered_out() -> None:
    cfg = default_config()
    cfg["routing"]["rules"] = [
        {
            "id": "r2",
            "name": "指定引擎",
            "enabled": True,
            "match_type": "contains",
            "keywords": "重构",
            "strip_keyword": False,
            "workdir": "",
            "prompt_template": "{instruction}",
            "engine_ids": ["codex", "qwen"],
        }
    ]
    decision = route_instruction("重构模块A", cfg, _dets({"qwen"}))
    assert [e["id"] for e in decision.selected_engines] == ["qwen"]
