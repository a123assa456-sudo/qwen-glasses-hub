"""Build safe argv command lines for built-in and custom CLI engines."""

from __future__ import annotations

import shlex
from typing import Any

from app.executors.base import ExecutionSpec


def _split_extra_args(extra_args: str) -> list[str]:
    text = (extra_args or "").strip()
    if not text:
        return []
    try:
        return shlex.split(text, posix=False)
    except ValueError:
        return text.split()


def build_execution_spec(
    engine: dict[str, Any],
    resolved_path: str,
    prompt: str,
    workdir: str,
) -> ExecutionSpec:
    """Construct an argv-based ExecutionSpec for the given engine preset."""
    eid = str(engine.get("id", ""))
    name = str(engine.get("name", eid))
    model = str(engine.get("model", "")).strip()
    approval = str(engine.get("approval_mode", "auto")).strip().lower()
    timeout_seconds = max(10, int(engine.get("timeout_seconds", 600)))
    extra = _split_extra_args(str(engine.get("extra_args", "")))
    output_parser = ""
    env = {
        str(k): str(v)
        for k, v in (engine.get("env_vars") or {}).items()
        if str(k).strip() and str(v).strip()
    }

    args: list[str] = []

    if eid == "agy":
        args.extend(["-p", prompt])
        if approval in {"yolo", "bypass"}:
            args.append("--dangerously-skip-permissions")
        elif approval in {"auto", "accept-edits", "plan"}:
            args.extend(["--mode", approval])
        if model:
            args.extend(["--model", model])
        has_output_format = any(
            tok == "--output-format" or tok.startswith("--output-format=") for tok in extra
        )
        if not has_output_format:
            args.extend(["--output-format", "stream-json"])
            output_parser = "agy_stream_json"
        else:
            for idx, tok in enumerate(extra):
                if tok == "--output-format" and idx + 1 < len(extra) and extra[idx + 1] == "stream-json":
                    output_parser = "agy_stream_json"
                elif tok == "--output-format=stream-json":
                    output_parser = "agy_stream_json"
        args.extend(extra)

    elif eid == "codex":
        if approval in {"yolo", "bypass"}:
            sandbox_mode = "danger-full-access"
        elif approval in {"read-only", "workspace-write", "danger-full-access"}:
            sandbox_mode = approval
        else:
            sandbox_mode = "workspace-write"
        args.extend(["exec", "--sandbox", sandbox_mode, "--skip-git-repo-check", "--color", "never"])
        if model:
            args.extend(["--model", model])
        args.extend(extra)
        args.append(prompt)

    elif eid == "workbuddy":
        args.extend(["-p", prompt])
        if approval in {"auto", "yolo", "bypass"}:
            args.append("-y")
        if model:
            args.extend(["--model", model])
        args.extend(extra)

    elif eid == "doubao":
        args.extend(["-p", prompt])
        if model:
            args.extend(["--model", model])
        args.extend(extra)

    elif eid == "qwen":
        args.extend(["-p", prompt])
        if approval in {"auto", "yolo"}:
            args.append("--yolo")
            env.setdefault("QWEN_CODE_SUPPRESS_YOLO_WARNING", "1")
        if model:
            env.setdefault("OPENAI_MODEL", model)
        args.extend(extra)

    else:
        tpl = str(engine.get("command_template", "{prompt}")).strip() or "{prompt}"
        tokens = _split_extra_args(tpl)
        # If first token matches executable name or path stem, skip duplicate executable token
        if tokens and tokens[0].lower() in {eid.lower(), "cmd"} and "{prompt}" not in tokens[0]:
            tokens = tokens[1:]
        replaced = False
        for tok in tokens:
            if "{prompt}" in tok:
                args.append(tok.replace("{prompt}", prompt))
                replaced = True
            else:
                args.append(tok)
        if not replaced:
            args.append(prompt)
        args.extend(extra)

    return ExecutionSpec(
        engine_id=eid,
        engine_name=name,
        executable=resolved_path,
        args=args,
        workdir=workdir,
        env=env,
        timeout_seconds=timeout_seconds,
        output_parser=output_parser,
    )
