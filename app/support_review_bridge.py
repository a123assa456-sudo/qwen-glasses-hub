"""Bridge between Qwen Glasses Hub (WeChat/Tunnel) and local SupportHub-QQEdge."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from app.config import ConfigManager
from app.notifiers.base import http_post_json
from app.weixin_bot import WeixinBotManager

DEFAULT_SUPPORT_HUB_URL = "http://127.0.0.1:8765"
DEFAULT_BRIDGE_SECRET_PATH = Path(
    r"C:\Users\53089\Documents\ChatGPT\游戏客服\ticket-hub\data\wechat-review-bridge.json"
)
NOTICE_ID_RE = re.compile(r"^wrev-[0-9a-f]{16,32}$")
ALLOWED_ACTIONS = {"approve", "reject", "edit"}

_CMD_LIST_RE = re.compile(r"^(?:待审核|审核列表)$")
_CMD_APPROVE_RE = re.compile(r"^通过(?:\s*#?\d+)?$")
_CMD_EDIT_OR_REJECT_RE = re.compile(r"^(?:打回|修改)(?:\s*#?\d+)?\s*[:：][\s\S]*$")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _valid_loopback_url(url: str) -> str:
    candidate = (url or DEFAULT_SUPPORT_HUB_URL).strip().rstrip("/")
    parsed = urllib.parse.urlsplit(candidate)
    if (
        parsed.scheme != "http"
        or parsed.hostname not in {"127.0.0.1", "localhost"}
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
    ):
        raise ValueError("support_hub_bridge.base_url 仅允许本机 loopback HTTP 地址")
    return candidate


def load_bridge_config(config: ConfigManager) -> tuple[str, str]:
    """Return (loopback_base_url, bridge_token) without logging credentials."""
    bridge_cfg = config.get().get("support_hub_bridge", {})
    if not isinstance(bridge_cfg, dict):
        bridge_cfg = {}
    base_url = _valid_loopback_url(str(bridge_cfg.get("base_url") or DEFAULT_SUPPORT_HUB_URL))
    token = str(bridge_cfg.get("token") or "").strip()
    if not token:
        secret_file = Path(str(bridge_cfg.get("secret_file") or DEFAULT_BRIDGE_SECRET_PATH))
        if secret_file.is_file():
            try:
                data = json.loads(secret_file.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    token = str(data.get("bridge_token") or "").strip()
            except Exception:
                token = ""
    return base_url, token


def is_review_command(text: str) -> bool:
    s = (text or "").strip()
    if not s:
        return False
    return bool(_CMD_LIST_RE.fullmatch(s) or _CMD_APPROVE_RE.fullmatch(s) or _CMD_EDIT_OR_REJECT_RE.fullmatch(s))


def handle_weixin_review_message(
    config: ConfigManager,
    text: str,
    msg_id: str,
    raw_msg: dict[str, Any] | None = None,
) -> str | None:
    """Forward WeChat review commands from the bound owner to local SupportHub-QQEdge."""
    if not is_review_command(text):
        return None
    try:
        base_url, bridge_token = load_bridge_config(config)
    except ValueError as exc:
        return f"审核桥接配置无效：{exc}"
    if not bridge_token:
        return "本机客服审核桥接尚未就绪，请检查 SupportHub-QQEdge 服务。"

    payload = json.dumps(
        {"text": text.strip(), "msg_id": str(msg_id or "")},
        ensure_ascii=False,
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{base_url}/api/wechat-review/command",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "X-Review-Bridge-Token": bridge_token,
        },
        method="POST",
    )
    try:
        with _OPENER.open(req, timeout=15.0) as resp:
            raw = resp.read(256 * 1024)
            data = json.loads(raw.decode("utf-8"))
            return str(data.get("reply") or data.get("error") or "审核命令已处理")
    except urllib.error.HTTPError as exc:
        raw = exc.read(64 * 1024) if exc.fp else b""
        try:
            data = json.loads(raw.decode("utf-8"))
            return str(data.get("reply") or data.get("error") or f"审核请求失败 ({exc.code})")
        except Exception:
            return f"审核请求失败 ({exc.code})"
    except Exception as exc:
        return f"连接本机客服审核服务失败：{type(exc).__name__}"


def proxy_review_request(
    config: ConfigManager,
    notice_id: str,
    method: str,
    action: str | None,
    auth_header: str,
    body: bytes | None = None,
) -> tuple[int, bytes, str]:
    """Proxy a single-ticket token-authenticated review request to loopback SupportHub."""
    if not NOTICE_ID_RE.fullmatch(notice_id or ""):
        err = json.dumps({"error": "审核通知标识格式无效"}, ensure_ascii=False).encode("utf-8")
        return 400, err, "application/json; charset=utf-8"

    if action is not None and action not in ALLOWED_ACTIONS:
        err = json.dumps({"error": "审核操作不存在"}, ensure_ascii=False).encode("utf-8")
        return 404, err, "application/json; charset=utf-8"

    if not isinstance(auth_header, str) or not auth_header.startswith("Bearer ") or not auth_header[7:].strip():
        err = json.dumps({"error": "缺少有效审核令牌"}, ensure_ascii=False).encode("utf-8")
        return 401, err, "application/json; charset=utf-8"

    if body is not None and len(body) > 64 * 1024:
        err = json.dumps({"error": "请求体积超过限制"}, ensure_ascii=False).encode("utf-8")
        return 413, err, "application/json; charset=utf-8"

    try:
        base_url, _ = load_bridge_config(config)
    except ValueError as exc:
        err = json.dumps({"error": str(exc)}, ensure_ascii=False).encode("utf-8")
        return 500, err, "application/json; charset=utf-8"

    target = f"{base_url}/api/wechat-review/{notice_id}" + (f"/{action}" if action else "")
    headers = {"Authorization": auth_header.strip()}
    if method.upper() == "POST":
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(target, data=body if method.upper() == "POST" else None, headers=headers, method=method.upper())
    try:
        with _OPENER.open(req, timeout=20.0) as resp:
            raw = resp.read(512 * 1024)
            return resp.status, raw, resp.headers.get("Content-Type", "application/json; charset=utf-8")
    except urllib.error.HTTPError as exc:
        raw = exc.read(512 * 1024) if exc.fp else b'{"error":"upstream error"}'
        return exc.code, raw, exc.headers.get("Content-Type", "application/json; charset=utf-8") if exc.headers else "application/json; charset=utf-8"
    except Exception:
        err = json.dumps({"error": "本机客服审核服务暂不可用"}, ensure_ascii=False).encode("utf-8")
        return 502, err, "application/json; charset=utf-8"


async def send_pushplus_direct(
    pushplus_cfg: dict[str, Any],
    title: str,
    content: str,
) -> dict[str, Any]:
    """Send directly via PushPlus and classify accepted / rejected / unknown strictly."""
    token = str(pushplus_cfg.get("token") or "").strip()
    if not token:
        return {
            "ok": False,
            "outcome": "rejected",
            "http_status": None,
            "code": None,
            "detail": "未配置 PushPlus Token",
        }
    payload: dict[str, Any] = {
        "token": token,
        "title": (title or "客服通知")[:100],
        "content": content,
        "template": str(pushplus_cfg.get("template") or "markdown") or "markdown",
    }
    topic = str(pushplus_cfg.get("topic") or "").strip()
    if topic:
        payload["topic"] = topic

    try:
        http_code, body = await http_post_json("https://www.pushplus.plus/send", payload, timeout=15.0)
    except Exception as exc:
        return {
            "ok": False,
            "outcome": "unknown",
            "http_status": None,
            "code": None,
            "detail": f"PushPlus 请求异常: {exc}",
        }

    if http_code == 0:
        return {
            "ok": False,
            "outcome": "unknown",
            "http_status": 0,
            "code": None,
            "detail": f"PushPlus 网络异常: {body[:160]}",
        }

    try:
        data = json.loads(body)
    except Exception:
        outcome = "rejected" if 400 <= http_code < 500 else "unknown"
        return {
            "ok": False,
            "outcome": outcome,
            "http_status": http_code,
            "code": None,
            "detail": f"PushPlus HTTP {http_code}: {body[:160]}",
        }

    if not isinstance(data, dict):
        return {
            "ok": False,
            "outcome": "unknown",
            "http_status": http_code,
            "code": None,
            "detail": f"PushPlus 返回格式异常 HTTP {http_code}",
        }

    api_code = data.get("code")
    if http_code == 200 and api_code == 200:
        return {
            "ok": True,
            "outcome": "accepted",
            "http_status": http_code,
            "code": api_code,
            "msg": str(data.get("msg") or ""),
            "data": data.get("data"),
            "detail": "已通过 PushPlus 推送个人微信",
        }
    if http_code == 200 or (400 <= http_code < 500):
        return {
            "ok": False,
            "outcome": "rejected",
            "http_status": http_code,
            "code": api_code,
            "msg": str(data.get("msg") or ""),
            "detail": f"PushPlus 拒绝发送 HTTP {http_code} code={api_code}: {data.get('msg') or body[:120]}",
        }
    return {
        "ok": False,
        "outcome": "unknown",
        "http_status": http_code,
        "code": api_code,
        "detail": f"PushPlus 服务异常 HTTP {http_code}: {body[:160]}",
    }


async def send_proactive_wechat(
    config: ConfigManager,
    weixin_bot: WeixinBotManager,
    *,
    title: str,
    text: str,
    markdown: str = "",
    fallback_pushplus: bool = True,
    client_id: str | None = None,
) -> dict[str, Any]:
    """Send via WeChat Official Bot first; fall back to PushPlus ONLY on explicit rejection."""
    import asyncio

    primary = await asyncio.to_thread(weixin_bot.send_text_detailed, text, client_id)
    if primary.get("ok"):
        return {
            "ok": True,
            "outcome": "accepted",
            "channel": "weixin_official",
            "fallback_used": False,
            "primary": primary,
            "fallback": None,
            "detail": primary.get("detail", ""),
        }

    # Never fall back when primary outcome is unknown (timeout / transport ambiguity).
    if primary.get("outcome") != "rejected" or not fallback_pushplus:
        return {
            "ok": False,
            "outcome": str(primary.get("outcome") or "unknown"),
            "channel": "weixin_official",
            "fallback_used": False,
            "primary": primary,
            "fallback": None,
            "detail": primary.get("detail", ""),
        }

    pushplus_cfg = config.get().get("notifiers", {}).get("pushplus", {})
    if not isinstance(pushplus_cfg, dict) or not str(pushplus_cfg.get("token") or "").strip():
        return {
            "ok": False,
            "outcome": "rejected",
            "channel": "weixin_official",
            "fallback_used": False,
            "primary": primary,
            "fallback": None,
            "detail": f"{primary.get('detail', '')}；且未配置 PushPlus Token",
        }

    fallback = await send_pushplus_direct(pushplus_cfg, title, markdown or text)
    return {
        "ok": bool(fallback.get("ok")),
        "outcome": str(fallback.get("outcome") or "unknown"),
        "channel": "pushplus",
        "fallback_used": True,
        "primary": primary,
        "fallback": fallback,
        "detail": str(fallback.get("detail") or ""),
    }
