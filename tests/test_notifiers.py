"""Tests for WeCom, DingTalk, Feishu, Custom Webhook, and reserved Qwen Glasses notifiers."""

from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

from app.notifiers.base import NotificationMessage
from app.notifiers.glasses_reserved import GlassesReservedNotifier
from app.notifiers.webhooks import CustomWebhookNotifier, DingTalkNotifier, FeishuNotifier, sign_dingtalk, sign_feishu
from app.notifiers.wechat import WeComNotifier


class _MockWebhookHandler(BaseHTTPRequestHandler):
    received: list[dict[str, Any]] = []

    def log_message(self, format: str, *args: Any) -> None:
        return

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length).decode("utf-8")
        self.received.append({"path": self.path, "headers": dict(self.headers), "body": json.loads(raw)})
        resp = json.dumps({"errcode": 0, "code": 0}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(resp)))
        self.end_headers()
        self.wfile.write(resp)


def _sample_msg() -> NotificationMessage:
    return NotificationMessage(
        task_id="t_99",
        title="代码检查完成",
        status="succeeded",
        instruction='检查 "auth" 模块',
        engines="Qwen Code",
        workdir="E:/app",
        duration_ms=2500,
        summary="发现 0 个高危问题\n一切正常",
    )


def test_webhook_signing_helpers() -> None:
    ts_d, sig_d = sign_dingtalk("SEC123", timestamp_ms=1700000000000)
    assert ts_d == "1700000000000"
    assert len(sig_d) > 10

    ts_f, sig_f = sign_feishu("FSEC", timestamp_s=1700000000)
    assert ts_f == "1700000000"
    assert len(sig_f) > 10


def test_notifiers_delivery_against_local_http() -> None:
    _MockWebhookHandler.received = []
    srv = HTTPServer(("127.0.0.1", 0), _MockWebhookHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"
    msg = _sample_msg()

    try:
        r_wecom = asyncio.run(WeComNotifier().send(msg, {"webhook_url": f"{base}/wecom"}))
        assert r_wecom.success is True

        r_ding = asyncio.run(DingTalkNotifier().send(msg, {"webhook_url": f"{base}/ding", "secret": "SEC"}))
        assert r_ding.success is True

        r_fei = asyncio.run(FeishuNotifier().send(msg, {"webhook_url": f"{base}/fei", "secret": "FSEC"}))
        assert r_fei.success is True

        r_custom = asyncio.run(
            CustomWebhookNotifier().send(
                msg,
                {
                    "url": f"{base}/custom",
                    "body_template": '{"t": {{title_json}}, "s": {{summary_json}}, "id": {{task_id_json}}}',
                },
            )
        )
        assert r_custom.success is True

        # Reserved glasses notifier: fails cleanly without URL, succeeds when callback_url is configured
        r_res_empty = asyncio.run(GlassesReservedNotifier().send(msg, {}))
        assert r_res_empty.success is False
        assert "预留" in r_res_empty.detail

        r_res_ok = asyncio.run(
            GlassesReservedNotifier().send(
                msg,
                {"callback_url": f"{base}/glasses", "app_key": "gk_1", "device_id": "g1pro_01"},
            )
        )
        assert r_res_ok.success is True
        assert len(_MockWebhookHandler.received) == 5
    finally:
        srv.shutdown()
        srv.server_close()
