"""Tests for QQClientManager: NapCat WebUI auth, QR code generation, OneBot11 contacts, and messaging."""

from __future__ import annotations

import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

from app.config import ConfigManager
from app.notifiers.base import NotificationMessage
from app.notifiers.qq import QQNotifier
from app.qq_bridge import QQClientManager


class _MockQQHandler(BaseHTTPRequestHandler):
    sent_messages: list[dict[str, Any]] = []
    expected_webui_hash: str = ""
    expected_onebot_token: str = "ob_tok_123"

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def _send_json(self, obj: Any, code: int = 200) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self) -> None:
        path = self.path.split("?")[0]
        body = self._read_json()

        if path == "/api/auth/login":
            if body.get("hash") == self.expected_webui_hash:
                self._send_json({"code": 0, "data": {"Credential": "cred_abc"}})
            else:
                self._send_json({"code": -1, "message": "bad hash"}, 401)
            return

        if path == "/api/QQLogin/GetQQLoginQrcode":
            if self.headers.get("Authorization") != "Bearer cred_abc":
                self._send_json({"code": -1}, 401)
                return
            self._send_json({"code": 0, "data": {"qrcode": "https://xui.ptlogin2.qq.com/qr?id=999"}})
            return

        if path == "/api/QQLogin/GetQQLoginInfo":
            self._send_json({"code": 0, "data": {"uin": "1008611", "nick": "千问测试QQ", "online": True}})
            return

        # OneBot 11 endpoints
        if self.headers.get("Authorization") != f"Bearer {self.expected_onebot_token}":
            self._send_json({"retcode": 1403, "status": "failed", "message": "bad token"}, 403)
            return

        if path == "/get_login_info":
            self._send_json({"retcode": 0, "status": "ok", "data": {"user_id": 1008611, "nickname": "千问测试QQ"}})
        elif path == "/get_status":
            self._send_json({"retcode": 0, "status": "ok", "data": {"online": True, "good": True}})
        elif path == "/get_friend_list":
            self._send_json(
                {
                    "retcode": 0,
                    "status": "ok",
                    "data": [
                        {"user_id": 20001, "nickname": "张三", "remark": "项目经理"},
                        {"user_id": 20002, "nickname": "李四", "remark": ""},
                    ],
                }
            )
        elif path == "/get_group_list":
            self._send_json(
                {
                    "retcode": 0,
                    "status": "ok",
                    "data": [
                        {"group_id": 888001, "group_name": "AI 眼镜研发群", "member_count": 42},
                    ],
                }
            )
        elif path in ("/send_private_msg", "/send_group_msg"):
            self.sent_messages.append({"path": path, "body": body})
            self._send_json({"retcode": 0, "status": "ok", "data": {"message_id": 777}})
        else:
            self._send_json({"retcode": 404}, 404)


def test_qq_qr_status_contacts_and_notify(tmp_path: Path) -> None:
    _MockQQHandler.sent_messages = []
    webui_tok = "webtok"
    _MockQQHandler.expected_webui_hash = hashlib.sha256((webui_tok + ".napcat").encode("utf-8")).hexdigest()

    server = HTTPServer(("127.0.0.1", 0), _MockQQHandler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()

    try:
        cfg_mgr = ConfigManager(tmp_path / "config.json")
        cfg_mgr.update(
            {
                "qq": {
                    "mode": "napcat_managed",
                    "webui_port": port,
                    "webui_token": webui_tok,
                    "onebot_host": "127.0.0.1",
                    "onebot_port": port,
                    "onebot_token": "ob_tok_123",
                    "notify_self": True,
                    "target_users": [{"user_id": "20001", "name": "张三"}],
                    "target_groups": [{"group_id": "888001", "name": "AI 眼镜研发群"}],
                }
            }
        )
        qq = QQClientManager(cfg_mgr)

        # 1. QR code rendered as SVG data url
        qr = qq.get_qrcode()
        assert qr["ok"] is True
        assert qr["qr_image"].startswith("data:image/svg+xml;base64,")

        # 2. Status retrieves UIN and nickname
        st = qq.get_status()
        assert st["online"] is True
        assert st["uin"] == "1008611"
        assert st["nickname"] == "千问测试QQ"

        # 3. Contacts include self + friends + groups
        contacts = qq.fetch_contacts()
        assert contacts["ok"] is True
        assert contacts["friends"][0]["user_id"] == "1008611"
        assert contacts["friends"][0]["is_self"] is True
        assert len(contacts["friends"]) == 3
        assert contacts["groups"][0]["group_id"] == "888001"

        # 4. QQNotifier delivers to self, target friend, and target group
        import asyncio

        notifier = QQNotifier(qq)
        msg = NotificationMessage(
            task_id="task_1",
            title="完成通知",
            status="succeeded",
            instruction="测试指令",
            engines="WorkBuddy",
            workdir="E:/proj",
            duration_ms=1000,
            summary="一切正常",
        )
        res = asyncio.run(notifier.send(msg, {}))
        assert res.success is True
        assert len(_MockQQHandler.sent_messages) == 3
        targets = [(m["path"], m["body"].get("user_id") or m["body"].get("group_id")) for m in _MockQQHandler.sent_messages]
        assert ("/send_private_msg", 1008611) in targets
        assert ("/send_private_msg", 20001) in targets
        assert ("/send_group_msg", 888001) in targets
    finally:
        server.shutdown()
        server.server_close()


def test_qq_lagrange_qr_file_and_smart_app_control_error(tmp_path: Path, monkeypatch) -> None:
    lag_dir = tmp_path / "lagrange"
    lag_dir.mkdir(parents=True)
    exe = lag_dir / "Lagrange.OneBot.exe"
    exe.write_bytes(b"")
    qr_png = lag_dir / "qr-0.png"
    qr_png.write_bytes(b"\x89PNG\r\n\x1a\nFAKEPNG")

    cfg_mgr = ConfigManager(tmp_path / "config.json")
    cfg_mgr.update({"qq": {"mode": "lagrange_managed", "lagrange_dir": str(lag_dir)}})
    qq = QQClientManager(cfg_mgr)

    qr = qq.get_qrcode()
    assert qr["ok"] is True
    assert qr["qr_image"].startswith("data:image/png;base64,")

    def _raise_4551(*_a, **_kw):
        err = OSError("blocked")
        err.winerror = 4551
        raise err

    monkeypatch.setattr("app.qq_bridge.subprocess.Popen", _raise_4551)
    res = qq.start_client()
    assert res["ok"] is False
    assert "微信官方 Bot" in res["message"]
