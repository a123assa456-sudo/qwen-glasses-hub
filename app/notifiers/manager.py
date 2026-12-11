"""Multi-channel notification orchestrator."""

from __future__ import annotations

import asyncio
from typing import Any, Callable

from app.config import ConfigManager
from app.notifiers.base import BaseNotifier, NotificationMessage, NotifyResult
from app.notifiers.glasses_reserved import GlassesReservedNotifier
from app.notifiers.qq import QQNotifier
from app.notifiers.webhooks import CustomWebhookNotifier, DingTalkNotifier, FeishuNotifier
from app.notifiers.wechat import PushPlusNotifier, ServerChanNotifier, WeComNotifier, WxPusherNotifier
from app.notifiers.weixin_official import WeixinOfficialNotifier
from app.notifiers.windows_toast import WindowsToastNotifier
from app.qq_bridge import QQClientManager
from app.weixin_bot import WeixinBotManager


class NotificationManager:
    """Dispatches notifications to all enabled channels concurrently."""

    def __init__(
        self,
        config: ConfigManager,
        qq_manager: QQClientManager,
        balloon_fn: Callable[[str, str], bool] | None = None,
        weixin_bot: WeixinBotManager | None = None,
    ) -> None:
        self.config = config
        self.windows_toast = WindowsToastNotifier(balloon_fn=balloon_fn)
        self.channels: dict[str, BaseNotifier] = {
            "weixin_official": WeixinOfficialNotifier(weixin_bot=weixin_bot),
            "glasses_reserved": GlassesReservedNotifier(),
            "qq": QQNotifier(qq_manager=qq_manager),
            "wecom": WeComNotifier(),
            "pushplus": PushPlusNotifier(),
            "serverchan": ServerChanNotifier(),
            "wxpusher": WxPusherNotifier(),
            "dingtalk": DingTalkNotifier(),
            "feishu": FeishuNotifier(),
            "custom_webhook": CustomWebhookNotifier(),
            "windows_toast": self.windows_toast,
        }

    def set_balloon_fn(self, balloon_fn: Callable[[str, str], bool] | None) -> None:
        self.windows_toast.balloon_fn = balloon_fn

    def should_notify(self, status: str) -> bool:
        policy = self.config.get().get("notifiers", {}).get("policy", {})
        mode = str(policy.get("notify_on", "all"))
        if mode == "success":
            return status in {"succeeded", "partial"}
        if mode == "failure":
            return status in {"failed", "timeout"}
        return True

    async def notify_all(self, message: NotificationMessage) -> list[NotifyResult]:
        if not self.should_notify(message.status):
            return []
        notifiers_cfg = self.config.get().get("notifiers", {})
        coros = []
        for cid, notifier in self.channels.items():
            c_cfg = notifiers_cfg.get(cid, {})
            if isinstance(c_cfg, dict) and c_cfg.get("enabled", False):
                coros.append(self._safe_send(notifier, message, c_cfg))
        if not coros:
            return []
        return list(await asyncio.gather(*coros))

    async def test_channel(self, channel_id: str) -> NotifyResult:
        notifier = self.channels.get(channel_id)
        if not notifier:
            return NotifyResult(channel_id, channel_id, False, f"未知通知通道: {channel_id}")
        c_cfg = self.config.get().get("notifiers", {}).get(channel_id, {})
        msg = NotificationMessage(
            task_id="test_notify",
            title="千问眼镜 AI 中枢 — 测试通知",
            status="test",
            instruction="测试任务：检查当前项目状态并回传结果",
            engines="测试通道",
            workdir="",
            duration_ms=1200,
            summary="恭喜！如果你看到这条消息，说明该通知通道已经成功连通，千问 G1 Pro 眼镜任务完成后将自动把结果推送到这里。",
        )
        return await self._safe_send(notifier, msg, c_cfg)

    async def _safe_send(
        self, notifier: BaseNotifier, message: NotificationMessage, c_cfg: dict[str, Any]
    ) -> NotifyResult:
        try:
            return await notifier.send(message, c_cfg)
        except Exception as exc:
            return NotifyResult(notifier.channel_id, notifier.channel_name, False, f"发送异常: {exc}")
