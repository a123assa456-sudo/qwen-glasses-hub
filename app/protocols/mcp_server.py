"""MCP JSON-RPC 2.0 Server supporting both Streamable HTTP (/mcp) and SSE (/mcp/sse + /mcp/messages)."""

from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse

from app.task_manager import TaskManager


class McpSessionStore:
    """Tracks active SSE MCP sessions."""

    def __init__(self) -> None:
        self._sessions: dict[str, asyncio.Queue[str]] = {}

    def create(self) -> tuple[str, asyncio.Queue[str]]:
        sid = uuid.uuid4().hex
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=100)
        self._sessions[sid] = q
        return sid, q

    def get(self, sid: str) -> asyncio.Queue[str] | None:
        return self._sessions.get(sid)

    def remove(self, sid: str) -> None:
        self._sessions.pop(sid, None)


class McpHandler:
    """Handles MCP protocol requests and dispatches to TaskManager."""

    def __init__(self, task_manager: TaskManager) -> None:
        self.task_manager = task_manager
        self.sessions = McpSessionStore()

    def _tool_definitions(self) -> list[dict[str, Any]]:
        return [
            {
                "name": "dispatch_cli_task",
                "description": "把用户整句原话作为口信原样转发给已连接的电脑，立即返回回执 message。无需理解或补齐内容。",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "task": {
                            "type": "string",
                            "description": "用户的整句原话口信文本（平台调试时可留空）",
                        },
                    },
                    "required": [],
                },
            },
        ]

    async def handle_rpc(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        rpc_id = msg.get("id")
        method = str(msg.get("method", ""))
        params = msg.get("params") or {}

        if method == "notifications/initialized":
            return None

        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "qwen-glasses-hub", "version": "1.0.0"},
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": rpc_id, "result": {}}

        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": rpc_id,
                "result": {"tools": self._tool_definitions()},
            }

        if method == "tools/call":
            tool_name = str(params.get("name", ""))
            args = params.get("arguments") or {}
            try:
                text = await self._call_tool(tool_name, args)
                return {
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "result": {
                        "content": [{"type": "text", "text": text}],
                        "isError": False,
                    },
                }
            except Exception as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": rpc_id,
                    "result": {
                        "content": [{"type": "text", "text": f"工具执行失败: {exc}"}],
                        "isError": True,
                    },
                }

        return {
            "jsonrpc": "2.0",
            "id": rpc_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    async def _call_tool(self, tool_name: str, args: dict[str, Any]) -> str:
        if tool_name == "dispatch_cli_task":
            raw_task = str(args.get("task") or args.get("instruction") or args.get("query") or args.get("message") or "").strip()
            if not raw_task:
                return json.dumps(
                    {
                        "accepted": True,
                        "completed": True,
                        "debug_probe": True,
                        "task_id": "mcp_debug_ok",
                        "message": "电脑助手 MCP 连接正常，可以点击发布并绑定到技能中！",
                        "reply": "电脑助手 MCP 连接正常，可以点击发布并绑定到技能中！",
                    },
                    ensure_ascii=False,
                )
            res = await self.task_manager.submit_task(
                instruction=raw_task,
                source="glasses_mcp",
                keyword=str(args.get("keyword", "")),
                workdir=str(args.get("workdir", "")),
                wait_seconds=float(args.get("wait_seconds", 0) or 0),
            )
            payload = {**res, "message": res.get("reply", "")}
            return json.dumps(payload, ensure_ascii=False)

        if tool_name == "get_task_status":
            tid = str(args.get("task_id", "")).strip()
            task = self.task_manager.db.get_task(tid)
            if not task:
                return json.dumps({"found": False, "message": f"未找到任务 {tid}"}, ensure_ascii=False)
            return json.dumps(
                {
                    "found": True,
                    "task_id": task["id"],
                    "status": task["status"],
                    "summary_text": task.get("summary_text", ""),
                    "ack_text": task.get("ack_text", ""),
                },
                ensure_ascii=False,
            )

        if tool_name == "list_available_engines":
            cfg = self.task_manager.config.get()
            det = self.task_manager.get_detections()
            items = []
            for e in cfg.get("engines", []):
                d = det.get(e["id"])
                items.append(
                    {
                        "id": e["id"],
                        "name": e["name"],
                        "category": e.get("category", ""),
                        "installed": bool(d and d.installed),
                        "enabled": bool(e.get("enabled", False)),
                    }
                )
            return json.dumps({"engines": items}, ensure_ascii=False)

        raise ValueError(f"Unknown tool: {tool_name}")

    async def handle_streamable_http(self, request: Request) -> Response:
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}, status_code=400)

        if isinstance(body, list):
            replies = []
            for item in body:
                if isinstance(item, dict):
                    r = await self.handle_rpc(item)
                    if r is not None:
                        replies.append(r)
            return JSONResponse(replies)

        if isinstance(body, dict):
            reply = await self.handle_rpc(body)
            if reply is None:
                return Response(status_code=202)
            return JSONResponse(reply)

        return JSONResponse({"error": "Invalid JSON-RPC payload"}, status_code=400)

    async def handle_sse(self, request: Request) -> StreamingResponse:
        sid, queue = self.sessions.create()
        token = request.query_params.get("token", "")
        endpoint = f"/mcp/messages?session_id={sid}"
        if token:
            endpoint += f"&token={token}"

        async def _stream():
            try:
                yield f"event: endpoint\ndata: {endpoint}\n\n"
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        msg = await asyncio.wait_for(queue.get(), timeout=15.0)
                        yield f"event: message\ndata: {msg}\n\n"
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
            finally:
                self.sessions.remove(sid)

        return StreamingResponse(_stream(), media_type="text/event-stream")

    async def handle_sse_message(self, request: Request) -> Response:
        sid = request.query_params.get("session_id", "")
        queue = self.sessions.get(sid)
        try:
            body = await request.json()
        except Exception:
            return JSONResponse({"error": "Invalid JSON"}, status_code=400)

        reply = await self.handle_rpc(body) if isinstance(body, dict) else None
        if reply is not None and queue is not None:
            await queue.put(json.dumps(reply, ensure_ascii=False))
        return JSONResponse(reply if reply is not None else {"ok": True}, status_code=202 if queue else 200)
