"""DingTalk, Feishu, and generic custom Webhook notifiers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import urllib.parse
from typing import Any

from app.notifiers.base import (
    BaseNotifier,
    NotificationMessage,
    NotifyResult,
    format_markdown_body,
    format_plain_text,
    http_post_json,
)


def sign_dingtalk(secret: str, timestamp_ms: int | None = None) -> tuple[str, str]:
    ts = str(timestamp_ms if timestamp_ms is not None else int(time.time() * 1000))
    string_to_sign = f"{ts}\n{secret}".encode("utf-8")
    digest = hmac.new(secret.encode("utf-8"), string_to_sign, digestmod=hashlib.sha256).digest()
    sig = urllib.parse.quote_plus(base64.b64encode(digest).decode("utf-8"))
    return ts, sig


def sign_feishu(secret: str, timestamp_s: int | None = None) -> tuple[str, str]:
    ts = str(timestamp_s if timestamp_s is not None else int(time.time()))
    string_to_sign = f"{ts}\n{secret}".encode("utf-8")
    digest = hmac.new(string_to_sign, b"", digestmod=hashlib.sha256).digest()
    sig = base64.b64encode(digest).decode("utf-8")
    return ts, sig


class DingTalkNotifier(BaseNotifier):
    channel_id = "dingtalk"
    channel_name = "钉钉群机器人"

    async def send(self, message: NotificationMessage, channel_cfg: dict[str, Any]) -> NotifyResult:
        url = str(channel_cfg.get("webhook_url", "")).strip()
        if not url:
            return NotifyResult(self.channel_id, self.channel_name, False, "未填写钉钉 Webhook URL")
        secret = str(channel_cfg.get("secret", "")).strip()
        if secret:
            ts, sig = sign_dingtalk(secret)
            sep = "&" if "?" in url else "?"
            url = f"{url}{sep}timestamp={ts}&sign={sig}"
        payload = {
            "msgtype": "markdown",
            "markdown": {"title": message.title[:80], "text": format_markdown_body(message)},
        }
        code, body = await http_post_json(url, payload)
        try:
            data = json.loads(body)
            ok = code == 200 and data.get("errcode") == 0
        except Exception:
            ok = False
        return NotifyResult(self.channel_id, self.channel_name, ok, "发送成功" if ok else f"HTTP {code}: {body[:160]}")


class FeishuNotifier(BaseNotifier):
    channel_id = "feishu"
    channel_name = "飞书群机器人"

    async def send(self, message: NotificationMessage, channel_cfg: dict[str, Any]) -> NotifyResult:
        url = str(channel_cfg.get("webhook_url", "")).strip()
        if not url:
            return NotifyResult(self.channel_id, self.channel_name, False, "未填写飞书 Webhook URL")
        payload: dict[str, Any] = {
            "msg_type": "text",
            "content": {"text": format_plain_text(message)},
        }
        secret = str(channel_cfg.get("secret", "")).strip()
        if secret:
            ts, sig = sign_feishu(secret)
            payload["timestamp"] = ts
            payload["sign"] = sig
        code, body = await http_post_json(url, payload)
        try:
            data = json.loads(body)
            ok = code == 200 and (data.get("code") == 0 or data.get("StatusCode") == 0)
        except Exception:
            ok = False
        return NotifyResult(self.channel_id, self.channel_name, ok, "发送成功" if ok else f"HTTP {code}: {body[:160]}")


def render_webhook_template(template: str, message: NotificationMessage) -> str:
    """Replace template variables safely (including *_json variants)."""
    replacements = {
        "title": message.title,
        "status": message.status,
        "instruction": message.instruction,
        "summary": message.summary,
        "engines": message.engines,
        "workdir": message.workdir,
        "duration": f"{message.duration_ms / 1000:.1f}s",
        "task_id": message.task_id,
        "title_json": json.dumps(message.title, ensure_ascii=False),
        "status_json": json.dumps(message.status, ensure_ascii=False),
        "instruction_json": json.dumps(message.instruction, ensure_ascii=False),
        "summary_json": json.dumps(message.summary, ensure_ascii=False),
        "engines_json": json.dumps(message.engines, ensure_ascii=False),
        "workdir_json": json.dumps(message.workdir, ensure_ascii=False),
        "task_id_json": json.dumps(message.task_id, ensure_ascii=False),
    }
    out = template
    for k, v in replacements.items():
        out = out.replace("{{" + k + "}}", v)
    return out


class CustomWebhookNotifier(BaseNotifier):
    channel_id = "custom_webhook"
    channel_name = "通用自定义 Webhook"

    async def send(self, message: NotificationMessage, channel_cfg: dict[str, Any]) -> NotifyResult:
        url = str(channel_cfg.get("url", "")).strip()
        if not url:
            return NotifyResult(self.channel_id, self.channel_name, False, "未填写自定义 Webhook URL")
        method = str(channel_cfg.get("method", "POST")).strip().upper() or "POST"
        headers: dict[str, str] = {}
        raw_headers = str(channel_cfg.get("headers_json", "{}")).strip() or "{}"
        try:
            parsed = json.loads(raw_headers)
            if isinstance(parsed, dict):
                headers = {str(k): str(v) for k, v in parsed.items()}
        except Exception:
            pass
        tpl = str(channel_cfg.get("body_template", "")).strip()
        body_payload: Any = render_webhook_template(tpl, message) if tpl else {
            "title": message.title,
            "status": message.status,
            "instruction": message.instruction,
            "summary": message.summary,
            "engines": message.engines,
            "task_id": message.task_id,
        }
        code, body = await http_post_json(url, body_payload, headers=headers, method=method)
        ok = 200 <= code < 300
        return NotifyResult(self.channel_id, self.channel_name, ok, "发送成功" if ok else f"HTTP {code}: {body[:160]}")
