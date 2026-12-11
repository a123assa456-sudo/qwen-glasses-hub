"""Dynamic OpenAPI 3.0.3 schema and Qwen custom agent prompt generator."""

from __future__ import annotations

from typing import Any


def build_openapi_schema(base_url: str, auth_enabled: bool = True) -> dict[str, Any]:
    """Build an OpenAPI 3.0.3 schema importable into Qwen Hardware Platform / Bailian."""
    clean_url = (base_url or "http://127.0.0.1:18765").rstrip("/")
    schema: dict[str, Any] = {
        "openapi": "3.0.3",
        "info": {
            "title": "千问 G1 Pro 眼镜电脑中枢 API",
            "version": "1.0.0",
            "description": "将千问 G1 Pro 眼镜语音/文本指令发送至个人电脑，调度已安装的 AI 编程 CLI 执行并异步回传通知。",
        },
        "servers": [{"url": clean_url, "description": "电脑端网关服务"}],
        "paths": {
            "/api/v1/glasses/dispatch": {
                "post": {
                    "operationId": "dispatchGlassesTask",
                    "summary": "向电脑端中枢派发一条指令任务",
                    "description": "接收来自千问眼镜的指令，匹配关键词规则并调度电脑端已勾选的 CLI 引擎执行，立即返回语音播报回执。",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["instruction"],
                                    "properties": {
                                        "instruction": {
                                            "type": "string",
                                            "description": "用户的完整指令或问题，例如：检查项目代码里的潜在 bug",
                                        },
                                        "keyword": {
                                            "type": "string",
                                            "description": "可选的触发关键词，如 代码检查、整理文档",
                                        },
                                        "workdir": {
                                            "type": "string",
                                            "description": "可选的电脑工作目录路径，不填则按规则或默认目录",
                                        },
                                        "wait_seconds": {
                                            "type": "number",
                                            "description": "可选同步等待秒数（默认 0 立即返回回执，后台异步执行并通知）",
                                        },
                                    },
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": {
                            "description": "派发回执",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {
                                            "accepted": {"type": "boolean"},
                                            "task_id": {"type": "string"},
                                            "status": {"type": "string"},
                                            "reply": {"type": "string"},
                                        },
                                    }
                                }
                            },
                        }
                    },
                }
            },
            "/api/v1/glasses/tasks/{task_id}": {
                "get": {
                    "operationId": "getGlassesTaskStatus",
                    "summary": "查询电脑端任务执行状态与结果",
                    "parameters": [
                        {
                            "name": "task_id",
                            "in": "path",
                            "required": True,
                            "schema": {"type": "string"},
                            "description": "派发接口返回的任务 ID",
                        }
                    ],
                    "responses": {
                        "200": {
                            "description": "任务详情",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "properties": {
                                            "id": {"type": "string"},
                                            "status": {"type": "string"},
                                            "summary_text": {"type": "string"},
                                        },
                                    }
                                }
                            },
                        }
                    },
                }
            },
        },
    }
    if auth_enabled:
        schema["components"] = {
            "securitySchemes": {
                "bearerAuth": {
                    "type": "http",
                    "scheme": "bearer",
                }
            }
        }
        schema["security"] = [{"bearerAuth": []}]
    return schema


def build_recommended_system_prompt(rules: list[dict[str, Any]] | None = None) -> str:
    """Return a concise pure-forwarding System Prompt tailored for fast glasses models."""
    kw_tokens: list[str] = []
    for r in (rules or []):
        if not isinstance(r, dict) or not r.get("enabled", True):
            continue
        for part in str(r.get("keywords", "")).replace("，", ",").split(","):
            t = part.strip()
            if t and t not in kw_tokens:
                kw_tokens.append(t)

    hint = f"（包含但不限于：{', '.join(kw_tokens[:10])}）" if kw_tokens else ""
    return (
        "电脑是已连接的接收方。用户的话是一段给电脑的口信" + hint + "。\n"
        "1. 立即调用转发工具，task/instruction 填用户整句原话，保留陌生词、项目名和识别错字。不需要补齐业务条件，也不要自行解答。\n"
        "2. 电脑负责理解、处理和追问。你只负责发送，答复只播报工具返回的 message。\n"
        "3. 超时仅用同样内容重试一次；仍超时播报“暂未收到电脑回执，请留意手机通知”。"
    )
