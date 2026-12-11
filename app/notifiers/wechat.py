"""WeChat notification channels: WeCom bot, PushPlus, ServerChan, and WxPusher."""

from __future__ import annotations

import base64
import hashlib
import json
import urllib.parse
from pathlib import Path
from typing import Any

from app.attachments import WEIXIN_IMAGE_EXTENSIONS

from app.notifiers.base import (
    BaseNotifier,
    NotificationMessage,
    NotifyResult,
    format_markdown_body,
    http_post_json,
)


class WeComNotifier(BaseNotifier):
    channel_id = "wecom"
    channel_name = "企业微信群机器人"

    async def send(self, message: NotificationMessage, channel_cfg: dict[str, Any]) -> NotifyResult:
        url = str(channel_cfg.get("webhook_url", "")).strip()
        if not url:
            return NotifyResult(self.channel_id, self.channel_name, False, "未填写企业微信 Webhook URL")
        payload = {"msgtype": "markdown", "markdown": {"content": format_markdown_body(message)[:4096]}}
        code, body = await http_post_json(url, payload)
        try:
            data = json.loads(body)
            ok = code == 200 and data.get("errcode") == 0
        except Exception:
            ok = False
        if not ok:
            return NotifyResult(self.channel_id, self.channel_name, False, f"HTTP {code}: {body[:160]}")

        sent_imgs = 0
        for att in message.attachments or []:
            sp = att.get("storage_path")
            if not sp:
                continue
            p = Path(sp)
            if not p.is_file() or p.suffix.lower() not in WEIXIN_IMAGE_EXTENSIONS:
                continue
            try:
                raw = p.read_bytes()
                if 0 < len(raw) <= 2 * 1024 * 1024:
                    img_payload = {
                        "msgtype": "image",
                        "image": {
                            "base64": base64.b64encode(raw).decode("ascii"),
                            "md5": hashlib.md5(raw).hexdigest(),
                        },
                    }
                    ic, ib = await http_post_json(url, img_payload)
                    idata = json.loads(ib)
                    if ic == 200 and idata.get("errcode") == 0:
                        sent_imgs += 1
            except Exception:
                continue
        detail = f"发送成功（含 {sent_imgs} 张图片）" if sent_imgs else "发送成功"
        return NotifyResult(self.channel_id, self.channel_name, True, detail)


class PushPlusNotifier(BaseNotifier):
    channel_id = "pushplus"
    channel_name = "PushPlus（个人微信）"

    async def send(self, message: NotificationMessage, channel_cfg: dict[str, Any]) -> NotifyResult:
        token = str(channel_cfg.get("token", "")).strip()
        if not token:
            return NotifyResult(self.channel_id, self.channel_name, False, "未填写 PushPlus Token")
        payload: dict[str, Any] = {
            "token": token,
            "title": message.title[:100],
            "content": format_markdown_body(message),
            "template": str(channel_cfg.get("template", "markdown")) or "markdown",
        }
        topic = str(channel_cfg.get("topic", "")).strip()
        if topic:
            payload["topic"] = topic
        code, body = await http_post_json("https://www.pushplus.plus/send", payload)
        try:
            data = json.loads(body)
            ok = code == 200 and data.get("code") == 200
        except Exception:
            ok = False
        return NotifyResult(self.channel_id, self.channel_name, ok, "发送成功" if ok else f"HTTP {code}: {body[:160]}")


class ServerChanNotifier(BaseNotifier):
    channel_id = "serverchan"
    channel_name = "Server酱（个人微信）"

    async def send(self, message: NotificationMessage, channel_cfg: dict[str, Any]) -> NotifyResult:
        sendkey = str(channel_cfg.get("sendkey", "")).strip()
        if not sendkey:
            return NotifyResult(self.channel_id, self.channel_name, False, "未填写 Server酱 SendKey")
        if sendkey.startswith("sctp"):
            url = f"https://{sendkey.split('t')[0]}.push.ft07.com/send/{urllib.parse.quote(sendkey)}.send"
        else:
            url = f"https://sctapi.ftqq.com/{urllib.parse.quote(sendkey)}.send"
        payload = {"title": message.title[:120], "desp": format_markdown_body(message)}
        code, body = await http_post_json(url, payload)
        try:
            data = json.loads(body)
            ok = code == 200 and data.get("code") == 0
        except Exception:
            ok = False
        return NotifyResult(self.channel_id, self.channel_name, ok, "发送成功" if ok else f"HTTP {code}: {body[:160]}")


class WxPusherNotifier(BaseNotifier):
    channel_id = "wxpusher"
    channel_name = "WxPusher（微信推送）"

    async def send(self, message: NotificationMessage, channel_cfg: dict[str, Any]) -> NotifyResult:
        app_token = str(channel_cfg.get("app_token", "")).strip()
        raw_uids = str(channel_cfg.get("uids", "")).strip()
        uids = [u.strip() for u in raw_uids.replace("，", ",").split(",") if u.strip()]
        if not app_token or not uids:
            return NotifyResult(self.channel_id, self.channel_name, False, "未填写 WxPusher appToken 或 UID 列表")
        payload = {
            "appToken": app_token,
            "content": format_markdown_body(message),
            "summary": message.title[:90],
            "contentType": 3,
            "uids": uids,
        }
        code, body = await http_post_json("https://wxpusher.zjiecode.com/api/send/message", payload)
        try:
            data = json.loads(body)
            ok = code == 200 and data.get("code") == 1000
        except Exception:
            ok = False
        return NotifyResult(self.channel_id, self.channel_name, ok, "发送成功" if ok else f"HTTP {code}: {body[:160]}")
