"""Tests for Qwen proactive notify fallback and support-review proxy/command bridge."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

from starlette.testclient import TestClient

from app.config import ConfigManager
from app.database import Database
from app.notifiers.manager import NotificationManager
from app.qq_bridge import QQClientManager
from app.server import create_gateway_app, create_ui_app
from app.task_manager import TaskManager
from app.tunnel import TunnelManager
from app.weixin_bot import WeixinBotManager
from app.support_review_bridge import handle_weixin_review_message, is_review_command


class _MockIlinkNotifyServer(BaseHTTPRequestHandler):
    send_mode: str = "ok"  # ok | ret_minus_2 | error_500
    sent_payloads: list[dict[str, Any]] = []
    updates_msgs: list[dict[str, Any]] = []

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_json(self, obj: Any, code: int = 200) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0") or "0")
        body = json.loads((self.rfile.read(length) if length else b"{}").decode("utf-8"))
        if self.path == "/ilink/bot/getupdates":
            self._send_json({"ret": 0, "get_updates_buf": "buf2", "msgs": list(self.updates_msgs)})
            return
        if self.path == "/ilink/bot/sendmessage":
            self.sent_payloads.append(body)
            if self.send_mode == "ok":
                self._send_json({"ret": 0})
            elif self.send_mode == "ret_minus_2":
                self._send_json({"ret": -2, "errmsg": "context expired"})
            else:
                self._send_json({"ret": 500}, 500)
            return
        self._send_json({"ret": 404}, 404)


class _MockSupportHubHandler(BaseHTTPRequestHandler):
    calls: list[tuple[str, str, str, bytes]] = []
    next_status: int = 200
    next_body: dict[str, Any] = {"ok": True}

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _handle(self, method: str) -> None:
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length else b""
        self.calls.append((method, self.path, self.headers.get("Authorization", ""), raw))
        out = json.dumps(self.next_body, ensure_ascii=False).encode("utf-8")
        self.send_response(self.next_status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def do_GET(self) -> None:
        self._handle("GET")

    def do_POST(self) -> None:
        self._handle("POST")


def _build_apps(tmp_path: Path, ilink_base: str, bridge_base: str, bridge_token: str = "bridge-tok-123"):
    cfg = ConfigManager(tmp_path / "config.json")
    cfg.update(
        {
            "weixin_bot": {
                "base_url": ilink_base,
                "bot_token": "bot-tok",
                "ilink_user_id": "owner@im.wechat",
                "peer_user_id": "owner@im.wechat",
                "context_token": "ctx-tok",
            },
            "notifiers": {
                "weixin_official": {"enabled": True},
                "pushplus": {"enabled": False, "token": "pp-tok-xyz", "template": "markdown"},
            },
            "support_hub_bridge": {
                "base_url": bridge_base,
                "token": bridge_token,
            },
        }
    )
    db = Database(tmp_path / "hub.db")
    qq = QQClientManager(cfg)
    wx = WeixinBotManager(
        cfg,
        message_handler=lambda text, msg_id, raw: handle_weixin_review_message(cfg, text, msg_id, raw),
    )
    tunnel = TunnelManager()
    nm = NotificationManager(cfg, qq_manager=qq, weixin_bot=wx)
    tm = TaskManager(cfg, db, nm)
    ui_app = create_ui_app(cfg, tm, tunnel, qq, weixin_bot=wx)
    gw_app = create_gateway_app(cfg, tm, tunnel)
    return cfg, wx, ui_app, gw_app


def test_local_notify_primary_fallback_and_unknown_guard(tmp_path: Path, monkeypatch) -> None:
    _MockIlinkNotifyServer.sent_payloads = []
    srv = HTTPServer(("127.0.0.1", 0), _MockIlinkNotifyServer)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    pp_calls: list[dict[str, Any]] = []

    async def fake_http_post_json(url: str, payload: dict[str, Any], timeout: float = 15.0):
        pp_calls.append({"url": url, "payload": payload})
        return 200, json.dumps({"code": 200, "msg": "ok", "data": "pp-1"})

    monkeypatch.setattr("app.support_review_bridge.http_post_json", fake_http_post_json)

    try:
        _, _, ui_app, _ = _build_apps(tmp_path, base, "http://127.0.0.1:8765")
        client = TestClient(ui_app)

        # 1. Primary weixin_official succeeds -> PushPlus not called
        _MockIlinkNotifyServer.send_mode = "ok"
        r1 = client.post("/api/local/notify", json={"title": "掉线提醒", "text": "QQ掉线"})
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["ok"] is True
        assert d1["outcome"] == "accepted"
        assert d1["channel"] == "weixin_official"
        assert d1["fallback_used"] is False
        assert len(pp_calls) == 0

        # 2. Primary rejected (ret=-2) -> PushPlus fallback succeeds even with enabled=False
        _MockIlinkNotifyServer.send_mode = "ret_minus_2"
        r2 = client.post("/api/local/notify", json={"title": "掉线提醒", "text": "QQ掉线", "markdown": "**QQ掉线**"})
        assert r2.status_code == 200
        d2 = r2.json()
        assert d2["ok"] is True
        assert d2["outcome"] == "accepted"
        assert d2["channel"] == "pushplus"
        assert d2["fallback_used"] is True
        assert len(pp_calls) == 1
        assert pp_calls[0]["payload"]["token"] == "pp-tok-xyz"

        # 3. Primary unknown (HTTP 500) -> NO fallback to PushPlus
        _MockIlinkNotifyServer.send_mode = "error_500"
        r3 = client.post("/api/local/notify", json={"title": "掉线提醒", "text": "QQ掉线"})
        assert r3.status_code == 200
        d3 = r3.json()
        assert d3["ok"] is False
        assert d3["outcome"] == "unknown"
        assert d3["fallback_used"] is False
        assert len(pp_calls) == 1
    finally:
        srv.shutdown()
        srv.server_close()


def test_weixin_incoming_review_commands_owner_only(tmp_path: Path) -> None:
    _MockIlinkNotifyServer.sent_payloads = []
    _MockIlinkNotifyServer.send_mode = "ok"
    _MockSupportHubHandler.calls = []
    _MockSupportHubHandler.next_status = 200
    _MockSupportHubHandler.next_body = {"ok": True, "reply": "工单 #456 审核已通过"}

    ilink = HTTPServer(("127.0.0.1", 0), _MockIlinkNotifyServer)
    hub = HTTPServer(("127.0.0.1", 0), _MockSupportHubHandler)
    threading.Thread(target=ilink.serve_forever, daemon=True).start()
    threading.Thread(target=hub.serve_forever, daemon=True).start()

    try:
        ilink_base = f"http://127.0.0.1:{ilink.server_address[1]}"
        hub_base = f"http://127.0.0.1:{hub.server_address[1]}"
        _, wx, _, _ = _build_apps(tmp_path, ilink_base, hub_base)

        assert is_review_command("通过 #456")
        assert is_review_command("待审核")
        assert is_review_command("打回 #12：缺区服")
        assert not is_review_command("绑定")
        assert not is_review_command("今天天气不错")

        # Stranger + group + normal chat should be ignored; bound owner command forwarded
        _MockIlinkNotifyServer.updates_msgs = [
            {
                "msg_id": "m-stranger",
                "from_user_id": "stranger@im.wechat",
                "message_type": 1,
                "context_token": "stranger-ctx",
                "item_list": [{"type": 1, "text_item": {"text": "通过 #456"}}],
            },
            {
                "msg_id": "m-group",
                "from_user_id": "owner@im.wechat",
                "message_type": 1,
                "group_id": "grp-1",
                "context_token": "grp-ctx",
                "item_list": [{"type": 1, "text_item": {"text": "通过 #456"}}],
            },
            {
                "msg_id": "m-chat",
                "from_user_id": "owner@im.wechat",
                "message_type": 1,
                "context_token": "ctx-2",
                "item_list": [{"type": 1, "text_item": {"text": "你好"}}],
            },
            {
                "msg_id": "m-owner",
                "from_user_id": "owner@im.wechat",
                "message_type": 1,
                "context_token": "ctx-3",
                "item_list": [{"type": 1, "text_item": {"text": "通过 #456"}}],
            },
        ]
        assert wx.process_updates_once(timeout=5.0) is True
        assert len(_MockSupportHubHandler.calls) == 1
        method, path, _, raw = _MockSupportHubHandler.calls[0]
        assert method == "POST"
        assert path == "/api/wechat-review/command"
        assert json.loads(raw.decode("utf-8")) == {"text": "通过 #456", "msg_id": "m-owner"}
        assert len(_MockIlinkNotifyServer.sent_payloads) == 1
        assert "工单 #456 审核已通过" in _MockIlinkNotifyServer.sent_payloads[0]["msg"]["item_list"][0]["text_item"]["text"]
    finally:
        ilink.shutdown()
        ilink.server_close()
        hub.shutdown()
        hub.server_close()


def test_gateway_support_review_routes_validation_and_proxy(tmp_path: Path) -> None:
    _MockSupportHubHandler.calls = []
    _MockSupportHubHandler.next_status = 200
    _MockSupportHubHandler.next_body = {"id": "t1", "number": 456, "status": "review"}

    hub = HTTPServer(("127.0.0.1", 0), _MockSupportHubHandler)
    threading.Thread(target=hub.serve_forever, daemon=True).start()

    try:
        hub_base = f"http://127.0.0.1:{hub.server_address[1]}"
        _, _, _, gw_app = _build_apps(tmp_path, "http://127.0.0.1:9", hub_base)
        client = TestClient(gw_app)

        nid = "wrev-0123456789abcdef0123"
        assert client.get(f"/support-review/{nid}").status_code == 200
        assert client.get("/support-review/bad-id").status_code == 400
        assert client.get("/support-review/app.js").status_code == 200

        assert client.get(f"/support-review/api/{nid}").status_code == 401
        assert client.get("/support-review/api/bad-id", headers={"Authorization": "Bearer t"}).status_code == 400
        assert client.post(
            f"/support-review/api/{nid}/delete",
            headers={"Authorization": "Bearer t"},
            json={},
        ).status_code == 404
        assert len(_MockSupportHubHandler.calls) == 0

        r_get = client.get(f"/support-review/api/{nid}", headers={"Authorization": "Bearer review-tok-1"})
        assert r_get.status_code == 200
        assert r_get.json()["number"] == 456
        assert _MockSupportHubHandler.calls[-1][:3] == ("GET", f"/api/wechat-review/{nid}", "Bearer review-tok-1")

        _MockSupportHubHandler.next_body = {"status": "ready"}
        r_post = client.post(
            f"/support-review/api/{nid}/approve",
            headers={"Authorization": "Bearer review-tok-1"},
            json={"revision": 2, "payload_hash": "abc"},
        )
        assert r_post.status_code == 200
        assert r_post.json()["status"] == "ready"
        assert _MockSupportHubHandler.calls[-1][:3] == ("POST", f"/api/wechat-review/{nid}/approve", "Bearer review-tok-1")
    finally:
        hub.shutdown()
        hub.server_close()
