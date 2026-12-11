"""Application configuration model, atomic persistence, and shareable export."""

from __future__ import annotations

import copy
import json
import os
import secrets
import threading
from pathlib import Path
from typing import Any

from app.paths import get_app_root, get_config_path, get_default_workdir, get_qq_dir


def generate_token(length: int = 32) -> str:
    """Generate a URL-safe API token."""
    raw = secrets.token_urlsafe(length)
    return raw[:length]


def default_engines() -> list[dict[str, Any]]:
    """Return the 5 built-in CLI engine presets with consumer-friendly names and download URLs."""
    return [
        {
            "id": "workbuddy",
            "name": "腾讯 WorkBuddy",
            "category": "china_direct",
            "builtin": True,
            "enabled": False,
            "custom_path": "",
            "command_template": "",
            "extra_args": "",
            "model": "",
            "approval_mode": "yolo",
            "timeout_seconds": 600,
            "env_vars": {},
            "install_hint": "npm install -g @tencent-ai/codebuddy-code",
            "download_url": "https://www.codebuddy.ai/",
            "docs_url": "https://www.codebuddy.ai/",
            "description": "国内直连，腾讯官方独立 CLI（支持微信扫码）",
        },
        {
            "id": "doubao",
            "name": "字节 豆包 CLI",
            "category": "china_direct",
            "builtin": True,
            "enabled": False,
            "custom_path": "",
            "command_template": "",
            "extra_args": "",
            "model": "",
            "approval_mode": "auto",
            "timeout_seconds": 600,
            "env_vars": {},
            "install_hint": "npm install -g @bytedance/doubao-cli --foreground-scripts",
            "download_url": "https://www.doubao.com/",
            "docs_url": "https://www.doubao.com/",
            "description": "国内直连，字节官方独立 CLI（桌面聊天客户端暂不自带 CLI）",
        },
        {
            "id": "qwen",
            "name": "阿里 Qwen Code",
            "category": "china_direct",
            "builtin": True,
            "enabled": False,
            "custom_path": "",
            "command_template": "",
            "extra_args": "",
            "model": "",
            "approval_mode": "yolo",
            "timeout_seconds": 600,
            "env_vars": {
                "OPENAI_BASE_URL": "https://dashscope.aliyuncs.com/compatible-mode/v1",
                "OPENAI_API_KEY": "",
                "OPENAI_MODEL": "qwen3-coder-plus",
            },
            "install_hint": "irm 'https://qwen-code-assets.oss-cn-hangzhou.aliyuncs.com/installation/install-qwen-standalone.ps1' | iex",
            "download_url": "https://qwenlm.github.io/qwen-code-docs/",
            "docs_url": "https://qwenlm.github.io/qwen-code-docs/",
            "description": "国内直连，阿里官方独立 CLI（桌面聊天客户端暂不自带 CLI）",
        },
        {
            "id": "codex",
            "name": "OpenAI Codex",
            "category": "international",
            "builtin": True,
            "enabled": False,
            "custom_path": "",
            "command_template": "",
            "extra_args": "",
            "model": "",
            "approval_mode": "workspace-write",
            "timeout_seconds": 600,
            "env_vars": {},
            "install_hint": "npm install -g @openai/codex",
            "download_url": "https://openai.com/codex/",
            "docs_url": "https://github.com/openai/codex",
            "description": "OpenAI 官方编程助手",
        },
        {
            "id": "agy",
            "name": "Antigravity",
            "category": "international",
            "builtin": True,
            "enabled": False,
            "custom_path": "",
            "command_template": "",
            "extra_args": "",
            "model": "",
            "approval_mode": "yolo",
            "timeout_seconds": 900,
            "env_vars": {},
            "install_hint": "请前往 Antigravity 官网安装客户端与 CLI",
            "download_url": "https://antigravity.google/",
            "docs_url": "https://antigravity.google/docs/cli/reference.md",
            "description": "Google Antigravity 智能编程助手",
        },
    ]


def default_notifiers() -> dict[str, Any]:
    """Return default notification strategy and channel configs."""
    return {
        "policy": {
            "notify_on": "all",  # all | success | failure
            "max_summary_chars": 1500,
            "include_instruction": True,
            "include_workdir": False,
        },
        "glasses_reserved": {
            "enabled": False,
            "name": "千问眼镜官方通知接口（预留位）",
            "callback_url": "",
            "app_key": "",
            "device_id": "",
            "headers_json": "{}",
            "body_template": '{"device_id":"{{device_id}}","title":"{{title}}","content":"{{summary}}","status":"{{status}}","task_id":"{{task_id}}"}',
            "reserved_note": "千问 G1 Pro 眼镜目前尚未开放主动消息推送接口。当前已预留插件位；待官方开放或自建眼镜推送中转后，填入回调地址并勾选即可无缝启用。",
        },
        "weixin_official": {
            "enabled": False,
            "name": "微信官方 Bot（ClawBot 扫码）",
        },
        "qq": {
            "enabled": False,
            "name": "QQ 推送通知（非官方协议客户端）",
        },
        "wecom": {
            "enabled": False,
            "name": "企业微信群机器人",
            "webhook_url": "",
        },
        "pushplus": {
            "enabled": False,
            "name": "PushPlus（个人微信推送）",
            "token": "",
            "topic": "",
            "template": "markdown",
        },
        "serverchan": {
            "enabled": False,
            "name": "Server酱（个人微信推送）",
            "sendkey": "",
        },
        "wxpusher": {
            "enabled": False,
            "name": "WxPusher（微信推送）",
            "app_token": "",
            "uids": "",
        },
        "dingtalk": {
            "enabled": False,
            "name": "钉钉群机器人",
            "webhook_url": "",
            "secret": "",
        },
        "feishu": {
            "enabled": False,
            "name": "飞书群机器人",
            "webhook_url": "",
            "secret": "",
        },
        "custom_webhook": {
            "enabled": False,
            "name": "通用自定义 Webhook（个人微信 Bot / Bark / n8n 等）",
            "url": "",
            "method": "POST",
            "headers_json": '{"Content-Type": "application/json"}',
            "body_template": '{"title": {{title_json}}, "status": {{status_json}}, "instruction": {{instruction_json}}, "summary": {{summary_json}}, "engines": {{engines_json}}, "task_id": {{task_id_json}}}',
        },
        "windows_toast": {
            "enabled": True,
            "name": "Windows 桌面弹窗 / 托盘提醒",
        },
    }


def default_qq_config() -> dict[str, Any]:
    """Return default built-in QQ client & target selection config."""
    return {
        "mode": "napcat_managed",  # napcat_managed | lagrange_managed | onebot_external
        "qqnt_path": "",
        "runtime_dir": str(get_qq_dir() / "napcat"),
        "lagrange_dir": str(get_qq_dir() / "lagrange"),
        "webui_port": 6099,
        "webui_token": generate_token(16),
        "onebot_host": "127.0.0.1",
        "onebot_port": 3000,
        "onebot_token": generate_token(24),
        "auto_start_qq": False,
        "notify_self": True,
        "target_users": [],   # [{"user_id": "12345", "name": "昵称/备注"}]
        "target_groups": [],  # [{"group_id": "98765", "name": "群名"}]
    }


def default_weixin_bot_config() -> dict[str, Any]:
    """Return default official Tencent WeChat iLink Bot configuration."""
    return {
        "base_url": "https://ilinkai.weixin.qq.com",
        "bot_token": "",
        "ilink_bot_id": "",
        "ilink_user_id": "",
        "peer_user_id": "",
        "context_token": "",
        "get_updates_buf": "",
        "auto_start": True,
    }


def default_config() -> dict[str, Any]:
    """Build complete default application configuration."""
    return {
        "version": 1,
        "server": {
            "gateway_host": "127.0.0.1",
            "gateway_port": 18765,
            "ui_port": 18766,
            "auth_enabled": True,
            "api_token": generate_token(32),
            "public_base_url": "",
            "cloudflare_tunnel_token": "",
            "ack_template": "已收到任务：{instruction_short}，正在调用 {engines} 处理，完成后将通过通知回传结果。",
        },
        "routing": {
            "default_workdir": str(get_default_workdir()),
            "strict_keyword_mode": False,
            "multi_engine_mode": "parallel",  # parallel | sequential
            "rules": [
                {
                    "id": "rule_code_review",
                    "name": "检查项目代码",
                    "enabled": True,
                    "match_type": "prefix",
                    "keywords": "帮我检查代码,检查代码,看下项目问题",
                    "strip_keyword": False,
                    "workdir": "",
                    "prompt_template": "请帮我检查当前项目代码里的潜在问题，并给出简洁中文总结：\n{instruction}",
                    "engine_ids": [],
                },
                {
                    "id": "rule_quick_note",
                    "name": "整理工作资料",
                    "enabled": True,
                    "match_type": "contains",
                    "keywords": "整理文档,总结项目,整理资料",
                    "strip_keyword": False,
                    "workdir": "",
                    "prompt_template": "请在当前工作文件夹完成以下任务，并给出简洁清晰的中文总结：\n{instruction}",
                    "engine_ids": [],
                },
            ],
        },
        "engines": default_engines(),
        "glasses": {
            "connected": False,
            "last_connected_at": 0.0,
            "last_source": "",
            "last_phrase": "",
            "last_configured_url": "",
            "wake_name": "电脑助手",
            "trigger_aliases": "使用电脑,发给电脑",
        },
        "qq": default_qq_config(),
        "weixin_bot": default_weixin_bot_config(),
        "notifiers": default_notifiers(),
        "ui": {
            "minimize_to_tray": True,
            "auto_start": False,
            "theme": "light",
            "auto_open_window": True,
        },
    }


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge override into base without losing new default keys."""
    result = copy.deepcopy(base)
    for key, val in (override or {}).items():
        if isinstance(val, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], val)
        else:
            result[key] = copy.deepcopy(val)
    return result


def _merge_engines(default_list: list[dict[str, Any]], saved_list: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Preserve built-in engine order & new metadata while keeping user settings and custom engines."""
    saved_by_id = {e["id"]: e for e in saved_list if isinstance(e, dict) and e.get("id")}
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for d in default_list:
        eid = d["id"]
        seen.add(eid)
        if eid in saved_by_id:
            item = deep_merge(d, saved_by_id[eid])
            item["builtin"] = True
            item["name"] = d.get("name", item.get("name", ""))
            item["download_url"] = d.get("download_url", "")
            item["docs_url"] = d.get("docs_url", "")
            item["install_hint"] = d.get("install_hint", "")
            item["description"] = d.get("description", "")
            merged.append(item)
        else:
            merged.append(copy.deepcopy(d))
    for s in saved_list:
        if not isinstance(s, dict) or not s.get("id"):
            continue
        eid = s["id"]
        if eid in seen:
            continue
        item = {
            "id": eid,
            "name": s.get("name", eid),
            "category": "custom",
            "builtin": False,
            "enabled": bool(s.get("enabled", False)),
            "custom_path": str(s.get("custom_path", "")),
            "command_template": str(s.get("command_template", "{prompt}")),
            "extra_args": str(s.get("extra_args", "")),
            "model": str(s.get("model", "")),
            "approval_mode": str(s.get("approval_mode", "auto")),
            "timeout_seconds": int(s.get("timeout_seconds", 600)),
            "env_vars": dict(s.get("env_vars", {})),
            "install_hint": str(s.get("install_hint", "自定义命令行工具")),
            "docs_url": str(s.get("docs_url", "")),
            "description": str(s.get("description", "用户自定义 CLI 处理引擎")),
        }
        merged.append(item)
    return merged


class ConfigManager:
    """Thread-safe configuration manager with atomic JSON persistence."""

    def __init__(self, config_path: Path | None = None) -> None:
        self.path = config_path or get_config_path()
        self._lock = threading.RLock()
        self._data: dict[str, Any] = self._load_or_create()

    def _load_or_create(self) -> dict[str, Any]:
        base = default_config()
        if not self.path.exists():
            self._atomic_write(base)
            return base
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("Invalid config format")
        except Exception:
            self._atomic_write(base)
            return base
        merged = deep_merge(base, raw)
        merged["engines"] = _merge_engines(base["engines"], raw.get("engines", []))
        if not merged["server"].get("api_token"):
            merged["server"]["api_token"] = generate_token(32)
        if not merged["qq"].get("onebot_token"):
            merged["qq"]["onebot_token"] = generate_token(24)
        if not merged["qq"].get("webui_token"):
            merged["qq"]["webui_token"] = generate_token(16)
        self._atomic_write(merged)
        return merged

    def _atomic_write(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def get(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._data)

    def update(self, updater: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            new_data = deep_merge(self._data, updater)
            if "engines" in updater and isinstance(updater["engines"], list):
                new_data["engines"] = _merge_engines(default_engines(), updater["engines"])
            self._data = new_data
            self._atomic_write(self._data)
            return copy.deepcopy(self._data)

    def replace_all(self, new_config: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            base = default_config()
            merged = deep_merge(base, new_config)
            merged["engines"] = _merge_engines(base["engines"], new_config.get("engines", []))
            if not merged["server"].get("api_token"):
                merged["server"]["api_token"] = self._data["server"]["api_token"]
            self._data = merged
            self._atomic_write(self._data)
            return copy.deepcopy(self._data)

    def export_shareable_template(self) -> dict[str, Any]:
        """Export configuration with all secrets and personal machine paths scrubbed."""
        cfg = self.get()
        cfg["server"]["api_token"] = ""
        cfg["server"]["public_base_url"] = ""
        cfg["server"]["cloudflare_tunnel_token"] = ""
        cfg["routing"]["default_workdir"] = ""
        for r in cfg["routing"].get("rules", []):
            r["workdir"] = ""
        for e in cfg["engines"]:
            e["enabled"] = False
            e["custom_path"] = ""
            env = dict(e.get("env_vars") or {})
            for k in list(env.keys()):
                if any(s in k.upper() for s in ("KEY", "TOKEN", "SECRET", "PASS")):
                    env[k] = ""
            e["env_vars"] = env
        cfg["qq"]["qqnt_path"] = ""
        cfg["qq"]["runtime_dir"] = ""
        cfg["qq"]["lagrange_dir"] = ""
        cfg["qq"]["webui_token"] = ""
        cfg["qq"]["onebot_token"] = ""
        cfg["qq"]["target_users"] = []
        cfg["qq"]["target_groups"] = []
        cfg["weixin_bot"] = default_weixin_bot_config()
        notifiers = cfg["notifiers"]
        if "weixin_official" in notifiers:
            notifiers["weixin_official"]["enabled"] = False
        notifiers["glasses_reserved"]["enabled"] = False
        notifiers["glasses_reserved"]["callback_url"] = ""
        notifiers["glasses_reserved"]["app_key"] = ""
        notifiers["glasses_reserved"]["device_id"] = ""
        notifiers["qq"]["enabled"] = False
        notifiers["wecom"]["enabled"] = False
        notifiers["wecom"]["webhook_url"] = ""
        notifiers["pushplus"]["enabled"] = False
        notifiers["pushplus"]["token"] = ""
        notifiers["serverchan"]["enabled"] = False
        notifiers["serverchan"]["sendkey"] = ""
        notifiers["wxpusher"]["enabled"] = False
        notifiers["wxpusher"]["app_token"] = ""
        notifiers["wxpusher"]["uids"] = ""
        notifiers["dingtalk"]["enabled"] = False
        notifiers["dingtalk"]["webhook_url"] = ""
        notifiers["dingtalk"]["secret"] = ""
        notifiers["feishu"]["enabled"] = False
        notifiers["feishu"]["webhook_url"] = ""
        notifiers["feishu"]["secret"] = ""
        notifiers["custom_webhook"]["enabled"] = False
        notifiers["custom_webhook"]["url"] = ""
        cfg["ui"]["auto_start"] = False
        cfg["glasses"] = {
            "connected": False,
            "last_connected_at": 0.0,
            "last_source": "",
            "last_phrase": "",
            "last_configured_url": "",
            "wake_name": cfg.get("glasses", {}).get("wake_name", "电脑助手"),
            "trigger_aliases": cfg.get("glasses", {}).get("trigger_aliases", "使用电脑,发给电脑"),
        }
        return cfg
