"""Tests for Tencent official WeChat iLink Bot & WeixinOfficialNotifier."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

from app.config import ConfigManager
from app.notifiers.base import NotificationMessage
from app.notifiers.weixin_official import WeixinOfficialNotifier
from app.weixin_bot import WeixinBotManager, aes_128_ecb_encrypt


class _MockWeixinIlinkHandler(BaseHTTPRequestHandler):
    qr_status: str = "wait"
    sent_payloads: list[dict[str, Any]] = []
    sent_headers: list[dict[str, str]] = []
    upload_requests: list[dict[str, Any]] = []
    cdn_uploads: list[dict[str, Any]] = []
    use_upload_full_url: bool = False
    base_url: str = ""

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_json(self, obj: Any, code: int = 200) -> None:
        raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        path = self.path.split("?")[0]
        if path == "/ilink/bot/get_bot_qrcode":
            self._send_json(
                {
                    "ret": 0,
                    "qrcode": "qrc_mock_001",
                    "qrcode_img_content": "https://liteapp.weixin.qq.com/q/7GiQu1?qrcode=qrc_mock_001&bot_type=3",
                }
            )
            return
        if path == "/ilink/bot/get_qrcode_status":
            if self.qr_status == "confirmed":
                self._send_json(
                    {
                        "status": "confirmed",
                        "bot_token": "bot_tok_official_abc",
                        "ilink_bot_id": "bot123@im.bot",
                        "ilink_user_id": "user456@im.wechat",
                        "baseurl": self.base_url,
                    }
                )
            else:
                self._send_json({"status": self.qr_status})
            return
        self._send_json({"ret": 404}, 404)

    def do_POST(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw_bytes = self.rfile.read(length) if length > 0 else b""

        if path == "/c2c/upload":
            qs = urllib.parse.parse_qs(parsed.query)
            self.cdn_uploads.append(
                {
                    "query": qs,
                    "content_type": self.headers.get("Content-Type", ""),
                    "size": len(raw_bytes),
                    "bytes": raw_bytes,
                }
            )
            self.send_response(200)
            self.send_header("x-encrypted-param", "enc_dl_param_999")
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"OK")
            return

        body = json.loads((raw_bytes.decode("utf-8") if raw_bytes else "{}"))

        if path == "/ilink/bot/getupdates":
            self._send_json(
                {
                    "ret": 0,
                    "get_updates_buf": "buf_cursor_2",
                    "msgs": [
                        {
                            "msg_id": "m1",
                            "from_user_id": "wx_peer_789@im.wechat",
                            "context_token": "ctx_token_xyz",
                            "item_list": [{"type": 1, "text_item": {"text": "绑定"}}],
                        }
                    ],
                }
            )
            return

        if path == "/ilink/bot/getuploadurl":
            self.upload_requests.append(body)
            if self.use_upload_full_url:
                self._send_json(
                    {
                        "ret": 0,
                        "upload_full_url": f"{self.base_url}/c2c/upload?encrypted_query_param=full_up_1&filekey={body['filekey']}",
                    }
                )
            else:
                self._send_json({"ret": 0, "upload_param": "up_param_abc"})
            return

        if path == "/ilink/bot/sendmessage":
            self.sent_payloads.append(body)
            self.sent_headers.append(dict(self.headers.items()))
            self._send_json({"ret": 0})
            return

        self._send_json({"ret": 404}, 404)


def test_weixin_official_bot_qr_bind_and_send(tmp_path: Path) -> None:
    _MockWeixinIlinkHandler.qr_status = "wait"
    _MockWeixinIlinkHandler.sent_payloads = []
    _MockWeixinIlinkHandler.sent_headers = []

    srv = HTTPServer(("127.0.0.1", 0), _MockWeixinIlinkHandler)
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    _MockWeixinIlinkHandler.base_url = base
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    try:
        cfg_mgr = ConfigManager(tmp_path / "config.json")
        mgr = WeixinBotManager(cfg_mgr)
        mgr._auth_base_url = base

        # 1. Start QR login -> renders SVG QR code
        qr = mgr.start_qr_login()
        assert qr["ok"] is True
        assert qr["qr_image"].startswith("data:image/svg+xml;base64,")

        # 2. Poll scaned -> confirmed
        _MockWeixinIlinkHandler.qr_status = "scaned"
        assert mgr.poll_qr_status()["stage"] == "scaned"

        _MockWeixinIlinkHandler.qr_status = "confirmed"
        conf = mgr.poll_qr_status()
        assert conf["ok"] is True
        assert conf["stage"] == "confirmed"
        mgr.stop_polling()  # stop background thread so test runs deterministically

        cfg = cfg_mgr.get()
        assert cfg["weixin_bot"]["bot_token"] == "bot_tok_official_abc"
        assert cfg["notifiers"]["weixin_official"]["enabled"] is True

        # 3. Simulate receiving initial "绑定" message via getupdates -> captures context_token + sends welcome
        assert mgr.process_updates_once(timeout=5.0) is True
        cfg2 = cfg_mgr.get()["weixin_bot"]
        assert cfg2["peer_user_id"] == "wx_peer_789@im.wechat"
        assert cfg2["context_token"] == "ctx_token_xyz"
        assert cfg2["get_updates_buf"] == "buf_cursor_2"
        assert len(_MockWeixinIlinkHandler.sent_payloads) == 1  # welcome message sent

        # 4. WeixinOfficialNotifier sends structured task summary
        notifier = WeixinOfficialNotifier(mgr)
        msg = NotificationMessage(
            task_id="t_wx",
            title="任务完成",
            status="succeeded",
            instruction="测试微信推送",
            engines="Antigravity",
            workdir="E:/proj",
            duration_ms=800,
            summary="全部通过",
        )
        res = asyncio.run(notifier.send(msg, {}))
        assert res.success is True
        assert len(_MockWeixinIlinkHandler.sent_payloads) == 2
        last_body = _MockWeixinIlinkHandler.sent_payloads[-1]
        assert last_body["msg"]["to_user_id"] == "wx_peer_789@im.wechat"
        assert last_body["msg"]["context_token"] == "ctx_token_xyz"
        assert "全部通过" in last_body["msg"]["item_list"][0]["text_item"]["text"]
        assert last_body["base_info"]["channel_version"] == "2.0.1"
    finally:
        mgr.stop_polling()
        srv.shutdown()
        srv.server_close()


def test_aes_128_ecb_nist_vector() -> None:
    key = bytes.fromhex("2b7e151628aed2a6abf7158809cf4f3c")
    pt = bytes.fromhex("3243f6a8885a308d313198a2e0370734")
    ct = aes_128_ecb_encrypt(pt, key)
    assert len(ct) == 32  # 16 bytes data + 16 bytes PKCS#7 padding
    assert ct[:16].hex() == "3925841d02dc09fbdc118597196a0b32"


def test_weixin_official_send_image_and_file_and_notifier(tmp_path: Path) -> None:
    _MockWeixinIlinkHandler.sent_payloads = []
    _MockWeixinIlinkHandler.upload_requests = []
    _MockWeixinIlinkHandler.cdn_uploads = []
    _MockWeixinIlinkHandler.use_upload_full_url = False

    srv = HTTPServer(("127.0.0.1", 0), _MockWeixinIlinkHandler)
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"
    _MockWeixinIlinkHandler.base_url = base
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    try:
        cfg_mgr = ConfigManager(tmp_path / "config.json")
        cfg_mgr.update(
            {
                "weixin_bot": {
                    "base_url": base,
                    "bot_token": "bot_tok_media",
                    "peer_user_id": "wx_peer@im.wechat",
                    "context_token": "ctx_media_1",
                },
                "notifiers": {"weixin_official": {"enabled": True}},
            }
        )
        mgr = WeixinBotManager(cfg_mgr)
        mgr._cdn_base_url_override = f"{base}/c2c"

        img_path = tmp_path / "poster.png"
        img_bytes = b"\x89PNG\r\n\x1a\n" + b"A" * 50
        img_path.write_bytes(img_bytes)

        doc_path = tmp_path / "设计方案.pdf"
        doc_bytes = b"%PDF-1.4\n" + b"B" * 40
        doc_path.write_bytes(doc_bytes)

        svg_path = tmp_path / "diagram.svg"
        svg_path.write_text("<svg></svg>", encoding="utf-8")

        # 1. Send image via upload_param -> CDN upload -> sendmessage (type=2)
        ok_img, _ = mgr.send_image(img_path)
        assert ok_img is True
        assert _MockWeixinIlinkHandler.upload_requests[-1]["media_type"] == 1
        assert _MockWeixinIlinkHandler.upload_requests[-1]["rawfilemd5"] == hashlib.md5(img_bytes).hexdigest()
        assert _MockWeixinIlinkHandler.cdn_uploads[-1]["content_type"] == "application/octet-stream"
        img_msg = _MockWeixinIlinkHandler.sent_payloads[-1]["msg"]
        assert img_msg["item_list"][0]["type"] == 2
        img_item = img_msg["item_list"][0]["image_item"]
        assert img_item["media"]["encrypt_query_param"] == "enc_dl_param_999"
        assert img_item["media"]["encrypt_type"] == 1
        decoded_hex = base64.b64decode(img_item["media"]["aes_key"]).decode("ascii")
        assert len(decoded_hex) == 32
        assert img_item["mid_size"] == _MockWeixinIlinkHandler.cdn_uploads[-1]["size"]

        # 2. Send file via upload_full_url -> sendmessage (type=4)
        _MockWeixinIlinkHandler.use_upload_full_url = True
        ok_file, _ = mgr.send_file(doc_path)
        assert ok_file is True
        assert _MockWeixinIlinkHandler.upload_requests[-1]["media_type"] == 3
        file_msg = _MockWeixinIlinkHandler.sent_payloads[-1]["msg"]
        assert file_msg["item_list"][0]["type"] == 4
        file_item = file_msg["item_list"][0]["file_item"]
        assert file_item["file_name"] == "设计方案.pdf"
        assert file_item["len"] == str(len(doc_bytes))

        # 3. SVG sent via send_media routes to file_item (type=4), not image_item
        ok_svg, _ = mgr.send_media(svg_path, kind="image", filename="diagram.svg")
        assert ok_svg is True
        assert _MockWeixinIlinkHandler.sent_payloads[-1]["msg"]["item_list"][0]["type"] == 4

        # 4. WeixinOfficialNotifier sends text + image + file
        _MockWeixinIlinkHandler.sent_payloads = []
        notifier = WeixinOfficialNotifier(mgr)
        msg = NotificationMessage(
            task_id="t_media",
            title="图片生成完成",
            status="succeeded",
            instruction="生成海报",
            engines="Codex",
            workdir=str(tmp_path),
            duration_ms=500,
            summary="已生成完成",
            attachments=[
                {"id": "a1", "kind": "image", "filename": "poster.png", "storage_path": str(img_path)},
                {"id": "a2", "kind": "file", "filename": "设计方案.pdf", "storage_path": str(doc_path)},
            ],
        )
        res = asyncio.run(notifier.send(msg, {}))
        assert res.success is True
        assert "1 张图片" in res.detail
        assert "1 个文件" in res.detail
        assert len(_MockWeixinIlinkHandler.sent_payloads) == 3
        assert _MockWeixinIlinkHandler.sent_payloads[0]["msg"]["item_list"][0]["type"] == 1
        assert _MockWeixinIlinkHandler.sent_payloads[1]["msg"]["item_list"][0]["type"] == 2
        assert _MockWeixinIlinkHandler.sent_payloads[2]["msg"]["item_list"][0]["type"] == 4
    finally:
        srv.shutdown()
        srv.server_close()
