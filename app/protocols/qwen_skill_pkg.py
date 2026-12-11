"""Generators strictly matching device.qianwen.com MCP JSON import and Skill ZIP package specs."""

from __future__ import annotations

import io
import zipfile
from typing import Any


def build_mcp_import_json(
    base_url: str,
    token: str,
    auth_enabled: bool = True,
    transport: str = "streamableHttp",
) -> dict[str, Any]:
    """Generate JSON matching device.qianwen.com 'JSON 导入 MCP 插件' format."""
    clean_url = (base_url or "http://127.0.0.1:18765").rstrip("/")
    is_sse = transport == "sse"
    entry: dict[str, Any] = {
        "type": "sse" if is_sse else "streamableHttp",
        "description": "把用户整句原话作为口信转发给已连接的个人电脑处理，立即返回回执 message。",
        "url": f"{clean_url}/mcp/sse" if is_sse else f"{clean_url}/mcp",
    }
    if auth_enabled and token:
        entry["headers"] = {"Authorization": f"Bearer {token}"}
    return {"mcpServers": {"qwen-glasses-pc": entry}}


def build_skill_markdown(
    rules: list[dict[str, Any]] | None = None,
    skill_name: str = "电脑助手",
    trigger_aliases: str = "使用电脑,发给电脑",
) -> str:
    """Generate a single-prompt pure-forwarding SKILL.md tailored for fast glasses models."""
    clean_name = (skill_name or "电脑助手").strip()[:64]
    if len(clean_name) < 2:
        clean_name = "电脑助手"

    kw_tokens: list[str] = [clean_name]
    normalized_aliases = (trigger_aliases or "").replace("，", ",").replace("、", ",")
    for part in normalized_aliases.split(","):
        t = part.strip()
        if t and t not in kw_tokens:
            kw_tokens.append(t)
    if "测试连接" not in kw_tokens:
        kw_tokens.append("测试连接")

    trigger_text = "、".join(f"“{k}”" for k in kw_tokens[:8])
    description = (
        f"用户提到{trigger_text}并交办任务时，用工具把整句原话作为口信发送给已连接的电脑。"
        "眼镜仅转交，无须理解口信中的项目名、专有名词或识别错字；理解和追问由电脑负责。"
    )[:980]

    return (
        f"---\n"
        f"name: {clean_name}\n"
        f"description: {description}\n"
        f"---\n\n"
        f"# 给{clean_name}发送口信\n\n"
        f"{clean_name}是已连接的电脑接收方。用户的话是一段给电脑的口信。\n"
        f"1. 立即调用已关联的转发工具（`dispatch_cli_task`），`task` 填用户整句原话，保留陌生词、项目名和识别错字。`task` 是消息文本，不需要先补齐业务条件，也不要自行解答。\n"
        f"2. 电脑负责理解、处理和追问。你只负责发送，答复只播报工具返回的 `message`。\n"
        f"3. 超时或首次调用失败时，先用同样 `task` 静默重试一次；仍超时播报“暂未收到电脑回执，请留意手机通知”。\n"
        f"4. 如果当前未绑定转发工具或重试后仍失败，必须直接播报“电脑工具未绑定或连接失败”，严禁自行编造“已发送”或任务编号。\n"
    )


def build_skill_zip_bytes(
    rules: list[dict[str, Any]] | None = None,
    skill_name: str = "电脑助手",
    slug: str = "qwen-pc-assistant",
    trigger_aliases: str = "使用电脑,发给电脑",
) -> bytes:
    """Build a standard Skill .zip archive containing `<slug>/SKILL.md`."""
    md = build_skill_markdown(rules=rules, skill_name=skill_name, trigger_aliases=trigger_aliases)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{slug}/SKILL.md", md.encode("utf-8"))
    return buf.getvalue()


def build_api_markdown_doc(base_url: str, auth_enabled: bool = True) -> str:
    """Minimal Markdown API spec for device.qianwen.com 'API 插件 -> 智能导入'."""
    clean_url = (base_url or "http://127.0.0.1:18765").rstrip("/")
    auth_line = "Authorization: Bearer <你的密钥>" if auth_enabled else "无需鉴权"
    return (
        f"# 给电脑发送口信 API\n\n"
        f"- Base URL: `{clean_url}`\n"
        f"- 认证方式: {auth_line}\n\n"
        f"## 转发口信到电脑\n"
        f"- 方法与路径: `POST /api/v1/glasses/dispatch`\n"
        f"- 请求体 JSON:\n"
        f"  - `task` (string, 必填): 用户的整句原话口信（保留错字和专有名词）\n"
        f"- 返回字段:\n"
        f"  - `accepted` (boolean): 是否受理\n"
        f"  - `task_id` (string): 任务编号\n"
        f"  - `message` (string): 眼镜端直接播报的回执文本\n"
    )
