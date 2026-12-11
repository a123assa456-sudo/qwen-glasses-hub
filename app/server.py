"""Dual-port ASGI servers: isolated Gateway Server (exposed via tunnel) and Local UI/Admin Server (127.0.0.1 only)."""

from __future__ import annotations

import asyncio
import json
import mimetypes
import os
import socket
import subprocess
import urllib.parse
import uuid
import webbrowser
from pathlib import Path
from typing import Any, Callable

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from app.attachments import decode_base64_payload, sanitize_filename
from app.autostart import is_autostart_enabled, set_autostart
from app.cli_detector import get_last_detection_logs
from app.config import ConfigManager, generate_token
from app.dialogs import pick_directory, pick_file
from app.paths import get_app_root, get_artifacts_dir, get_logs_dir, get_static_dir
from app.protocols.mcp_server import McpHandler
from app.protocols.openai_compat import handle_chat_completions, handle_list_models
from app.protocols.openapi_gen import build_openapi_schema, build_recommended_system_prompt
from app.protocols.qwen_skill_pkg import (
    build_api_markdown_doc,
    build_mcp_import_json,
    build_skill_markdown,
    build_skill_zip_bytes,
)
from app.qq_bridge import QQClientManager
from app.router import route_instruction
from app.support_review_bridge import (
    NOTICE_ID_RE,
    proxy_review_request,
    send_proactive_wechat,
)
from app.task_manager import TaskManager
from app.tunnel import TunnelManager
from app.weixin_bot import WeixinBotManager


_BLOCKED_PUBLIC_EXTENSIONS = {
    ".ps1",
    ".py",
    ".bat",
    ".cmd",
    ".sh",
    ".env",
    ".key",
    ".pem",
    ".pfx",
    ".db",
    ".sqlite",
    ".log",
}


def get_lan_ip() -> str:
    """Best-effort detection of LAN IPv4 address."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("223.5.5.5", 80))
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


def _extract_dispatch_payload(body: dict[str, Any]) -> tuple[str, str, str, list[str] | None, float]:
    """Tolerantly extract instruction & optional fields from various Qwen/webhook payload formats."""
    params = body.get("parameters") if isinstance(body.get("parameters"), dict) else {}
    merged = {**body, **params}

    instruction = ""
    for key in ("task", "instruction", "message", "query", "prompt", "text", "content", "input"):
        val = merged.get(key)
        if isinstance(val, str) and val.strip():
            instruction = val.strip()
            break

    keyword = str(merged.get("keyword", "") or "").strip()
    workdir = str(merged.get("workdir", "") or "").strip()
    raw_engines = merged.get("engine_ids") or merged.get("engines")
    engine_ids: list[str] | None = None
    if isinstance(raw_engines, list):
        engine_ids = [str(x) for x in raw_engines if str(x).strip()]
    wait_seconds = float(merged.get("wait_seconds", 0) or 0)
    return instruction, keyword, workdir, engine_ids, wait_seconds


def create_gateway_app(
    config: ConfigManager,
    task_manager: TaskManager,
    tunnel_manager: TunnelManager,
) -> Starlette:
    """Create the Glasses Gateway ASGI app (safe to expose via tunnel)."""
    mcp_handler = McpHandler(task_manager)

    def _is_authorized(request: Request) -> bool:
        srv_cfg = config.get().get("server", {})
        if not srv_cfg.get("auth_enabled", True):
            return True
        expected = str(srv_cfg.get("api_token", "")).strip()
        if not expected:
            return True
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer ") and auth[7:].strip() == expected:
            return True
        if request.headers.get("x-api-key", "").strip() == expected:
            return True
        if request.query_params.get("token", "").strip() == expected:
            return True
        if request.query_params.get("apiKey", "").strip() == expected:
            return True
        return False

    def _effective_base_url(request: Request) -> str:
        t_status = tunnel_manager.get_status()
        if t_status.get("public_url"):
            return str(t_status["public_url"]).rstrip("/")
        pub = str(config.get().get("server", {}).get("public_base_url", "")).strip()
        if pub:
            return pub.rstrip("/")
        return str(request.base_url).rstrip("/")

    def _sync_configured_url(request: Request) -> None:
        eff = _effective_base_url(request)
        if eff.startswith("https://"):
            prev = str(config.get().get("glasses", {}).get("last_configured_url", "")).strip().rstrip("/")
            if prev != eff:
                config.update({"glasses": {"last_configured_url": eff}})

    async def health(request: Request) -> JSONResponse:
        return JSONResponse({"ok": True, "service": "qwen-glasses-hub-gateway"})

    async def dispatch(request: Request) -> JSONResponse:
        if not _is_authorized(request):
            return JSONResponse({"accepted": False, "reply": "鉴权失败，请检查 Token。"}, status_code=401)
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"accepted": False, "reply": "请求体不是有效 JSON"}, status_code=400)
        if not isinstance(body, dict):
            return JSONResponse({"accepted": False, "reply": "JSON 根对象必须是字典"}, status_code=400)

        instruction, keyword, workdir, engine_ids, wait_seconds = _extract_dispatch_payload(body)
        res = await task_manager.submit_task(
            instruction=instruction,
            source="glasses_http",
            keyword=keyword,
            workdir=workdir,
            engine_ids=engine_ids,
            metadata={"raw_body": body},
            wait_seconds=wait_seconds,
        )
        if res.get("accepted"):
            _sync_configured_url(request)
        return JSONResponse({**res, "message": res.get("reply", "")})

    async def get_task(request: Request) -> JSONResponse:
        if not _is_authorized(request):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        tid = request.path_params["task_id"]
        task = task_manager.db.get_task(tid)
        if not task:
            return JSONResponse({"error": "Task not found"}, status_code=404)
        return JSONResponse(task)

    async def openapi_schema(request: Request) -> JSONResponse:
        srv_cfg = config.get().get("server", {})
        schema = build_openapi_schema(_effective_base_url(request), auth_enabled=bool(srv_cfg.get("auth_enabled", True)))
        return JSONResponse(schema)

    async def mcp_http(request: Request) -> Response:
        if not _is_authorized(request):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        resp = await mcp_handler.handle_streamable_http(request)
        if resp.status_code == 200:
            _sync_configured_url(request)
        return resp

    async def mcp_sse(request: Request) -> Response:
        if not _is_authorized(request):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        return await mcp_handler.handle_sse(request)

    async def mcp_messages(request: Request) -> Response:
        if not _is_authorized(request):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        return await mcp_handler.handle_sse_message(request)

    async def v1_models(request: Request) -> Response:
        if not _is_authorized(request):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        return await handle_list_models(request)

    async def v1_chat(request: Request) -> Response:
        if not _is_authorized(request):
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        return await handle_chat_completions(request, task_manager)

    async def support_review_js(request: Request) -> Response:
        js_path = get_static_dir() / "support_review.js"
        if not js_path.is_file():
            return JSONResponse({"error": "Review frontend missing"}, status_code=404)
        return FileResponse(
            str(js_path),
            media_type="text/javascript; charset=utf-8",
            headers={
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
            },
        )

    async def support_review_page(request: Request) -> Response:
        nid = str(request.path_params.get("notice_id") or "")
        if not NOTICE_ID_RE.fullmatch(nid):
            return JSONResponse({"error": "审核通知标识无效"}, status_code=400)
        html_path = get_static_dir() / "support_review.html"
        if not html_path.is_file():
            return JSONResponse({"error": "Review frontend missing"}, status_code=404)
        return FileResponse(
            str(html_path),
            media_type="text/html; charset=utf-8",
            headers={
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": (
                    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                    "frame-ancestors 'none'; base-uri 'self'"
                ),
            },
        )

    async def support_review_api_get(request: Request) -> Response:
        nid = str(request.path_params.get("notice_id") or "")
        auth = request.headers.get("authorization", "")
        status, raw, ctype = await asyncio.to_thread(
            proxy_review_request, config, nid, "GET", None, auth, None
        )
        return Response(
            content=raw,
            status_code=status,
            media_type=ctype,
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    async def support_review_api_post(request: Request) -> Response:
        nid = str(request.path_params.get("notice_id") or "")
        action = str(request.path_params.get("action") or "")
        auth = request.headers.get("authorization", "")
        body = await request.body()
        status, raw, ctype = await asyncio.to_thread(
            proxy_review_request, config, nid, "POST", action, auth, body
        )
        return Response(
            content=raw,
            status_code=status,
            media_type=ctype,
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    def _resolve_public_pages_root() -> Path:
        default_workdir = str(config.get().get("routing", {}).get("default_workdir", "") or "").strip()
        if default_workdir:
            wd = Path(default_workdir).expanduser()
            if wd.is_dir():
                return (wd.resolve() / "public_pages").resolve()
        return (get_app_root() / "workspace" / "public_pages").resolve()

    def _serve_public_file(target: Path) -> Response:
        mime, _ = mimetypes.guess_type(str(target))
        media_type = mime or "application/octet-stream"
        if media_type.startswith("text/") or media_type in {
            "application/javascript",
            "application/json",
            "image/svg+xml",
        }:
            media_type = f"{media_type}; charset=utf-8"
        return FileResponse(
            str(target),
            media_type=media_type,
            headers={
                "Cache-Control": "no-cache",
                "Referrer-Policy": "no-referrer",
                "X-Content-Type-Options": "nosniff",
            },
        )

    async def public_pages_root(request: Request) -> Response:
        root = _resolve_public_pages_root()
        idx = (root / "index.html").resolve()
        if idx.is_file() and idx.is_relative_to(root):
            return _serve_public_file(idx)
        return Response(
            "<!DOCTYPE html><html lang='zh-CN'><meta charset='utf-8'><title>页面访问提示</title>"
            "<body><p>请使用完整的分享链接访问对应网页。</p></body></html>",
            status_code=404,
            media_type="text/html; charset=utf-8",
            headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"},
        )

    async def public_pages_serve(request: Request) -> Response:
        rel = str(request.path_params.get("rel_path") or "")
        if not rel or rel == "/":
            return await public_pages_root(request)
        if "\\" in rel or "\x00" in rel:
            return JSONResponse({"error": "Not found"}, status_code=404)
        parts = [p for p in rel.split("/") if p]
        if not parts or any(p in {".", ".."} or p.startswith(".") for p in parts):
            return JSONResponse({"error": "Not found"}, status_code=404)

        root = _resolve_public_pages_root()
        candidate = root.joinpath(*parts).resolve()
        if not candidate.is_relative_to(root):
            return JSONResponse({"error": "Not found"}, status_code=404)

        if candidate.is_dir():
            if not request.url.path.endswith("/"):
                return RedirectResponse(url=request.url.path + "/", status_code=307)
            idx = (candidate / "index.html").resolve()
            if idx.is_file() and idx.is_relative_to(root):
                return _serve_public_file(idx)
            return JSONResponse({"error": "Page not found"}, status_code=404)

        if candidate.is_file():
            if candidate.suffix.lower() in _BLOCKED_PUBLIC_EXTENSIONS:
                return JSONResponse({"error": "Not found"}, status_code=404)
            return _serve_public_file(candidate)

        return JSONResponse({"error": "Not found"}, status_code=404)

    return Starlette(
        routes=[
            Route("/health", health, methods=["GET"]),
            Route("/api/v1/glasses/dispatch", dispatch, methods=["POST"]),
            Route("/api/v1/glasses/tasks/{task_id}", get_task, methods=["GET"]),
            Route("/api/v1/glasses/openapi.json", openapi_schema, methods=["GET"]),
            Route("/mcp", mcp_http, methods=["POST"]),
            Route("/mcp/sse", mcp_sse, methods=["GET"]),
            Route("/mcp/messages", mcp_messages, methods=["POST"]),
            Route("/v1/models", v1_models, methods=["GET"]),
            Route("/v1/chat/completions", v1_chat, methods=["POST"]),
            Route("/support-review/app.js", support_review_js, methods=["GET"]),
            Route("/support-review/{notice_id}", support_review_page, methods=["GET"]),
            Route("/support-review/api/{notice_id}", support_review_api_get, methods=["GET"]),
            Route("/support-review/api/{notice_id}/{action}", support_review_api_post, methods=["POST"]),
            Route("/p", public_pages_root, methods=["GET"]),
            Route("/p/", public_pages_root, methods=["GET"]),
            Route("/p/{rel_path:path}", public_pages_serve, methods=["GET"]),
        ]
    )


def create_ui_app(
    config: ConfigManager,
    task_manager: TaskManager,
    tunnel_manager: TunnelManager,
    qq_manager: QQClientManager,
    weixin_bot: WeixinBotManager | None = None,
    on_quit: Callable[[], None] | None = None,
) -> Starlette:
    """Create the Local UI & Admin ASGI app (strictly bound to 127.0.0.1)."""
    static_dir = get_static_dir()
    weixin_bot = weixin_bot or WeixinBotManager(config)

    def _glasses_prompt_cfg() -> tuple[str, str]:
        glasses_cfg = config.get().get("glasses", {})
        wake_name = str(glasses_cfg.get("wake_name", "") or "电脑助手").strip()[:64]
        if len(wake_name) < 2:
            wake_name = "电脑助手"
        aliases = str(glasses_cfg.get("trigger_aliases", "使用电脑,发给电脑"))
        return wake_name, aliases

    def _serialize_engines() -> list[dict[str, Any]]:
        cfg = config.get()
        dets = task_manager.get_detections()
        items = []
        for e in cfg.get("engines", []):
            d = dets.get(e["id"])
            installed = bool(d and d.installed)
            items.append(
                {
                    **e,
                    "installed": installed,
                    "enabled": bool(e.get("enabled", False)) and installed,
                    "detection": d.to_dict() if d else {
                        "engine_id": e["id"],
                        "installed": False,
                        "resolved_path": "",
                        "version": "",
                        "source": "",
                        "checked_at": 0,
                        "error": "尚未检测",
                    },
                }
            )
        return items

    def _effective_public_url() -> str:
        t_status = tunnel_manager.get_status()
        if t_status.get("public_url"):
            return str(t_status["public_url"]).rstrip("/")
        srv = config.get().get("server", {})
        if str(srv.get("public_base_url", "")).strip():
            return str(srv["public_base_url"]).strip().rstrip("/")
        port = int(srv.get("gateway_port", 18765))
        return f"http://{get_lan_ip()}:{port}"

    async def index(request: Request) -> Response:
        idx = static_dir / "index.html"
        if idx.is_file():
            return FileResponse(str(idx))
        return JSONResponse({"error": "Frontend assets missing"}, status_code=404)

    async def api_status(request: Request) -> JSONResponse:
        cfg = config.get()
        engines = _serialize_engines()
        installed_count = sum(1 for e in engines if e["installed"])
        enabled_count = sum(1 for e in engines if e["enabled"])
        notifiers = cfg.get("notifiers", {})
        enabled_notifiers = [
            k for k, v in notifiers.items() if k != "policy" and isinstance(v, dict) and v.get("enabled")
        ]
        qq_status = await asyncio.to_thread(qq_manager.get_status)
        wx_status = await asyncio.to_thread(weixin_bot.get_status)
        srv_cfg = cfg.get("server", {})
        eff_url = _effective_public_url().rstrip("/")
        last_url = str(cfg.get("glasses", {}).get("last_configured_url", "")).strip().rstrip("/")
        tunnel_url_changed = bool(last_url and eff_url.startswith("https://") and eff_url != last_url)
        tunnel_mode = "fixed" if (str(srv_cfg.get("public_base_url", "")).strip() or str(srv_cfg.get("cloudflare_tunnel_token", "")).strip()) else "quick"
        return JSONResponse(
            {
                "ok": True,
                "server": srv_cfg,
                "lan_ip": get_lan_ip(),
                "effective_public_url": eff_url,
                "tunnel_url_changed": tunnel_url_changed,
                "tunnel_mode": tunnel_mode,
                "tunnel": tunnel_manager.get_status(),
                "engines_total": len(engines),
                "engines_installed": installed_count,
                "engines_enabled": enabled_count,
                "enabled_notifiers": enabled_notifiers,
                "glasses": cfg.get("glasses", {}),
                "qq": qq_status,
                "weixin": wx_status,
                "autostart": is_autostart_enabled(),
                "ui": cfg.get("ui", {}),
            }
        )

    async def api_get_engines(request: Request) -> JSONResponse:
        return JSONResponse({"engines": _serialize_engines()})

    async def api_detect_engines(request: Request) -> JSONResponse:
        await task_manager.refresh_detections()
        return JSONResponse({"engines": _serialize_engines()})

    async def api_update_engines(request: Request) -> JSONResponse:
        body = await request.json()
        incoming = body.get("engines") if isinstance(body, dict) else None
        if not isinstance(incoming, list):
            return JSONResponse({"error": "engines must be a list"}, status_code=400)

        # Save custom_path & metadata first, then detect so custom paths are verified before allowing enabled=True
        config.update({"engines": incoming})
        dets = await task_manager.refresh_detections()
        cfg = config.get()
        rejected: list[str] = []
        sanitized = []
        for e in cfg["engines"]:
            e = dict(e)
            det = dets.get(e["id"])
            if e.get("enabled") and (not det or not det.installed):
                e["enabled"] = False
                rejected.append(e["name"])
            sanitized.append(e)
        config.update({"engines": sanitized})
        return JSONResponse({"engines": _serialize_engines(), "rejected": rejected})

    async def api_add_custom_engine(request: Request) -> JSONResponse:
        body = await request.json()
        name = str(body.get("name", "")).strip()
        path = str(body.get("custom_path", "")).strip()
        cmd_tpl = str(body.get("command_template", "{prompt}")).strip() or "{prompt}"
        if not name or not path:
            return JSONResponse({"error": "请填写引擎名称和可执行文件路径"}, status_code=400)
        eid = "custom_" + generate_token(8).lower().replace("-", "").replace("_", "")[:8]
        cfg = config.get()
        engines = list(cfg["engines"])
        engines.append(
            {
                "id": eid,
                "name": name,
                "category": "custom",
                "builtin": False,
                "enabled": False,
                "custom_path": path,
                "command_template": cmd_tpl,
                "extra_args": str(body.get("extra_args", "")),
                "model": str(body.get("model", "")),
                "approval_mode": "auto",
                "timeout_seconds": int(body.get("timeout_seconds", 300)),
                "env_vars": dict(body.get("env_vars", {})),
                "install_hint": "自定义 CLI 工具",
                "docs_url": "",
                "description": str(body.get("description", "用户自定义 CLI 处理引擎")),
            }
        )
        config.update({"engines": engines})
        dets = await task_manager.refresh_detections()
        if dets.get(eid) and dets[eid].installed:
            for item in engines:
                if item["id"] == eid:
                    item["enabled"] = True
            config.update({"engines": engines})
        return JSONResponse({"engines": _serialize_engines(), "created_id": eid})

    async def api_delete_custom_engine(request: Request) -> JSONResponse:
        eid = request.path_params["engine_id"]
        cfg = config.get()
        engines = [e for e in cfg["engines"] if not (e["id"] == eid and not e.get("builtin", False))]
        config.update({"engines": engines})
        await task_manager.refresh_detections()
        return JSONResponse({"engines": _serialize_engines()})

    async def api_get_routing(request: Request) -> JSONResponse:
        return JSONResponse({"routing": config.get().get("routing", {})})

    async def api_update_routing(request: Request) -> JSONResponse:
        body = await request.json()
        routing = body.get("routing") if isinstance(body, dict) and "routing" in body else body
        if not isinstance(routing, dict):
            return JSONResponse({"error": "Invalid routing payload"}, status_code=400)
        updated = config.update({"routing": routing})
        return JSONResponse({"routing": updated["routing"]})

    async def api_test_routing(request: Request) -> JSONResponse:
        body = await request.json()
        inst = str(body.get("instruction", ""))
        decision = route_instruction(inst, config.get(), task_manager.get_detections())
        return JSONResponse(
            {
                "matched": decision.matched,
                "blocked": decision.blocked,
                "block_reason": decision.block_reason,
                "rule_name": decision.rule_name,
                "matched_keyword": decision.matched_keyword,
                "rendered_prompt": decision.rendered_prompt,
                "workdir": decision.workdir,
                "engines": [e["name"] for e in decision.selected_engines],
            }
        )

    async def api_get_notifiers(request: Request) -> JSONResponse:
        return JSONResponse({"notifiers": config.get().get("notifiers", {})})

    async def api_update_notifiers(request: Request) -> JSONResponse:
        body = await request.json()
        notifiers = body.get("notifiers") if isinstance(body, dict) and "notifiers" in body else body
        if not isinstance(notifiers, dict):
            return JSONResponse({"error": "Invalid notifiers payload"}, status_code=400)
        updated = config.update({"notifiers": notifiers})
        return JSONResponse({"notifiers": updated["notifiers"]})

    async def api_test_notifier(request: Request) -> JSONResponse:
        cid = request.path_params["channel_id"]
        res = await task_manager.notifier_manager.test_channel(cid)
        return JSONResponse(
            {
                "channel_id": res.channel_id,
                "channel_name": res.channel_name,
                "success": res.success,
                "detail": res.detail,
            }
        )

    # ---- QQ Client & Notification Endpoints ----
    async def api_qq_status(request: Request) -> JSONResponse:
        status = await asyncio.to_thread(qq_manager.get_status)
        cfg = config.get().get("qq", {})
        return JSONResponse({"status": status, "config": cfg})

    async def api_qq_config(request: Request) -> JSONResponse:
        body = await request.json()
        if not isinstance(body, dict):
            return JSONResponse({"error": "Invalid payload"}, status_code=400)
        qq_patch = body.get("qq") if "qq" in body else body
        patch: dict[str, Any] = {"qq": qq_patch}
        if "qq_notifier_enabled" in body:
            patch["notifiers"] = {"qq": {"enabled": bool(body["qq_notifier_enabled"])}}
        updated = config.update(patch)
        status = await asyncio.to_thread(qq_manager.get_status)
        return JSONResponse({"status": status, "config": updated["qq"]})

    async def api_qq_download(request: Request) -> JSONResponse:
        res = await asyncio.to_thread(qq_manager.download_napcat_runtime)
        return JSONResponse(res)

    async def api_qq_start(request: Request) -> JSONResponse:
        res = await asyncio.to_thread(qq_manager.start_client)
        status = await asyncio.to_thread(qq_manager.get_status)
        return JSONResponse({**res, "status": status})

    async def api_qq_stop(request: Request) -> JSONResponse:
        res = await asyncio.to_thread(qq_manager.stop_client)
        status = await asyncio.to_thread(qq_manager.get_status)
        return JSONResponse({**res, "status": status})

    async def api_qq_qrcode(request: Request) -> JSONResponse:
        res = await asyncio.to_thread(qq_manager.get_qrcode)
        return JSONResponse(res)

    async def api_qq_contacts(request: Request) -> JSONResponse:
        res = await asyncio.to_thread(qq_manager.fetch_contacts)
        return JSONResponse(res)

    async def api_qq_logs(request: Request) -> JSONResponse:
        return JSONResponse({"logs": qq_manager.get_logs()})

    async def api_qq_test_send(request: Request) -> JSONResponse:
        res = await task_manager.notifier_manager.test_channel("qq")
        return JSONResponse({"success": res.success, "detail": res.detail})

    # ---- Tasks & Live SSE ----
    async def api_list_tasks(request: Request) -> JSONResponse:
        limit = int(request.query_params.get("limit", "50"))
        tasks = task_manager.db.list_tasks(limit=limit)
        return JSONResponse({"tasks": tasks})

    async def api_get_task(request: Request) -> JSONResponse:
        tid = request.path_params["task_id"]
        task = task_manager.db.get_task(tid)
        if not task:
            return JSONResponse({"error": "Not found"}, status_code=404)
        return JSONResponse({"task": task})

    async def api_cancel_task(request: Request) -> JSONResponse:
        tid = request.path_params["task_id"]
        ok = await task_manager.cancel_task(tid)
        return JSONResponse({"ok": ok})

    async def api_clear_tasks(request: Request) -> JSONResponse:
        task_manager.db.clear_tasks()
        task_manager.bus.publish("tasks_cleared", {})
        return JSONResponse({"ok": True})

    async def api_conn_test_start(request: Request) -> JSONResponse:
        return JSONResponse(task_manager.start_connection_test(timeout_seconds=120))

    async def api_conn_test_status(request: Request) -> JSONResponse:
        return JSONResponse(task_manager.get_connection_test_status())

    async def api_conn_test_cancel(request: Request) -> JSONResponse:
        return JSONResponse(task_manager.cancel_connection_test())

    async def api_glasses_disconnect(request: Request) -> JSONResponse:
        return JSONResponse({"glasses": task_manager.reset_glasses_connection()})

    async def api_retry_task(request: Request) -> JSONResponse:
        tid = request.path_params["task_id"]
        res = await task_manager.retry_task(tid)
        if res is None:
            return JSONResponse({"error": "Not found"}, status_code=404)
        return JSONResponse(res)

    def _build_content_disposition(filename: str, as_download: bool) -> str:
        disp = "attachment" if as_download else "inline"
        ext = Path(filename).suffix
        ascii_fallback = "".join(ch if ch.isascii() and (ch.isalnum() or ch in "._-") else "_" for ch in filename).strip("._")
        if not ascii_fallback:
            ascii_fallback = f"attachment{ext}"
        elif ext and not ascii_fallback.lower().endswith(ext.lower()):
            ascii_fallback += ext
        encoded = urllib.parse.quote(filename, safe="")
        return f'{disp}; filename="{ascii_fallback}"; filename*=UTF-8\'\'{encoded}'

    async def api_get_task_attachment(request: Request) -> Response:
        tid = request.path_params["task_id"]
        aid = request.path_params["attachment_id"]
        att = task_manager.db.get_task_attachment(tid, aid)
        if not att:
            return JSONResponse({"error": "附件不存在"}, status_code=404)
        try:
            target = Path(att["storage_path"]).resolve()
            artifacts_root = get_artifacts_dir().resolve()
            target.relative_to(artifacts_root)
        except Exception:
            return JSONResponse({"error": "非法附件路径"}, status_code=403)
        if not target.is_file():
            return JSONResponse({"error": "附件文件已丢失"}, status_code=404)
        as_download = request.query_params.get("download") == "1"
        filename = str(att.get("filename") or target.name)
        return FileResponse(
            str(target),
            media_type=str(att.get("mime_type") or "application/octet-stream"),
            headers={"Content-Disposition": _build_content_disposition(filename, as_download)},
        )

    async def api_send_attachment_weixin(request: Request) -> JSONResponse:
        tid = request.path_params["task_id"]
        aid = request.path_params["attachment_id"]
        att = task_manager.db.get_task_attachment(tid, aid)
        if not att:
            return JSONResponse({"ok": False, "detail": "附件不存在"}, status_code=404)
        target = Path(att["storage_path"])
        if not target.is_file():
            return JSONResponse({"ok": False, "detail": "附件文件已丢失"}, status_code=404)
        ok, detail = await asyncio.to_thread(
            weixin_bot.send_media,
            target,
            att.get("kind"),
            att.get("filename"),
        )
        return JSONResponse({"ok": ok, "detail": detail})

    async def api_open_attachment_folder(request: Request) -> JSONResponse:
        tid = request.path_params["task_id"]
        aid = request.path_params["attachment_id"]
        att = task_manager.db.get_task_attachment(tid, aid)
        if not att:
            return JSONResponse({"ok": False, "detail": "附件不存在"}, status_code=404)
        orig = Path(str(att.get("original_path") or ""))
        stored = Path(str(att.get("storage_path") or ""))
        target = orig if orig.is_file() else stored
        if not target.is_file():
            return JSONResponse({"ok": False, "detail": "本地文件不存在"}, status_code=404)
        if os.name == "nt":
            subprocess.Popen(["explorer.exe", f"/select,{target.resolve()}"])
        else:
            await asyncio.to_thread(webbrowser.open, target.parent.as_uri())
        return JSONResponse({"ok": True, "path": str(target.resolve())})

    async def api_simulate(request: Request) -> JSONResponse:
        body = await request.json()
        if not isinstance(body, dict):
            return JSONResponse({"accepted": False, "reply": "请求体必须是 JSON 对象"}, status_code=400)
        raw_atts = body.get("attachments")
        input_atts = raw_atts if isinstance(raw_atts, list) else None
        res = await task_manager.submit_task(
            instruction=str(body.get("instruction", "")),
            source="desktop_simulator",
            keyword=str(body.get("keyword", "")),
            workdir=str(body.get("workdir", "")),
            engine_ids=body.get("engine_ids"),
            wait_seconds=float(body.get("wait_seconds", 0) or 0),
            input_attachments=input_atts,
        )
        return JSONResponse(res)

    async def api_events(request: Request) -> StreamingResponse:
        q = task_manager.bus.subscribe()

        async def _stream():
            try:
                yield "event: connected\ndata: {}\n\n"
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        ev = await asyncio.wait_for(q.get(), timeout=15.0)
                        yield f"event: {ev['type']}\ndata: {json.dumps(ev['data'], ensure_ascii=False)}\n\n"
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
            finally:
                task_manager.bus.unsubscribe(q)

        return StreamingResponse(_stream(), media_type="text/event-stream")

    # ---- Tunnel & Wizard ----
    async def api_tunnel_status(request: Request) -> JSONResponse:
        return JSONResponse({"tunnel": tunnel_manager.get_status()})

    async def api_tunnel_download(request: Request) -> JSONResponse:
        res = await asyncio.to_thread(tunnel_manager.download_cloudflared)
        return JSONResponse(res)

    async def api_tunnel_start(request: Request) -> JSONResponse:
        port = int(config.get().get("server", {}).get("gateway_port", 18765))
        res = await asyncio.to_thread(tunnel_manager.start, port)
        return JSONResponse({**res, "tunnel": tunnel_manager.get_status()})

    async def api_tunnel_stop(request: Request) -> JSONResponse:
        res = await asyncio.to_thread(tunnel_manager.stop)
        return JSONResponse({**res, "tunnel": tunnel_manager.get_status()})

    async def api_wizard(request: Request) -> JSONResponse:
        cfg = config.get()
        srv = cfg.get("server", {})
        base = _effective_public_url()
        token = str(srv.get("api_token", ""))
        auth_enabled = bool(srv.get("auth_enabled", True))
        engines = _serialize_engines()
        notifiers = cfg.get("notifiers", {})
        enabled_notifiers = [
            k for k, v in notifiers.items() if k != "policy" and isinstance(v, dict) and v.get("enabled")
        ]
        t_status = tunnel_manager.get_status()
        is_public = bool(t_status.get("public_url") or str(srv.get("public_base_url", "")).strip())
        openapi_doc = build_openapi_schema(base, auth_enabled=auth_enabled)
        rules = cfg.get("routing", {}).get("rules", [])
        wake_name, trigger_aliases = _glasses_prompt_cfg()
        mcp_import = build_mcp_import_json(base, token, auth_enabled=auth_enabled, transport="streamableHttp")
        mcp_sse_import = build_mcp_import_json(base, token, auth_enabled=auth_enabled, transport="sse")
        skill_md = build_skill_markdown(rules=rules, skill_name=wake_name, trigger_aliases=trigger_aliases)
        api_md = build_api_markdown_doc(base, auth_enabled=auth_enabled)
        return JSONResponse(
            {
                "checklist": {
                    "gateway_running": True,
                    "public_url_ready": is_public,
                    "engine_ready": any(e["enabled"] for e in engines),
                    "notifier_ready": len(enabled_notifiers) > 0,
                },
                "base_url": base,
                "token": token,
                "auth_enabled": auth_enabled,
                "wake_name": wake_name,
                "trigger_aliases": trigger_aliases,
                "endpoints": {
                    "dispatch": f"{base}/api/v1/glasses/dispatch",
                    "openapi_url": f"{base}/api/v1/glasses/openapi.json",
                    "mcp_streamable": f"{base}/mcp",
                    "mcp_sse": f"{base}/mcp/sse",
                    "openai_base": f"{base}/v1",
                },
                "mcp_import_json": mcp_import,
                "mcp_sse_json": mcp_sse_import,
                "skill_markdown": skill_md,
                "api_markdown": api_md,
                "openapi_schema": openapi_doc,
                "system_prompt": build_recommended_system_prompt(rules),
                "tunnel": t_status,
            }
        )

    async def api_wizard_skill_zip(request: Request) -> Response:
        cfg = config.get()
        rules = cfg.get("routing", {}).get("rules", [])
        wake_name, trigger_aliases = _glasses_prompt_cfg()
        data = build_skill_zip_bytes(rules=rules, skill_name=wake_name, trigger_aliases=trigger_aliases)
        return Response(
            content=data,
            media_type="application/zip",
            headers={"Content-Disposition": 'attachment; filename="qwen-pc-assistant.zip"'},
        )

    async def api_wizard_api_doc(request: Request) -> Response:
        srv = config.get().get("server", {})
        md = build_api_markdown_doc(_effective_public_url(), auth_enabled=bool(srv.get("auth_enabled", True)))
        return Response(
            content=md,
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="qwen-pc-api-doc.md"'},
        )

    async def api_glasses_auto_prepare(request: Request) -> JSONResponse:
        """One-click automated channel setup: named tunnel, custom public URL, or cloudflared quick tunnel."""
        cfg = config.get()
        srv = cfg.get("server", {})
        cf_token = str(srv.get("cloudflare_tunnel_token", "")).strip()
        custom_pub = str(srv.get("public_base_url", "")).strip().rstrip("/")

        if cf_token:
            t_st = tunnel_manager.get_status()
            if t_st.get("running") and t_st.get("mode") == "named":
                return JSONResponse({"stage": "ready", "message": "Cloudflare 永久固定隧道已就绪", "public_url": custom_pub or t_st.get("public_url", "")})
            if t_st.get("download_error"):
                return JSONResponse({"stage": "error", "message": t_st["download_error"], "tunnel": t_st})
            if not t_st.get("installed"):
                if not t_st.get("downloading"):
                    await asyncio.to_thread(tunnel_manager.download_cloudflared)
                return JSONResponse({"stage": "downloading", "message": "正在自动下载连接组件，请稍候...", "tunnel": tunnel_manager.get_status()})
            res = await asyncio.to_thread(tunnel_manager.start_named, cf_token, custom_pub)
            return JSONResponse({"stage": "ready" if res.get("ok") else "error", "message": res.get("message", ""), "public_url": custom_pub})

        if custom_pub:
            return JSONResponse({"stage": "ready", "message": "已使用自定义固定公网地址", "public_url": custom_pub})

        t_st = tunnel_manager.get_status()
        if t_st.get("public_url"):
            return JSONResponse({"stage": "ready", "message": "公网连接通道已就绪", "public_url": t_st["public_url"]})

        if t_st.get("download_error"):
            return JSONResponse({"stage": "error", "message": t_st["download_error"], "tunnel": t_st})

        if not t_st.get("installed"):
            if not t_st.get("downloading"):
                await asyncio.to_thread(tunnel_manager.download_cloudflared)
            return JSONResponse({"stage": "downloading", "message": "正在自动下载连接组件，请稍候...", "tunnel": tunnel_manager.get_status()})

        if not t_st.get("running"):
            port = int(srv.get("gateway_port", 18765))
            await asyncio.to_thread(tunnel_manager.start, port)
        return JSONResponse({"stage": "starting", "message": "正在自动建立电脑安全连接通道...", "tunnel": tunnel_manager.get_status()})

    async def api_glasses_fixed_tunnel(request: Request) -> JSONResponse:
        """Configure permanent fixed tunnel (Cloudflare Named Tunnel / custom HTTPS URL / revert to quick)."""
        body = await request.json()
        mode = str((body or {}).get("mode", "quick")).strip()
        pub_url = str((body or {}).get("public_base_url", "")).strip().rstrip("/")
        cf_token = str((body or {}).get("cloudflare_tunnel_token", "")).strip()

        if mode in {"cf_named", "custom"} and not (pub_url.startswith("https://") or pub_url.startswith("http://")):
            return JSONResponse({"error": "请填写完整的公网服务域名（需以 https:// 开头）"}, status_code=400)
        if mode == "cf_named" and not cf_token:
            return JSONResponse({"error": "使用 Cloudflare 固定隧道需要填写 Tunnel Token"}, status_code=400)

        if mode == "quick":
            config.update({"server": {"public_base_url": "", "cloudflare_tunnel_token": ""}})
            port = int(config.get().get("server", {}).get("gateway_port", 18765))
            if tunnel_manager.is_running() and tunnel_manager.get_status().get("mode") == "named":
                await asyncio.to_thread(tunnel_manager.stop)
            if tunnel_manager.find_cloudflared():
                await asyncio.to_thread(tunnel_manager.start, port)
            return JSONResponse({"ok": True, "mode": "quick", "message": "已切换回临时体验隧道"})

        if mode == "custom":
            config.update({"server": {"public_base_url": pub_url, "cloudflare_tunnel_token": ""}})
            if tunnel_manager.is_running():
                await asyncio.to_thread(tunnel_manager.stop)
            return JSONResponse({"ok": True, "mode": "fixed", "public_url": pub_url, "message": "已保存自有固定域名"})

        # cf_named
        config.update({"server": {"public_base_url": pub_url, "cloudflare_tunnel_token": cf_token}})
        if not tunnel_manager.find_cloudflared():
            await asyncio.to_thread(tunnel_manager.download_cloudflared)
            return JSONResponse({"ok": True, "mode": "fixed", "public_url": pub_url, "message": "已保存配置，正在后台下载隧道组件..."})
        res = await asyncio.to_thread(tunnel_manager.start_named, cf_token, pub_url)
        return JSONResponse({"ok": bool(res.get("ok")), "mode": "fixed", "public_url": pub_url, "message": res.get("message", "")})

    async def api_glasses_sync_prompts(request: Request) -> JSONResponse:
        """Save single glasses wake prompt (or legacy routing rules) and return regenerated SKILL.md + MCP JSON + zip URL."""
        try:
            body = await request.json()
        except Exception:
            body = {}
        if isinstance(body, dict):
            if isinstance(body.get("rules"), list):
                config.update({"routing": {"rules": body["rules"]}})
            glasses_patch: dict[str, Any] = {}
            if "wake_name" in body:
                raw_wake = str(body.get("wake_name") or "").strip()[:64]
                if len(raw_wake) < 2:
                    raw_wake = "电脑助手"
                glasses_patch["wake_name"] = raw_wake
            if "trigger_aliases" in body:
                glasses_patch["trigger_aliases"] = str(body.get("trigger_aliases") or "").strip()
            if glasses_patch:
                config.update({"glasses": glasses_patch})
        cfg = config.get()
        srv = cfg.get("server", {})
        rules = cfg.get("routing", {}).get("rules", [])
        wake_name, trigger_aliases = _glasses_prompt_cfg()
        base = _effective_public_url()
        token = str(srv.get("api_token", ""))
        auth_enabled = bool(srv.get("auth_enabled", True))
        prompt = build_recommended_system_prompt(rules)
        skill_md = build_skill_markdown(rules=rules, skill_name=wake_name, trigger_aliases=trigger_aliases)
        mcp_import = build_mcp_import_json(base, token, auth_enabled=auth_enabled, transport="streamableHttp")
        schema = build_openapi_schema(base, auth_enabled=auth_enabled)
        return JSONResponse(
            {
                "ok": True,
                "wake_name": wake_name,
                "trigger_aliases": trigger_aliases,
                "system_prompt": prompt,
                "skill_markdown": skill_md,
                "mcp_import_json": mcp_import,
                "download_zip_url": "/api/wizard/skill-package.zip",
                "openapi_schema": schema,
                "active_rule_count": sum(1 for r in rules if r.get("enabled", True)),
            }
        )

    async def api_qq_quick_login(request: Request) -> JSONResponse:
        """One-click automated QQ setup: ensure runtime -> start client -> return status/QR."""
        try:
            body = await request.json()
        except Exception:
            body = {}
        if isinstance(body, dict) and body.get("retry"):
            qq_manager.clear_download_error()

        st = await asyncio.to_thread(qq_manager.get_status)
        if st.get("online"):
            return JSONResponse({"stage": "online", "message": "QQ 已登录", "status": st})

        dl = st.get("download_state") or {}
        if dl.get("error"):
            return JSONResponse({"stage": "error", "message": dl["error"], "status": st})

        if st.get("mode") != "onebot_external" and not st.get("runtime_installed"):
            if not dl.get("downloading"):
                await asyncio.to_thread(qq_manager.download_napcat_runtime)
            return JSONResponse({"stage": "downloading", "message": "正在自动准备 QQ 登录组件，请稍候...", "status": await asyncio.to_thread(qq_manager.get_status)})

        if st.get("mode") != "onebot_external" and not st.get("client_running"):
            start_res = await asyncio.to_thread(qq_manager.start_client)
            if not start_res.get("ok"):
                return JSONResponse({"stage": "error", "message": start_res.get("message", "启动失败"), "status": await asyncio.to_thread(qq_manager.get_status)})
            return JSONResponse({"stage": "starting", "message": "正在生成 QQ 登录二维码...", "status": await asyncio.to_thread(qq_manager.get_status)})

        qr_res = await asyncio.to_thread(qq_manager.get_qrcode)
        st = await asyncio.to_thread(qq_manager.get_status)
        if qr_res.get("ok") and qr_res.get("qr_image"):
            return JSONResponse({"stage": "qr_ready", "qr_image": qr_res["qr_image"], "status": st})
        return JSONResponse({"stage": "starting", "message": qr_res.get("message", "等待二维码生成..."), "status": st})

    # ---- Official WeChat iLink Bot Endpoints ----
    async def api_weixin_status(request: Request) -> JSONResponse:
        return JSONResponse({"status": await asyncio.to_thread(weixin_bot.get_status)})

    async def api_weixin_qr_start(request: Request) -> JSONResponse:
        res = await asyncio.to_thread(weixin_bot.start_qr_login)
        return JSONResponse(res)

    async def api_weixin_qr_status(request: Request) -> JSONResponse:
        res = await asyncio.to_thread(weixin_bot.poll_qr_status)
        return JSONResponse(res)

    async def api_weixin_logout(request: Request) -> JSONResponse:
        st = await asyncio.to_thread(weixin_bot.logout)
        return JSONResponse({"ok": True, "status": st})

    async def api_weixin_test_send(request: Request) -> JSONResponse:
        res = await task_manager.notifier_manager.test_channel("weixin_official")
        return JSONResponse(
            {
                "channel_id": res.channel_id,
                "channel_name": res.channel_name,
                "success": res.success,
                "detail": res.detail,
            }
        )

    async def api_local_notify(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"ok": False, "outcome": "rejected", "detail": "请求体必须是 JSON"}, status_code=400)
        if not isinstance(body, dict):
            return JSONResponse({"ok": False, "outcome": "rejected", "detail": "请求体必须是 JSON 对象"}, status_code=400)
        text = str(body.get("text") or "").strip()
        if not text:
            return JSONResponse({"ok": False, "outcome": "rejected", "detail": "text 不能为空"}, status_code=400)
        title = str(body.get("title") or "客服通知").strip()
        markdown = str(body.get("markdown") or text)
        fallback_pushplus = bool(body.get("fallback_pushplus", True))
        client_id = str(body.get("client_id") or "").strip() or None
        result = await send_proactive_wechat(
            config,
            weixin_bot,
            title=title,
            text=text,
            markdown=markdown,
            fallback_pushplus=fallback_pushplus,
            client_id=client_id,
        )
        if result.get("ok") and bool(body.get("allow_windows_toast", False)):
            try:
                if task_manager.notifier_manager.windows_toast.balloon_fn:
                    task_manager.notifier_manager.windows_toast.balloon_fn(title, text[:200])
            except Exception:
                pass
        return JSONResponse(result)

    async def api_weixin_send_media(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"ok": False, "detail": "请求体必须是 JSON"}, status_code=400)
        if not isinstance(body, dict):
            return JSONResponse({"ok": False, "detail": "请求体必须是 JSON 对象"}, status_code=400)

        file_path_str = str(body.get("file_path") or "").strip()
        if file_path_str:
            target = Path(file_path_str)
            if not target.is_file():
                return JSONResponse({"ok": False, "detail": f"文件不存在: {target}"}, status_code=404)
            ok, detail = await asyncio.to_thread(weixin_bot.send_media, target, body.get("kind"), body.get("filename"))
            return JSONResponse({"ok": ok, "detail": detail, "filename": body.get("filename") or target.name})

        filename = sanitize_filename(str(body.get("filename") or ""))
        data_b64 = str(body.get("data_base64") or "").strip()
        if not data_b64:
            return JSONResponse({"ok": False, "detail": "请提供 file_path 或 data_base64"}, status_code=400)
        try:
            raw = decode_base64_payload(data_b64)
        except Exception as exc:
            return JSONResponse({"ok": False, "detail": f"Base64 解码失败: {exc}"}, status_code=400)
        if not raw:
            return JSONResponse({"ok": False, "detail": "文件内容为空"}, status_code=400)

        temp_dir = get_artifacts_dir() / "_direct_wx"
        temp_dir.mkdir(parents=True, exist_ok=True)
        temp_file = temp_dir / f"{uuid.uuid4().hex[:8]}_{filename}"
        try:
            temp_file.write_bytes(raw)
            ok, detail = await asyncio.to_thread(weixin_bot.send_media, temp_file, body.get("kind"), filename)
            return JSONResponse({"ok": ok, "detail": detail, "filename": filename})
        finally:
            try:
                temp_file.unlink(missing_ok=True)
            except OSError:
                pass

    async def api_open_url(request: Request) -> JSONResponse:
        body = await request.json()
        url = str((body or {}).get("url", "")).strip()
        if not (url.startswith("https://") or url.startswith("http://")):
            return JSONResponse({"error": "仅允许打开 http:// 或 https:// 网址"}, status_code=400)
        await asyncio.to_thread(webbrowser.open, url)
        return JSONResponse({"ok": True})

    async def api_glasses_mark_configured_url(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:
            body = {}
        url = str((body or {}).get("url") or _effective_public_url()).strip().rstrip("/")
        if url.startswith("https://") or url.startswith("http://"):
            config.update({"glasses": {"last_configured_url": url}})
        return JSONResponse({"ok": True, "last_configured_url": url})

    async def api_system_logs(request: Request) -> JSONResponse:
        runtime_lines: list[str] = []
        log_path = get_logs_dir() / "runtime.log"
        if log_path.is_file():
            try:
                runtime_lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-150:]
            except OSError:
                pass
        return JSONResponse(
            {
                "detection_logs": get_last_detection_logs(),
                "qq_logs": qq_manager.get_logs(),
                "runtime_logs": runtime_lines,
            }
        )

    async def api_wizard_openapi_download(request: Request) -> Response:
        srv = config.get().get("server", {})
        schema = build_openapi_schema(_effective_public_url(), auth_enabled=bool(srv.get("auth_enabled", True)))
        return Response(
            content=json.dumps(schema, ensure_ascii=False, indent=2),
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="qwen-openapi.json"'},
        )

    # ---- Settings & System ----
    async def api_get_settings(request: Request) -> JSONResponse:
        cfg = config.get()
        return JSONResponse(
            {
                "server": cfg.get("server", {}),
                "ui": cfg.get("ui", {}),
                "autostart": is_autostart_enabled(),
            }
        )

    async def api_update_settings(request: Request) -> JSONResponse:
        body = await request.json()
        patch: dict[str, Any] = {}
        if isinstance(body.get("server"), dict):
            patch["server"] = body["server"]
        if isinstance(body.get("ui"), dict):
            patch["ui"] = body["ui"]
        if "auto_start" in (body.get("ui") or {}):
            set_autostart(bool(body["ui"]["auto_start"]))
        updated = config.update(patch)
        return JSONResponse({"server": updated["server"], "ui": updated["ui"], "autostart": is_autostart_enabled()})

    async def api_rotate_token(request: Request) -> JSONResponse:
        new_tok = generate_token(32)
        updated = config.update({"server": {"api_token": new_tok}})
        return JSONResponse({"api_token": updated["server"]["api_token"]})

    async def api_export_template(request: Request) -> Response:
        tpl = config.export_shareable_template()
        return Response(
            content=json.dumps(tpl, ensure_ascii=False, indent=2),
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="qwen-glasses-hub-template.json"'},
        )

    async def api_import_config(request: Request) -> JSONResponse:
        body = await request.json()
        if not isinstance(body, dict):
            return JSONResponse({"error": "配置文件必须是 JSON 对象"}, status_code=400)
        config.replace_all(body)
        await task_manager.refresh_detections()
        return JSONResponse({"ok": True})

    async def api_pick_directory(request: Request) -> JSONResponse:
        initial = request.query_params.get("initial", "")
        selected = await asyncio.to_thread(pick_directory, initial)
        return JSONResponse({"path": selected})

    async def api_pick_file(request: Request) -> JSONResponse:
        initial = request.query_params.get("initial", "")
        selected = await asyncio.to_thread(pick_file, initial)
        return JSONResponse({"path": selected})

    async def api_quit(request: Request) -> JSONResponse:
        if on_quit is not None:
            threading_loop = asyncio.get_running_loop()
            threading_loop.call_later(0.2, on_quit)
        return JSONResponse({"ok": True})

    routes: list[Any] = [
        Route("/", index, methods=["GET"]),
        Route("/api/status", api_status, methods=["GET"]),
        Route("/api/engines", api_get_engines, methods=["GET"]),
        Route("/api/engines/detect", api_detect_engines, methods=["POST"]),
        Route("/api/engines", api_update_engines, methods=["PUT"]),
        Route("/api/engines/custom", api_add_custom_engine, methods=["POST"]),
        Route("/api/engines/{engine_id}", api_delete_custom_engine, methods=["DELETE"]),
        Route("/api/routing", api_get_routing, methods=["GET"]),
        Route("/api/routing", api_update_routing, methods=["PUT"]),
        Route("/api/routing/test", api_test_routing, methods=["POST"]),
        Route("/api/notifiers", api_get_notifiers, methods=["GET"]),
        Route("/api/notifiers", api_update_notifiers, methods=["PUT"]),
        Route("/api/notifiers/{channel_id}/test", api_test_notifier, methods=["POST"]),
        Route("/api/qq/status", api_qq_status, methods=["GET"]),
        Route("/api/qq/config", api_qq_config, methods=["POST"]),
        Route("/api/qq/download-runtime", api_qq_download, methods=["POST"]),
        Route("/api/qq/start", api_qq_start, methods=["POST"]),
        Route("/api/qq/stop", api_qq_stop, methods=["POST"]),
        Route("/api/qq/qrcode", api_qq_qrcode, methods=["GET"]),
        Route("/api/qq/contacts", api_qq_contacts, methods=["GET"]),
        Route("/api/qq/logs", api_qq_logs, methods=["GET"]),
        Route("/api/qq/test-send", api_qq_test_send, methods=["POST"]),
        Route("/api/qq/quick-login", api_qq_quick_login, methods=["POST"]),
        Route("/api/weixin/status", api_weixin_status, methods=["GET"]),
        Route("/api/weixin/qr-start", api_weixin_qr_start, methods=["POST"]),
        Route("/api/weixin/qr-status", api_weixin_qr_status, methods=["GET"]),
        Route("/api/weixin/logout", api_weixin_logout, methods=["POST"]),
        Route("/api/weixin/test-send", api_weixin_test_send, methods=["POST"]),
        Route("/api/weixin/send-media", api_weixin_send_media, methods=["POST"]),
        Route("/api/local/notify", api_local_notify, methods=["POST"]),
        Route("/api/glasses/auto-prepare", api_glasses_auto_prepare, methods=["POST"]),
        Route("/api/glasses/fixed-tunnel", api_glasses_fixed_tunnel, methods=["POST"]),
        Route("/api/glasses/sync-prompts", api_glasses_sync_prompts, methods=["POST"]),
        Route("/api/glasses/mark-configured-url", api_glasses_mark_configured_url, methods=["POST"]),
        Route("/api/system/open-url", api_open_url, methods=["POST"]),
        Route("/api/system/logs", api_system_logs, methods=["GET"]),
        Route("/api/tasks", api_list_tasks, methods=["GET"]),
        Route("/api/tasks", api_clear_tasks, methods=["DELETE"]),
        Route("/api/tasks/{task_id}", api_get_task, methods=["GET"]),
        Route("/api/tasks/{task_id}/cancel", api_cancel_task, methods=["POST"]),
        Route("/api/tasks/{task_id}/retry", api_retry_task, methods=["POST"]),
        Route("/api/tasks/{task_id}/attachments/{attachment_id}", api_get_task_attachment, methods=["GET"]),
        Route("/api/tasks/{task_id}/attachments/{attachment_id}/send-weixin", api_send_attachment_weixin, methods=["POST"]),
        Route("/api/tasks/{task_id}/attachments/{attachment_id}/open-folder", api_open_attachment_folder, methods=["POST"]),
        Route("/api/glasses/connection-test/start", api_conn_test_start, methods=["POST"]),
        Route("/api/glasses/connection-test/status", api_conn_test_status, methods=["GET"]),
        Route("/api/glasses/connection-test/cancel", api_conn_test_cancel, methods=["POST"]),
        Route("/api/glasses/disconnect", api_glasses_disconnect, methods=["POST"]),
        Route("/api/simulate", api_simulate, methods=["POST"]),
        Route("/api/events", api_events, methods=["GET"]),
        Route("/api/tunnel/status", api_tunnel_status, methods=["GET"]),
        Route("/api/tunnel/download", api_tunnel_download, methods=["POST"]),
        Route("/api/tunnel/start", api_tunnel_start, methods=["POST"]),
        Route("/api/tunnel/stop", api_tunnel_stop, methods=["POST"]),
        Route("/api/wizard", api_wizard, methods=["GET"]),
        Route("/api/wizard/openapi.json", api_wizard_openapi_download, methods=["GET"]),
        Route("/api/wizard/skill-package.zip", api_wizard_skill_zip, methods=["GET"]),
        Route("/api/wizard/api-doc.md", api_wizard_api_doc, methods=["GET"]),
        Route("/api/settings", api_get_settings, methods=["GET"]),
        Route("/api/settings", api_update_settings, methods=["PUT"]),
        Route("/api/settings/rotate-token", api_rotate_token, methods=["POST"]),
        Route("/api/settings/export-template", api_export_template, methods=["GET"]),
        Route("/api/settings/import", api_import_config, methods=["POST"]),
        Route("/api/system/pick-directory", api_pick_directory, methods=["POST"]),
        Route("/api/system/pick-file", api_pick_file, methods=["POST"]),
        Route("/api/system/quit", api_quit, methods=["POST"]),
    ]

    if static_dir.exists():
        routes.append(Mount("/static", app=StaticFiles(directory=str(static_dir)), name="static"))

    return Starlette(routes=routes)
