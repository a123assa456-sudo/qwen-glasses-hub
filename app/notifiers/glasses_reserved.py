"""Reserved plugin slot for future Qwen G1 Pro official glasses push notification API."""

from __future__ import annotations

import json
from typing import Any

from app.notifiers.base import BaseNotifier, NotificationMessage, NotifyResult, http_post_json


def _render_template(template: str, values: dict[str, str]) -> str:
    rendered = template
    for k, v in values.items():
        rendered = rendered.replace("{{" + k + "}}", v)
    return rendered


class GlassesReservedNotifier(BaseNotifier):
    channel_id = "glasses_reserved"
    channel_name = "千问眼镜官方通知接口（预留位）"

    async def send(self, message: NotificationMessage, channel_cfg: dict[str, Any]) -> NotifyResult:
        callback_url = str(channel_cfg.get("callback_url", "")).strip()
        if not callback_url:
            return NotifyResult(
                channel_id=self.channel_id,
                channel_name=self.channel_name,
                success=False,
                detail="千问眼镜官方通知接口尚未配置回调 URL（当前为预留插件位）",
            )

        headers: dict[str, str] = {}
        raw_headers = str(channel_cfg.get("headers_json", "{}")).strip() or "{}"
        try:
            parsed = json.loads(raw_headers)
            if isinstance(parsed, dict):
                headers = {str(k): str(v) for k, v in parsed.items()}
        except Exception:
            pass

        app_key = str(channel_cfg.get("app_key", "")).strip()
        if app_key and "Authorization" not in headers:
            headers["Authorization"] = f"Bearer {app_key}"

        tpl = str(channel_cfg.get("body_template", "")).strip()
        if tpl:
            values = {
                "device_id": str(channel_cfg.get("device_id", "")),
                "title": message.title.replace('"', '\\"'),
                "status": message.status,
                "instruction": message.instruction.replace('"', '\\"'),
                "summary": message.summary.replace('"', '\\"').replace("\n", "\\n"),
                "task_id": message.task_id,
                "engines": message.engines,
            }
            payload: Any = _render_template(tpl, values)
        else:
            payload = {
                "device_id": str(channel_cfg.get("device_id", "")),
                "task_id": message.task_id,
                "title": message.title,
                "status": message.status,
                "summary": message.summary,
            }

        code, body = await http_post_json(callback_url, payload, headers=headers)
        ok = 200 <= code < 300
        return NotifyResult(
            channel_id=self.channel_id,
            channel_name=self.channel_name,
            success=ok,
            detail=f"HTTP {code}: {body[:180]}" if not ok else "已推送至千问眼镜预留回调接口",
        )
