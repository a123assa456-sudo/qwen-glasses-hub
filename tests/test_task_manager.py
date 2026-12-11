"""End-to-end TaskManager test using a real Python mock CLI subprocess and notification capture."""

from __future__ import annotations

import asyncio
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

from app.config import ConfigManager
from app.database import Database
from app.notifiers.manager import NotificationManager
from app.qq_bridge import QQClientManager
from app.task_manager import TaskManager


class _CaptureNotifyHandler(BaseHTTPRequestHandler):
    payloads: list[dict[str, Any]] = []

    def log_message(self, format: str, *args: Any) -> None:
        return

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length).decode("utf-8")
        self.payloads.append(json.loads(raw))
        resp = b'{"ok": true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(resp)))
        self.end_headers()
        self.wfile.write(resp)


def test_end_to_end_task_execution_and_notification(tmp_path: Path) -> None:
    _CaptureNotifyHandler.payloads = []
    srv = HTTPServer(("127.0.0.1", 0), _CaptureNotifyHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    try:
        script = tmp_path / "echo_agent.py"
        script.write_text(
            "import sys\nprint('处理结果：已完成 ' + ' '.join(sys.argv[1:]))\n",
            encoding="utf-8",
        )

        cfg_mgr = ConfigManager(tmp_path / "config.json")
        cfg_mgr.update(
            {
                "routing": {"default_workdir": str(tmp_path)},
                "engines": [
                    {
                        "id": "custom_echo",
                        "name": "EchoAgent",
                        "category": "custom",
                        "builtin": False,
                        "enabled": True,
                        "custom_path": sys.executable,
                        "command_template": f"{script} {{prompt}}",
                    }
                ],
                "notifiers": {
                    "windows_toast": {"enabled": False},
                    "custom_webhook": {
                        "enabled": True,
                        "url": f"http://127.0.0.1:{port}/hook",
                    },
                },
            }
        )

        db = Database(tmp_path / "hub.db")
        qq = QQClientManager(cfg_mgr)
        nm = NotificationManager(cfg_mgr, qq)
        tm = TaskManager(cfg_mgr, db, nm)

        async def _run():
            await tm.refresh_detections()
            # Ensure custom_echo is enabled after detection
            cfg = cfg_mgr.get()
            for e in cfg["engines"]:
                if e["id"] == "custom_echo":
                    e["enabled"] = True
            cfg_mgr.update({"engines": cfg["engines"]})

            res = await tm.submit_task(instruction="分析测试文件", source="test", wait_seconds=10)
            assert res["accepted"] is True
            assert res["completed"] is True
            assert res["status"] == "succeeded"
            # Wait briefly for async notify delivery
            await asyncio.sleep(0.3)
            return db.get_task(res["task_id"])

        task_row = asyncio.run(_run())
        assert task_row is not None
        assert task_row["status"] == "succeeded"
        assert "处理结果：已完成" in task_row["summary_text"]
        assert len(_CaptureNotifyHandler.payloads) == 1
        assert "处理结果：已完成" in _CaptureNotifyHandler.payloads[0]["summary"]
        assert len(task_row["notify_logs"]) == 1
        assert task_row["notify_logs"][0]["success"] is True
    finally:
        srv.shutdown()
        srv.server_close()


def test_codex_preset_argv_omits_unsupported_ask_for_approval() -> None:
    from app.executors.presets import build_execution_spec

    spec = build_execution_spec(
        {"id": "codex", "name": "OpenAI Codex", "approval_mode": "workspace-write"},
        "codex.exe",
        "检查一下",
        ".",
    )
    assert spec.args[:6] == ["exec", "--sandbox", "workspace-write", "--skip-git-repo-check", "--color", "never"]
    assert "--ask-for-approval" not in spec.args
    assert spec.args[-1] == "检查一下"


def test_task_manager_captures_image_and_file_and_notifies_weixin(tmp_path: Path, monkeypatch) -> None:
    import urllib.parse
    from app.weixin_bot import WeixinBotManager

    monkeypatch.setenv("QWEN_HUB_DATA_DIR", str(tmp_path / "hub_data"))

    sent_msgs: list[dict[str, Any]] = []

    class _WxMockHandler(BaseHTTPRequestHandler):
        base_url: str = ""

        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            length = int(self.headers.get("Content-Length", "0") or "0")
            raw = self.rfile.read(length) if length > 0 else b""
            if parsed.path == "/c2c/upload":
                self.send_response(200)
                self.send_header("x-encrypted-param", "wx_enc_param")
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"OK")
                return
            body = json.loads(raw.decode("utf-8") if raw else "{}")
            if parsed.path == "/ilink/bot/getuploadurl":
                resp = json.dumps({"ret": 0, "upload_param": "up_1"}).encode("utf-8")
            elif parsed.path == "/ilink/bot/sendmessage":
                sent_msgs.append(body)
                resp = json.dumps({"ret": 0}).encode("utf-8")
            else:
                resp = b"{}"
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(resp)))
            self.end_headers()
            self.wfile.write(resp)

    srv = HTTPServer(("127.0.0.1", 0), _WxMockHandler)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    try:
        workdir = tmp_path / "work"
        workdir.mkdir()
        script = tmp_path / "gen_agent.py"
        script.write_text(
            (
                "from pathlib import Path\n"
                "img = Path('huawei_vr.png')\n"
                "img.write_bytes(b'\\x89PNG\\r\\n\\x1a\\n' + b'X' * 32)\n"
                "doc = Path('spec.pdf')\n"
                "doc.write_bytes(b'%PDF-1.4\\nhello')\n"
                "print('已生成华为 VR 概念海报和说明书。')\n"
                "print(f'ATTACHMENT: {img.resolve()}')\n"
            ),
            encoding="utf-8",
        )

        cfg_mgr = ConfigManager(tmp_path / "config.json")
        cfg_mgr.update(
            {
                "routing": {"default_workdir": str(workdir)},
                "engines": [
                    {
                        "id": "custom_gen",
                        "name": "GenAgent",
                        "category": "custom",
                        "builtin": False,
                        "enabled": True,
                        "custom_path": sys.executable,
                        "command_template": f"{script} {{prompt}}",
                    }
                ],
                "weixin_bot": {
                    "base_url": base,
                    "bot_token": "tok_e2e",
                    "peer_user_id": "peer@im.wechat",
                    "context_token": "ctx_e2e",
                },
                "notifiers": {
                    "windows_toast": {"enabled": False},
                    "weixin_official": {"enabled": True},
                },
            }
        )

        db = Database(tmp_path / "hub.db")
        qq = QQClientManager(cfg_mgr)
        wx = WeixinBotManager(cfg_mgr)
        wx._cdn_base_url_override = f"{base}/c2c"
        nm = NotificationManager(cfg_mgr, qq, weixin_bot=wx)
        tm = TaskManager(cfg_mgr, db, nm)

        async def _run():
            await tm.refresh_detections()
            cfg = cfg_mgr.get()
            for e in cfg["engines"]:
                if e["id"] == "custom_gen":
                    e["enabled"] = True
            cfg_mgr.update({"engines": cfg["engines"]})
            res = await tm.submit_task(instruction="帮我生成华为VR海报", source="glasses_mcp", wait_seconds=10)
            await asyncio.sleep(0.3)
            return res, db.get_task(res["task_id"])

        res, task_row = asyncio.run(_run())
        assert res["completed"] is True
        assert len(res["attachments"]) == 2
        assert task_row is not None
        assert "ATTACHMENT:" not in task_row["summary_text"]
        assert "已生成华为 VR 概念海报" in task_row["summary_text"]

        att_names = {a["filename"] for a in task_row["attachments"]}
        assert att_names == {"huawei_vr.png", "spec.pdf"}

        # WeChat received 1 text + 1 image (type=2) + 1 file (type=4)
        assert len(sent_msgs) == 3
        types = [m["msg"]["item_list"][0]["type"] for m in sent_msgs]
        assert types == [1, 2, 4]
    finally:
        srv.shutdown()
        srv.server_close()


def test_agy_preset_argv_uses_stream_json_and_yolo() -> None:
    from app.executors.presets import build_execution_spec

    spec_yolo = build_execution_spec(
        {"id": "agy", "name": "Antigravity", "approval_mode": "yolo"},
        "agy.exe",
        "写个游戏",
        ".",
    )
    assert spec_yolo.output_parser == "agy_stream_json"
    assert spec_yolo.timeout_seconds == 600
    assert spec_yolo.args == [
        "-p",
        "写个游戏",
        "--dangerously-skip-permissions",
        "--output-format",
        "stream-json",
    ]

    spec_auto = build_execution_spec(
        {"id": "agy", "name": "Antigravity", "approval_mode": "auto", "timeout_seconds": 900},
        "agy.exe",
        "检查代码",
        ".",
    )
    assert spec_auto.output_parser == "agy_stream_json"
    assert spec_auto.timeout_seconds == 900
    assert "--mode" in spec_auto.args and "auto" in spec_auto.args
    assert "--output-format" in spec_auto.args

    spec_custom_fmt = build_execution_spec(
        {"id": "agy", "name": "Antigravity", "approval_mode": "yolo", "extra_args": "--output-format text"},
        "agy.exe",
        "hello",
        ".",
    )
    assert spec_custom_fmt.output_parser == ""
    assert spec_custom_fmt.args.count("--output-format") == 1


def test_agy_stream_json_runner_normal_and_timeout(tmp_path: Path) -> None:
    from app.executors.base import ExecutionSpec
    from app.executors.runner import run_execution

    normal_script = tmp_path / "mock_agy_ok.py"
    normal_script.write_text(
        (
            "import json\n"
            "big_payload = 'A' * 75000\n"
            "events = [\n"
            "    {'event': 'init', 'conversation_id': '12345678-abcd-0000'},\n"
            "    {'event': 'step_update', 'step_update': {'step_index': 1, 'state': 'ACTIVE', 'step_type': 'tool', 'tool_name': 'write_to_file', 'tool_info': {'name': 'write_to_file', 'parameters': {'Path': 'E:/work/index.html', 'Content': big_payload}}}},\n"
            "    {'event': 'step_update', 'step_update': {'step_index': 1, 'state': 'DONE', 'step_type': 'tool', 'tool_name': 'write_to_file', 'duration_seconds': 1.2}},\n"
            "    {'event': 'step_update', 'step_update': {'step_index': 2, 'state': 'ACTIVE', 'step_type': 'agent_response', 'text_delta': '已生成游戏。'}},\n"
            "    {'event': 'result', 'result': {'status': 'SUCCESS', 'response': '已生成游戏并保存完成。'}},\n"
            "]\n"
            "for ev in events:\n"
            "    print(json.dumps(ev, ensure_ascii=False), flush=True)\n"
        ),
        encoding="utf-8",
    )

    live_lines: list[tuple[str, str]] = []

    async def _on_line(stream: str, line: str) -> None:
        live_lines.append((stream, line))

    new_workdir = tmp_path / "auto_created_ws"
    spec_ok = ExecutionSpec(
        engine_id="agy",
        engine_name="Antigravity",
        executable=sys.executable,
        args=[str(normal_script)],
        workdir=str(new_workdir),
        timeout_seconds=10,
        output_parser="agy_stream_json",
    )
    res_ok = asyncio.run(run_execution(spec_ok, on_line=_on_line))
    assert new_workdir.is_dir()
    assert res_ok.status == "succeeded"
    assert res_ok.stdout_text == "已生成游戏并保存完成。"
    assert "{" not in res_ok.stdout_text
    assert any("调用工具: write_to_file" in ln for _, ln in live_lines)
    assert any("工具完成: write_to_file" in ln for _, ln in live_lines)

    timeout_script = tmp_path / "mock_agy_hang.py"
    timeout_script.write_text(
        (
            "import json, time\n"
            "print(json.dumps({'event': 'init', 'conversation_id': 'deadbeef-0000'}), flush=True)\n"
            "print(json.dumps({'event': 'step_update', 'step_update': {'step_index': 1, 'state': 'ACTIVE', 'step_type': 'tool', 'tool_name': 'run_command', 'tool_info': {'parameters': {'CommandLine': 'cloudflared tunnel'}}}}), flush=True)\n"
            "time.sleep(10)\n"
        ),
        encoding="utf-8",
    )
    spec_to = ExecutionSpec(
        engine_id="agy",
        engine_name="Antigravity",
        executable=sys.executable,
        args=[str(timeout_script)],
        workdir=str(new_workdir),
        timeout_seconds=1,
        output_parser="agy_stream_json",
    )
    res_to = asyncio.run(run_execution(spec_to))
    assert res_to.status == "timeout"
    assert "已执行进度（截至终止前）" in res_to.stdout_text
    assert "run_command" in res_to.summary_text
    assert "无文本输出" not in res_to.summary_text
