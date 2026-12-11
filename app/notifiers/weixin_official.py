"""Official Tencent WeChat Bot (iLink / ClawBot) notifier plugin."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from app.notifiers.base import BaseNotifier, NotificationMessage, NotifyResult
from app.weixin_bot import WeixinBotManager


class WeixinOfficialNotifier(BaseNotifier):
    """Pushes task completion notices and attachments via Tencent's official iLink WeChat Bot."""

    channel_id = "weixin_official"
    channel_name = "微信官方 Bot"

    def __init__(self, weixin_bot: WeixinBotManager | None = None) -> None:
        self.weixin_bot = weixin_bot

    async def send(self, message: NotificationMessage, cfg: dict[str, Any]) -> NotifyResult:
        if self.weixin_bot is None:
            return NotifyResult(self.channel_id, self.channel_name, False, "微信官方 Bot 模块未初始化")

        text = f"【{message.title}】\n状态：{message.status}\n引擎：{message.engines}\n\n{message.summary}"
        ok, detail = await asyncio.to_thread(self.weixin_bot.send_text, text)
        if not ok:
            return NotifyResult(self.channel_id, self.channel_name, False, detail)

        attachments = [
            att for att in (message.attachments or [])
            if att.get("storage_path") and Path(att["storage_path"]).is_file()
        ]
        if not attachments:
            return NotifyResult(self.channel_id, self.channel_name, True, detail)

        sent_images = 0
        sent_files = 0
        errors: list[str] = []
        for att in attachments:
            m_ok, m_detail = await asyncio.to_thread(
                self.weixin_bot.send_media,
                att["storage_path"],
                att.get("kind"),
                att.get("filename"),
            )
            if m_ok:
                if att.get("kind") == "image":
                    sent_images += 1
                else:
                    sent_files += 1
            else:
                errors.append(f"{att.get('filename', '附件')}: {m_detail}")

        parts: list[str] = [detail]
        if sent_images or sent_files:
            media_summary = []
            if sent_images:
                media_summary.append(f"{sent_images} 张图片")
            if sent_files:
                media_summary.append(f"{sent_files} 个文件")
            parts.append("附带发送 " + "、".join(media_summary))
        if errors:
            parts.append("部分附件发送失败：" + "；".join(errors))
            return NotifyResult(self.channel_id, self.channel_name, False, "；".join(parts))

        return NotifyResult(self.channel_id, self.channel_name, True, "；".join(parts))
