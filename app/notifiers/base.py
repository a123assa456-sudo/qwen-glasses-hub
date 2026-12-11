"""Base notifier interface and structured message payload."""

from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class NotificationMessage:
    task_id: str
    title: str
    status: str  # succeeded | failed | partial | timeout | cancelled | test
    instruction: str
    engines: str
    workdir: str
    duration_ms: int
    summary: str
    created_at_str: str = ""
    attachments: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class NotifyResult:
    channel_id: str
    channel_name: str
    success: bool
    detail: str


class BaseNotifier(ABC):
    channel_id: str
    channel_name: str

    @abstractmethod
    async def send(self, message: NotificationMessage, channel_cfg: dict[str, Any]) -> NotifyResult:
        """Send notification via this channel."""


def http_post_json_sync(
    url: str,
    payload: Any,
    headers: dict[str, str] | None = None,
    method: str = "POST",
    timeout: float = 15.0,
) -> tuple[int, str]:
    req_headers = {"Content-Type": "application/json; charset=utf-8", "User-Agent": "QwenGlassesHub/1.0"}
    if headers:
        req_headers.update(headers)
    if isinstance(payload, (dict, list)):
        raw_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    elif isinstance(payload, str):
        raw_bytes = payload.encode("utf-8")
    else:
        raw_bytes = b""
    req = urllib.request.Request(url, data=raw_bytes if method.upper() != "GET" else None, headers=req_headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace") if exc.fp else str(exc)
        return exc.code, body


async def http_post_json(
    url: str,
    payload: Any,
    headers: dict[str, str] | None = None,
    method: str = "POST",
    timeout: float = 15.0,
) -> tuple[int, str]:
    return await asyncio.to_thread(http_post_json_sync, url, payload, headers, method, timeout)


def format_markdown_body(msg: NotificationMessage) -> str:
    status_map = {
        "succeeded": "✅ 执行完成",
        "partial": "⚠️ 部分完成",
        "failed": "❌ 执行失败",
        "timeout": "⏱️ 执行超时",
        "cancelled": "🛑 已取消",
        "test": "🔔 测试通知",
    }
    badge = status_map.get(msg.status, msg.status)
    lines = [
        f"### {msg.title}",
        f"- **状态**：{badge}",
        f"- **引擎**：{msg.engines or '无'}",
        f"- **耗时**：{msg.duration_ms / 1000:.1f}s",
    ]
    if msg.instruction:
        lines.append(f"- **指令**：{msg.instruction}")
    if msg.workdir:
        lines.append(f"- **目录**：`{msg.workdir}`")
    lines.append("")
    lines.append("**处理结果：**")
    lines.append(msg.summary or "（无输出）")
    return "\n".join(lines)


def format_plain_text(msg: NotificationMessage) -> str:
    status_map = {
        "succeeded": "执行完成",
        "partial": "部分完成",
        "failed": "执行失败",
        "timeout": "执行超时",
        "cancelled": "已取消",
        "test": "测试通知",
    }
    badge = status_map.get(msg.status, msg.status)
    parts = [
        f"【千问眼镜中枢 · {badge}】",
        f"引擎：{msg.engines or '无'} | 耗时：{msg.duration_ms / 1000:.1f}s",
    ]
    if msg.instruction:
        parts.append(f"指令：{msg.instruction}")
    parts.append("结果：\n" + (msg.summary or "（无输出）"))
    return "\n".join(parts)
