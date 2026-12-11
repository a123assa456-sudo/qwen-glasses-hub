"""Tests for dual-port isolation, auth, HTTP dispatch, OpenAPI, MCP, and OpenAI compat."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from starlette.testclient import TestClient

from app.config import ConfigManager
from app.database import Database
from app.notifiers.manager import NotificationManager
from app.qq_bridge import QQClientManager
from app.server import create_gateway_app, create_ui_app
from app.task_manager import TaskManager
from app.tunnel import TunnelManager


def _build_apps(tmp_path: Path):
    mock_cli = tmp_path / "mock_cli.py"
    mock_cli.write_text("import sys; print('CLI_OK:' + ' '.join(sys.argv[1:]))", encoding="utf-8")

    cfg_mgr = ConfigManager(tmp_path / "config.json")
    cfg_mgr.update(
        {
            "server": {"api_token": "tok_secret_123", "auth_enabled": True},
            "routing": {"default_workdir": str(tmp_path)},
            "engines": [
                {
                    "id": "custom_mock",
                    "name": "MockCLI",
                    "category": "custom",
                    "builtin": False,
                    "enabled": True,
                    "custom_path": sys.executable,
                    "command_template": f"{mock_cli} {{prompt}}",
                }
            ],
            "notifiers": {"windows_toast": {"enabled": False}},
        }
    )
    db = Database(tmp_path / "hub.db")
    qq = QQClientManager(cfg_mgr)
    tunnel = TunnelManager()
    nm = NotificationManager(cfg_mgr, qq)
    tm = TaskManager(cfg_mgr, db, nm)
    tm.refresh_detections_sync()

    # Re-enable custom_mock after detection confirms python executable works
    cfg = cfg_mgr.get()
    for e in cfg["engines"]:
        if e["id"] == "custom_mock":
            e["enabled"] = True
    cfg_mgr.update({"engines": cfg["engines"]})

    gw_app = create_gateway_app(cfg_mgr, tm, tunnel)
    ui_app = create_ui_app(cfg_mgr, tm, tunnel, qq)
    return gw_app, ui_app, cfg_mgr


def test_gateway_auth_and_port_isolation(tmp_path: Path) -> None:
    gw_app, ui_app, _ = _build_apps(tmp_path)
    gw = TestClient(gw_app)
    ui = TestClient(ui_app)

    assert gw.get("/health").status_code == 200
    # Gateway must NOT expose admin/config/qq endpoints
    assert gw.get("/api/settings").status_code == 404
    assert gw.get("/api/qq/status").status_code == 404

    # Unauthorized dispatch rejected
    r_unauth = gw.post("/api/v1/glasses/dispatch", json={"instruction": "hi"})
    assert r_unauth.status_code == 401

    # Authorized dispatch works with tolerant field names
    r_ok = gw.post(
        "/api/v1/glasses/dispatch",
        headers={"Authorization": "Bearer tok_secret_123"},
        json={"query": "检查测试项目", "wait_seconds": 5},
    )
    assert r_ok.status_code == 200
    data = r_ok.json()
    assert data["accepted"] is True
    assert "CLI_OK" in data["reply"]

    # Local UI serves HTML and status
    assert ui.get("/").status_code == 200
    assert ui.get("/api/status").status_code == 200
    assert ui.get("/api/qq/status").status_code == 200


def test_openapi_mcp_and_openai_compat(tmp_path: Path) -> None:
    gw_app, _, _ = _build_apps(tmp_path)
    gw = TestClient(gw_app)
    headers = {"Authorization": "Bearer tok_secret_123"}

    # OpenAPI
    oa = gw.get("/api/v1/glasses/openapi.json")
    assert oa.status_code == 200
    assert "/api/v1/glasses/dispatch" in oa.json()["paths"]

    # MCP initialize + tools/list + tools/call
    r_init = gw.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert r_init.status_code == 200
    assert r_init.json()["result"]["serverInfo"]["name"] == "qwen-glasses-hub"

    r_list = gw.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    tool_defs = r_list.json()["result"]["tools"]
    tools = [t["name"] for t in tool_defs]
    assert tools == ["dispatch_cli_task"]
    assert tool_defs[0]["inputSchema"].get("required", []) == []

    # Empty debug probe from device.qianwen.com must succeed without required-param failure
    r_debug = gw.post(
        "/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 21,
            "method": "tools/call",
            "params": {"name": "dispatch_cli_task", "arguments": {}},
        },
    )
    assert r_debug.status_code == 200
    assert r_debug.json()["result"]["isError"] is False
    debug_payload = json.loads(r_debug.json()["result"]["content"][0]["text"])
    assert debug_payload["accepted"] is True
    assert debug_payload["debug_probe"] is True
    assert "连接正常" in debug_payload["message"]

    r_call = gw.post(
        "/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "dispatch_cli_task", "arguments": {"instruction": "mcp任务", "wait_seconds": 5}},
        },
    )
    assert r_call.status_code == 200
    payload = json.loads(r_call.json()["result"]["content"][0]["text"])
    assert payload["accepted"] is True

    # OpenAI compatible /v1/models & /v1/chat/completions
    r_models = gw.get("/v1/models", headers=headers)
    assert r_models.status_code == 200
    assert r_models.json()["data"][0]["id"] == "qwen-glasses-hub"

    r_chat = gw.post(
        "/v1/chat/completions",
        headers=headers,
        json={"model": "qwen-glasses-hub", "messages": [{"role": "user", "content": "你好电脑"}], "wait_seconds": 5},
    )
    assert r_chat.status_code == 200
    assert "CLI_OK" in r_chat.json()["choices"][0]["message"]["content"]


def test_consumer_automation_and_logs_endpoints(tmp_path: Path) -> None:
    _, ui_app, _ = _build_apps(tmp_path)
    ui = TestClient(ui_app)

    r_sync = ui.post(
        "/api/glasses/sync-prompts",
        json={
            "rules": [
                {
                    "id": "r_test",
                    "name": "测试提示词",
                    "enabled": True,
                    "match_type": "contains",
                    "keywords": "帮我看下",
                    "prompt_template": "{instruction}",
                }
            ]
        },
    )
    assert r_sync.status_code == 200
    assert "帮我看下" in r_sync.json()["system_prompt"]

    r_logs = ui.get("/api/system/logs")
    assert r_logs.status_code == 200
    assert "detection_logs" in r_logs.json()

    # Reject non-http URLs in open-url
    r_bad_url = ui.post("/api/system/open-url", json={"url": "file:///C:/Windows/System32/cmd.exe"})
    assert r_bad_url.status_code == 400


def test_qwen_device_platform_mcp_json_and_skill_zip(tmp_path: Path) -> None:
    import io
    import zipfile

    gw_app, ui_app, _ = _build_apps(tmp_path)
    gw = TestClient(gw_app)
    ui = TestClient(ui_app)

    # 1. Verify /api/wizard returns device.qianwen.com-compatible mcpServers JSON
    r_wiz = ui.get("/api/wizard")
    assert r_wiz.status_code == 200
    wiz = r_wiz.json()
    mcp_json = wiz["mcp_import_json"]
    assert "mcpServers" in mcp_json
    srv = mcp_json["mcpServers"]["qwen-glasses-pc"]
    assert srv["type"] == "streamableHttp"
    assert srv["url"].endswith("/mcp")
    assert srv["headers"]["Authorization"] == "Bearer tok_secret_123"

    # 2. Verify /api/wizard/skill-package.zip contains qwen-pc-assistant/SKILL.md with lightweight forwarding prompt
    r_zip = ui.get("/api/wizard/skill-package.zip")
    assert r_zip.status_code == 200
    with zipfile.ZipFile(io.BytesIO(r_zip.content), "r") as zf:
        names = zf.namelist()
        assert "qwen-pc-assistant/SKILL.md" in names
        md = zf.read("qwen-pc-assistant/SKILL.md").decode("utf-8")
        assert md.startswith("---\nname: ")
        assert "\ndescription: " in md
        assert "眼镜仅转交" in md
        assert "dispatch_cli_task" in md
        assert "严禁自行编造" in md

    # 2b. Verify mark-configured-url and tunnel_url_changed drift detection
    r_mark = ui.post("/api/glasses/mark-configured-url", json={"url": "https://old-tunnel.trycloudflare.com/"})
    assert r_mark.status_code == 200
    assert r_mark.json()["last_configured_url"] == "https://old-tunnel.trycloudflare.com"
    r_mark_cur = ui.post("/api/glasses/mark-configured-url", json={})
    assert r_mark_cur.status_code == 200
    # When public_url is an https:// URL different from last_configured_url, tunnel_url_changed is True
    cfg_mgr = ui_app  # check via /api/settings + /api/status
    ui.put("/api/settings", json={"server": {"public_base_url": "https://new-tunnel.trycloudflare.com"}})
    ui.post("/api/glasses/mark-configured-url", json={"url": "https://old-tunnel.trycloudflare.com"})
    st_drift = ui.get("/api/status").json()
    assert st_drift["tunnel_url_changed"] is True
    ui.post("/api/glasses/mark-configured-url", json={"url": "https://new-tunnel.trycloudflare.com"})
    st_synced = ui.get("/api/status").json()
    assert st_synced["tunnel_url_changed"] is False

    # 3. Verify Gateway supports ?apiKey=<token> for stateless MCP auth & task parameter
    r_gw = gw.post(
        "/mcp?apiKey=tok_secret_123",
        json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
    )
    assert r_gw.status_code == 200
    assert r_gw.json()["result"]["serverInfo"]["name"] == "qwen-glasses-hub"

    r_mcp_task = gw.post(
        "/mcp?apiKey=tok_secret_123",
        json={
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "dispatch_cli_task", "arguments": {"task": "口信转发测试", "wait_seconds": 5}},
        },
    )
    assert r_mcp_task.status_code == 200
    mcp_res = json.loads(r_mcp_task.json()["result"]["content"][0]["text"])
    assert mcp_res["accepted"] is True
    assert "message" in mcp_res


def test_glasses_voice_connection_test_lifecycle(tmp_path: Path) -> None:
    from app.config import ConfigManager
    from app.database import Database
    from app.notifiers.manager import NotificationManager
    from app.qq_bridge import QQClientManager
    from app.server import create_gateway_app, create_ui_app
    from app.task_manager import TaskManager
    from app.tunnel import TunnelManager

    cfg_mgr = ConfigManager(tmp_path / "config.json")
    cfg_mgr.update({"server": {"api_token": "tok_test_voice", "auth_enabled": True}})
    db = Database(tmp_path / "hub.db")
    qq = QQClientManager(cfg_mgr)
    tunnel = TunnelManager()
    nm = NotificationManager(cfg_mgr, qq)
    tm = TaskManager(cfg_mgr, db, nm)

    gw = TestClient(create_gateway_app(cfg_mgr, tm, tunnel))
    ui = TestClient(create_ui_app(cfg_mgr, tm, tunnel, qq))

    # Initially disconnected
    st0 = ui.get("/api/status").json()
    assert st0["glasses"]["connected"] is False

    # Start voice connection test
    r_start = ui.post("/api/glasses/connection-test/start")
    assert r_start.status_code == 200
    code = r_start.json()["code"]
    assert len(code) == 3

    # Convert digits to Chinese spoken form to test ASR normalization
    cn_map = str.maketrans("0123456789", "零一二三四五六七八九")
    spoken = f"电脑助手测试连接{code.translate(cn_map)}"

    # Even with zero CLIs installed/enabled, voice connection test succeeds immediately
    r_disp = gw.post(
        "/api/v1/glasses/dispatch",
        headers={"Authorization": "Bearer tok_test_voice"},
        json={"task": spoken},
    )
    assert r_disp.status_code == 200
    disp = r_disp.json()
    assert disp["accepted"] is True
    assert disp["test_passed"] is True
    assert "连接测试成功" in disp["message"]

    # Status now reflects connected & passed
    t_st = ui.get("/api/glasses/connection-test/status").json()
    assert t_st["status"] == "passed"
    st1 = ui.get("/api/status").json()
    assert st1["glasses"]["connected"] is True

    # Chat history recorded the test turn
    tasks = ui.get("/api/tasks").json()["tasks"]
    assert any(t["source"] == "glasses_test" for t in tasks)

    # Reset works
    ui.post("/api/glasses/disconnect")
    st2 = ui.get("/api/status").json()
    assert st2["glasses"]["connected"] is False


def test_single_glasses_wake_prompt_and_unsolicited_connection_test(tmp_path: Path) -> None:
    import io
    import zipfile

    gw_app, ui_app, _ = _build_apps(tmp_path)
    gw = TestClient(gw_app)
    ui = TestClient(ui_app)
    headers = {"Authorization": "Bearer tok_secret_123"}

    # Sync custom single wake prompt on glasses side (decoupled from PC routing rules)
    r_sync = ui.post(
        "/api/glasses/sync-prompts",
        json={"wake_name": "公司电脑", "trigger_aliases": "呼叫电脑,找电脑"},
    )
    assert r_sync.status_code == 200
    sync_data = r_sync.json()
    assert sync_data["wake_name"] == "公司电脑"

    r_zip = ui.get("/api/wizard/skill-package.zip")
    assert r_zip.status_code == 200
    with zipfile.ZipFile(io.BytesIO(r_zip.content), "r") as zf:
        md = zf.read("qwen-pc-assistant/SKILL.md").decode("utf-8")
    assert "name: 公司电脑" in md
    assert "呼叫电脑" in md
    assert "找电脑" in md
    assert "静默重试一次" in md
    assert "严禁自行编造" in md
    assert "检查代码" not in md

    # Voice connection test uses updated wake_name
    r_start = ui.post("/api/glasses/connection-test/start")
    assert r_start.status_code == 200
    assert r_start.json()["phrase"].startswith("公司电脑，测试连接 ")

    # Even after closing test modal (cancel), saying "测试连接" still fast-replies without running CLI
    ui.post("/api/glasses/connection-test/cancel")
    r_unsolicited = gw.post(
        "/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 99,
            "method": "tools/call",
            "params": {"name": "dispatch_cli_task", "arguments": {"task": "公司电脑测试连接888"}},
        },
    )
    assert r_unsolicited.status_code == 200
    res_json = json.loads(r_unsolicited.json()["result"]["content"][0]["text"])
    assert res_json["accepted"] is True
    assert res_json["completed"] is True
    assert res_json["test_passed"] is True
    assert "连接测试成功" in res_json["message"]
    assert "CLI_OK" not in res_json["message"]


def test_task_attachments_and_weixin_media_endpoints(tmp_path: Path, monkeypatch) -> None:
    import base64
    import threading
    import urllib.parse
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from app.weixin_bot import WeixinBotManager

    monkeypatch.setenv("QWEN_HUB_DATA_DIR", str(tmp_path / "hub_data"))

    sent_wx: list[dict] = []

    class _WxMock(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def do_POST(self):
            parsed = urllib.parse.urlsplit(self.path)
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw = self.rfile.read(length) if length > 0 else b""
            if parsed.path == "/c2c/upload":
                self.send_response(200)
                self.send_header("x-encrypted-param", "dl_p_1")
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"OK")
                return
            body = json.loads(raw.decode("utf-8") if raw else "{}")
            if parsed.path == "/ilink/bot/getuploadurl":
                resp = json.dumps({"ret": 0, "upload_param": "up_p_1"}).encode("utf-8")
            elif parsed.path == "/ilink/bot/sendmessage":
                sent_wx.append(body)
                resp = json.dumps({"ret": 0}).encode("utf-8")
            else:
                resp = b"{}"
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)

    srv = HTTPServer(("127.0.0.1", 0), _WxMock)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    try:
        _, ui_app, cfg_mgr = _build_apps(tmp_path)
        cfg_mgr.update(
            {
                "weixin_bot": {
                    "base_url": base,
                    "bot_token": "tok_srv",
                    "peer_user_id": "peer@im.wechat",
                    "context_token": "ctx_srv",
                }
            }
        )
        # Re-create UI app with configured WeixinBotManager pointing to mock server
        from app.database import Database
        from app.notifiers.manager import NotificationManager
        from app.qq_bridge import QQClientManager
        from app.task_manager import TaskManager
        from app.tunnel import TunnelManager

        db = Database(tmp_path / "hub2.db")
        qq = QQClientManager(cfg_mgr)
        tunnel = TunnelManager()
        wx = WeixinBotManager(cfg_mgr)
        wx._cdn_base_url_override = f"{base}/c2c"
        nm = NotificationManager(cfg_mgr, qq, weixin_bot=wx)
        tm = TaskManager(cfg_mgr, db, nm)
        tm.refresh_detections_sync()
        cfg = cfg_mgr.get()
        for e in cfg["engines"]:
            if e["id"] == "custom_mock":
                e["enabled"] = True
        cfg_mgr.update({"engines": cfg["engines"]})
        ui = TestClient(create_ui_app(cfg_mgr, tm, tunnel, qq, weixin_bot=wx))

        raw_img = b"\x89PNG\r\n\x1a\n" + b"Z" * 24
        b64_img = base64.b64encode(raw_img).decode("ascii")

        # 1. Simulate task with base64 input attachment and Chinese filename
        r_sim = ui.post(
            "/api/simulate",
            json={
                "instruction": "",
                "wait_seconds": 5,
                "attachments": [
                    {"filename": "参考图.png", "mime_type": "image/png", "data_base64": b64_img}
                ],
            },
        )
        assert r_sim.status_code == 200
        sim_data = r_sim.json()
        assert sim_data["accepted"] is True
        assert len(sim_data["attachments"]) >= 1
        att = sim_data["attachments"][0]
        assert att["filename"] == "参考图.png"

        # 2. Inline fetch vs download fetch with RFC 5987 Content-Disposition
        r_inline = ui.get(att["url"])
        assert r_inline.status_code == 200
        assert r_inline.content == raw_img
        assert "inline" in r_inline.headers.get("content-disposition", "")

        r_dl = ui.get(att["download_url"])
        assert r_dl.status_code == 200
        assert r_dl.content == raw_img
        disp = r_dl.headers.get("content-disposition", "")
        assert "attachment" in disp
        assert "filename*=UTF-8''" in disp

        # 3. Resend task attachment to WeChat
        r_wx_att = ui.post(f"/api/tasks/{sim_data['task_id']}/attachments/{att['id']}/send-weixin")
        assert r_wx_att.status_code == 200
        assert r_wx_att.json()["ok"] is True

        # 4. Direct media send endpoint
        r_wx_direct = ui.post(
            "/api/weixin/send-media",
            json={
                "filename": "直接发送.pdf",
                "mime_type": "application/pdf",
                "data_base64": base64.b64encode(b"%PDF-1.4\ntest").decode("ascii"),
            },
        )
        assert r_wx_direct.status_code == 200
        assert r_wx_direct.json()["ok"] is True
        assert [m["msg"]["item_list"][0]["type"] for m in sent_wx] == [2, 4]
    finally:
        srv.shutdown()
        srv.server_close()
