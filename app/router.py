"""Keyword router for incoming glasses instructions and prompt templates."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from app.cli_detector import DetectionResult


@dataclass
class RouteDecision:
    matched: bool
    blocked: bool
    block_reason: str
    rule_id: str
    rule_name: str
    matched_keyword: str
    rendered_prompt: str
    workdir: str
    selected_engines: list[dict[str, Any]] = field(default_factory=list)


def _split_keywords(raw: str) -> list[str]:
    return [k.strip() for k in (raw or "").replace("，", ",").split(",") if k.strip()]


def _match_rule(instruction: str, rule: dict[str, Any]) -> tuple[bool, str, str]:
    """Return (matched, matched_keyword, stripped_instruction)."""
    text = instruction.strip()
    match_type = str(rule.get("match_type", "contains")).lower()
    keywords = _split_keywords(str(rule.get("keywords", "")))
    if not keywords:
        return False, "", text

    if match_type == "regex":
        for kw in keywords:
            try:
                m = re.search(kw, text, flags=re.IGNORECASE)
                if m:
                    stripped = text
                    if rule.get("strip_keyword", False):
                        stripped = (text[: m.start()] + text[m.end() :]).strip(" ：:，,")
                    return True, m.group(0), stripped or text
            except re.error:
                continue
        return False, "", text

    lowered = text.lower()
    if match_type == "prefix":
        for kw in keywords:
            if lowered.startswith(kw.lower()):
                stripped = text[len(kw) :].strip(" ：:，,") if rule.get("strip_keyword", False) else text
                return True, kw, stripped or text
        return False, "", text

    # Default: contains
    for kw in keywords:
        idx = lowered.find(kw.lower())
        if idx != -1:
            if rule.get("strip_keyword", False):
                stripped = (text[:idx] + text[idx + len(kw) :]).strip(" ：:，,")
            else:
                stripped = text
            return True, kw, stripped or text
    return False, "", text


def route_instruction(
    instruction: str,
    cfg: dict[str, Any],
    detections: dict[str, DetectionResult],
    explicit_keyword: str = "",
    explicit_workdir: str = "",
    explicit_engine_ids: list[str] | None = None,
) -> RouteDecision:
    """Route a glasses instruction against rules and currently installed/enabled engines."""
    routing_cfg = cfg.get("routing", {})
    default_workdir = str(routing_cfg.get("default_workdir", "")).strip() or "."
    strict_mode = bool(routing_cfg.get("strict_keyword_mode", False))

    engines_cfg = cfg.get("engines", [])
    installed_engines = [
        e for e in engines_cfg if detections.get(e["id"]) and detections[e["id"]].installed
    ]
    installed_map = {e["id"]: e for e in installed_engines}

    probe_text = f"{explicit_keyword} {instruction}".strip() if explicit_keyword else instruction.strip()
    matched_rule: dict[str, Any] | None = None
    matched_kw = ""
    effective_instruction = instruction.strip()

    for rule in routing_cfg.get("rules", []):
        if not rule.get("enabled", True):
            continue
        ok, kw, stripped = _match_rule(probe_text, rule)
        if ok:
            matched_rule = rule
            matched_kw = kw
            if explicit_keyword and not rule.get("strip_keyword", False):
                effective_instruction = instruction.strip()
            else:
                effective_instruction = stripped
            break

    if strict_mode and matched_rule is None:
        return RouteDecision(
            matched=False,
            blocked=True,
            block_reason="已开启严格关键词模式，当前指令未命中任何启用规则，已忽略执行以防误唤醒。",
            rule_id="",
            rule_name="",
            matched_keyword="",
            rendered_prompt=instruction.strip(),
            workdir=default_workdir,
            selected_engines=[],
        )

    # Determine target workdir
    workdir = explicit_workdir.strip() if explicit_workdir else ""
    if not workdir and matched_rule:
        workdir = str(matched_rule.get("workdir", "")).strip()
    if not workdir:
        workdir = default_workdir

    # Determine prompt
    tpl = str(matched_rule.get("prompt_template", "{instruction}") if matched_rule else "{instruction}").strip()
    if not tpl:
        tpl = "{instruction}"
    rendered_prompt = tpl.replace("{instruction}", effective_instruction).replace("{keyword}", matched_kw)

    # Determine target engines (must be installed!)
    if explicit_engine_ids:
        selected = [installed_map[eid] for eid in explicit_engine_ids if eid in installed_map]
    elif matched_rule and matched_rule.get("engine_ids"):
        rule_eids = [str(x) for x in matched_rule["engine_ids"]]
        selected = [installed_map[eid] for eid in rule_eids if eid in installed_map]
    else:
        selected = [e for e in installed_engines if e.get("enabled", False)]

    return RouteDecision(
        matched=matched_rule is not None,
        blocked=False,
        block_reason="",
        rule_id=str(matched_rule.get("id", "")) if matched_rule else "",
        rule_name=str(matched_rule.get("name", "")) if matched_rule else "",
        matched_keyword=matched_kw,
        rendered_prompt=rendered_prompt,
        workdir=workdir,
        selected_engines=selected,
    )
