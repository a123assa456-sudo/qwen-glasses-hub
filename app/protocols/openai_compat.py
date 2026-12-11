"""OpenAI-compatible /v1/models and /v1/chat/completions endpoints for glasses agents."""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse

from app.task_manager import TaskManager


def _extract_user_message(messages: list[dict[str, Any]]) -> str:
    for msg in reversed(messages or []):
        if not isinstance(msg, dict):
            continue
        if msg.get("role") == "user":
            content = msg.get("content", "")
            if isinstance(content, str):
                return content.strip()
            if isinstance(content, list):
                texts = [
                    str(part.get("text", ""))
                    for part in content
                    if isinstance(part, dict) and part.get("type") == "text"
                ]
                return "\n".join(t for t in texts if t).strip()
    return ""


async def handle_list_models(request: Request) -> JSONResponse:
    return JSONResponse(
        {
            "object": "list",
            "data": [
                {
                    "id": "qwen-glasses-hub",
                    "object": "model",
                    "created": int(time.time()),
                    "owned_by": "qwen-glasses-hub",
                }
            ],
        }
    )


async def handle_chat_completions(request: Request, task_manager: TaskManager) -> JSONResponse | StreamingResponse:
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": {"message": "Invalid JSON body"}}, status_code=400)

    messages = body.get("messages") or []
    prompt = _extract_user_message(messages)
    if not prompt:
        return JSONResponse({"error": {"message": "No user message found"}}, status_code=400)

    stream = bool(body.get("stream", False))
    wait_seconds = float(body.get("wait_seconds", 0) or 0)

    res = await task_manager.submit_task(
        instruction=prompt,
        source="glasses_openai",
        wait_seconds=wait_seconds,
    )
    reply_text = str(res.get("reply") or "已接收指令")
    if res.get("task_id") and not res.get("completed"):
        reply_text = f"{reply_text}\n（任务编号：{res['task_id']}）"

    cid = f"chatcmpl-{uuid.uuid4().hex[:16]}"
    created = int(time.time())
    model = str(body.get("model", "qwen-glasses-hub"))

    if not stream:
        return JSONResponse(
            {
                "id": cid,
                "object": "chat.completion",
                "created": created,
                "model": model,
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": reply_text},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": len(prompt), "completion_tokens": len(reply_text), "total_tokens": len(prompt) + len(reply_text)},
            }
        )

    async def _sse_chunks():
        chunk1 = {
            "id": cid,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model,
            "choices": [{"index": 0, "delta": {"role": "assistant", "content": reply_text}, "finish_reason": None}],
        }
        chunk2 = {
            "id": cid,
            "object": "chat.completion.chunk",
            "created": created,
            "model": model,
            "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
        }
        yield f"data: {json.dumps(chunk1, ensure_ascii=False)}\n\n"
        yield f"data: {json.dumps(chunk2, ensure_ascii=False)}\n\n"
        yield "data: [DONE]\n\n"

    return StreamingResponse(_sse_chunks(), media_type="text/event-stream")
