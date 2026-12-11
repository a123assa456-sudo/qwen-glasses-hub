"""QQ notification sender backed by the built-in QQClientManager."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from app.attachments import WEIXIN_IMAGE_EXTENSIONS

from app.notifiers.base import BaseNotifier, NotificationMessage, NotifyResult, format_plain_text
from app.qq_bridge import QQClientManager


class QQNotifier(BaseNotifier):
    channel_id = "qq"
    channel_name = "QQ 推送通知"

    def __init__(self, qq_manager: QQClientManager) -> None:
        self.qq_manager = qq_manager

    async def send(self, message: NotificationMessage, channel_cfg: dict[str, Any]) -> NotifyResult:
        cfg = self.qq_manager.config.get().get("qq", {})
        target_users = [str(u.get("user_id")).strip() for u in (cfg.get("target_users") or []) if u.get("user_id")]
        target_groups = [str(g.get("group_id")).strip() for g in (cfg.get("target_groups") or []) if g.get("group_id")]

        if cfg.get("notify_self", True):
            status = await asyncio.to_thread(self.qq_manager.get_status)
            self_uin = str(status.get("uin") or "").strip()
            if self_uin and self_uin not in target_users:
                target_users.insert(0, self_uin)

        if not target_users and not target_groups:
            return NotifyResult(
                channel_id=self.channel_id,
                channel_name=self.channel_name,
                success=False,
                detail="未选择任何接收通知的 QQ 号或 QQ 群，请在“QQ 通知与登录”页面选择目标。",
            )

        text = format_plain_text(message)
        details: list[str] = []
        any_ok = False
        all_ok = True

        for uid in target_users:
            ok, msg = await asyncio.to_thread(self.qq_manager.send_private_msg, uid, text)
            details.append(msg)
            any_ok = any_ok or ok
            all_ok = all_ok and ok

        for gid in target_groups:
            ok, msg = await asyncio.to_thread(self.qq_manager.send_group_msg, gid, text)
            details.append(msg)
            any_ok = any_ok or ok
            all_ok = all_ok and ok

        for att in message.attachments or []:
            sp = att.get("storage_path")
            if not sp:
                continue
            p = Path(sp)
            if not p.is_file() or p.suffix.lower() not in WEIXIN_IMAGE_EXTENSIONS:
                continue
            cq_img = f"[CQ:image,file={p.resolve().as_uri()}]"
            for uid in target_users:
                await asyncio.to_thread(self.qq_manager.send_private_msg, uid, cq_img)
            for gid in target_groups:
                await asyncio.to_thread(self.qq_manager.send_group_msg, gid, cq_img)

        return NotifyResult(
            channel_id=self.channel_id,
            channel_name=self.channel_name,
            success=all_ok if details else False,
            detail="；".join(details),
        )
