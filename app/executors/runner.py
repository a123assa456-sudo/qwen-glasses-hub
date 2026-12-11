"""Async subprocess runner for CLI engines with live output streaming and Windows process tree kill."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time
from pathlib import Path
from typing import Any, Awaitable, Callable

from app.cli_detector import get_augmented_search_paths
from app.executors.base import ExecutionResult, ExecutionSpec, strip_ansi

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
STREAM_LINE_LIMIT = 16 * 1024 * 1024  # 16 MB for single-line NDJSON tool payloads

LineCallback = Callable[[str, str], Awaitable[None]]


def _extract_tool_detail(params: Any) -> str:
    if not isinstance(params, dict):
        return ""
    for key in ("CommandLine", "Path", "path", "query", "url"):
        val = params.get(key)
        if isinstance(val, str) and val.strip():
            single = " ".join(val.strip().split())
            return single[:97] + "..." if len(single) > 100 else single
    return ""


class AgyStreamParser:
    """Parses Antigravity (`agy --output-format stream-json`) NDJSON output."""

    def __init__(self) -> None:
        self.conversation_id: str = ""
        self.text_deltas: list[str] = []
        self.final_response: str = ""
        self.result_status: str = ""
        self.result_error: str = ""
        self.progress_lines: list[str] = []
        self.plain_lines: list[str] = []
        self.error_lines: list[str] = []

    def feed_line(self, line: str) -> list[tuple[str, str]]:
        """Parse one NDJSON line and return (stream_name, display_line) pairs for live logs."""
        stripped = (line or "").strip()
        if not stripped:
            return []
        try:
            obj = json.loads(stripped)
        except (ValueError, TypeError):
            self.plain_lines.append(line)
            return [("stdout", line)]

        if not isinstance(obj, dict):
            self.plain_lines.append(line)
            return [("stdout", line)]

        event = str(obj.get("event") or "")
        out: list[tuple[str, str]] = []

        if event == "init":
            conv_id = str(obj.get("conversation_id") or "").strip()
            self.conversation_id = conv_id
            msg = f"[Antigravity] 会话已启动 ({conv_id[:8]})" if conv_id else "[Antigravity] 会话已启动"
            self.progress_lines.append(msg)
            out.append(("stdout", msg))

        elif event == "step_update":
            su = obj.get("step_update") or {}
            if not isinstance(su, dict):
                return out
            step_idx = su.get("step_index")
            step_type = str(su.get("step_type") or "")
            state = str(su.get("state") or "")

            if step_type == "tool":
                tool_info = su.get("tool_info") or {}
                if not isinstance(tool_info, dict):
                    tool_info = {}
                tool_name = str(su.get("tool_name") or tool_info.get("name") or "tool")
                if state == "ACTIVE":
                    detail = _extract_tool_detail(tool_info.get("parameters"))
                    msg = f"[步骤 {step_idx}] 调用工具: {tool_name}" + (f" ({detail})" if detail else "")
                    self.progress_lines.append(msg)
                    out.append(("stdout", msg))
                elif state == "DONE":
                    dur = su.get("duration_seconds")
                    dur_str = f" ({dur:.1f}s)" if isinstance(dur, (int, float)) else ""
                    msg = f"[步骤 {step_idx}] 工具完成: {tool_name}{dur_str}"
                    self.progress_lines.append(msg)
                    out.append(("stdout", msg))

            elif step_type == "agent_response":
                delta = su.get("text_delta")
                if isinstance(delta, str) and delta:
                    self.text_deltas.append(delta)
                    for dl in delta.splitlines():
                        clean_dl = dl.strip()
                        if clean_dl:
                            out.append(("stdout", clean_dl))

        elif event == "result":
            res = obj.get("result") or {}
            if isinstance(res, dict):
                response = res.get("response")
                if isinstance(response, str) and response.strip():
                    self.final_response = response
                self.result_status = str(res.get("status") or "")
                err = res.get("error")
                if isinstance(err, str) and err.strip():
                    err_clean = err.strip()
                    self.result_error = err_clean
                    self.error_lines.append(err_clean)
                    out.append(("stderr", err_clean))

        elif event == "error" or "error" in obj:
            raw_err = obj.get("error")
            if isinstance(raw_err, dict):
                err_str = str(raw_err.get("message") or raw_err.get("error") or json.dumps(raw_err, ensure_ascii=False))
            else:
                err_str = str(raw_err or obj.get("message") or "")
            err_clean = err_str.strip()
            if err_clean:
                self.error_lines.append(err_clean)
                out.append(("stderr", err_clean))

        return out

    def finalize(self) -> tuple[str, str, bool]:
        """Return (stdout_text, extra_stderr, is_protocol_error) after stream completes."""
        has_answer = bool(self.final_response.strip() or "".join(self.text_deltas).strip())
        if self.final_response.strip():
            stdout_text = self.final_response.strip()
        elif "".join(self.text_deltas).strip():
            stdout_text = "".join(self.text_deltas).strip()
        elif "\n".join(self.plain_lines).strip():
            stdout_text = "\n".join(self.plain_lines).strip()
        elif self.progress_lines:
            stdout_text = "已执行进度（截至终止前）：\n" + "\n".join(self.progress_lines[-15:])
        else:
            stdout_text = ""

        stderr_parts: list[str] = list(self.error_lines)
        if self.result_error and self.result_error not in stderr_parts:
            stderr_parts.append(self.result_error)
        if has_answer and self.progress_lines:
            stderr_parts.append("--- 执行步骤 ---\n" + "\n".join(self.progress_lines))

        extra_stderr = "\n".join(p for p in stderr_parts if p).strip()
        is_protocol_error = self.result_status.upper() in {"ERROR", "FAILED", "CANCELLED"} or (
            not stdout_text and bool(self.error_lines)
        )
        return stdout_text, extra_stderr, is_protocol_error


def _decode_line(raw: bytes) -> str:
    for enc in ("utf-8", "gbk", "latin-1"):
        try:
            return strip_ansi(raw.decode(enc)).rstrip("\n")
        except UnicodeDecodeError:
            continue
    return strip_ansi(raw.decode("utf-8", errors="replace")).rstrip("\n")


def _kill_process_tree(pid: int | None) -> None:
    if not pid:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                capture_output=True,
                timeout=5,
                creationflags=CREATE_NO_WINDOW,
            )
            return
        except Exception:
            pass
    try:
        os.kill(pid, 9)
    except Exception:
        pass


def build_summary(stdout_text: str, stderr_text: str, max_chars: int = 1500) -> str:
    """Create a concise human-readable summary from stdout/stderr."""
    content = (stdout_text or "").strip()
    if not content:
        content = (stderr_text or "").strip()
    if not content:
        return "（命令执行完成，无文本输出）"
    if len(content) <= max_chars:
        return content
    return content[: max_chars - 24].rstrip() + "\n...（输出较长，已截断，完整日志可在桌面端查看）"


async def run_execution(
    spec: ExecutionSpec,
    on_line: LineCallback | None = None,
    cancel_event: asyncio.Event | None = None,
    max_summary_chars: int = 1500,
) -> ExecutionResult:
    """Execute a CLI process asynchronously and stream stdout/stderr lines."""
    started = time.perf_counter()
    ext = Path(spec.executable).suffix.lower()
    if ext in {".cmd", ".bat"} and os.name == "nt":
        argv = ["cmd.exe", "/c", spec.executable, *spec.args]
    elif ext == ".ps1" and os.name == "nt":
        argv = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", spec.executable, *spec.args]
    else:
        argv = [spec.executable, *spec.args]

    env = os.environ.copy()
    aug_paths = get_augmented_search_paths()
    if aug_paths:
        env["PATH"] = os.pathsep.join(aug_paths)
    env.update(
        {
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
            "NO_COLOR": "1",
            "FORCE_COLOR": "0",
        }
    )
    env.update(spec.env)

    if spec.workdir:
        try:
            os.makedirs(spec.workdir, exist_ok=True)
        except OSError:
            pass
    workdir = spec.workdir if spec.workdir and os.path.isdir(spec.workdir) else os.getcwd()

    try:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=workdir,
            env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=STREAM_LINE_LIMIT,
            creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except Exception as exc:
        elapsed = int((time.perf_counter() - started) * 1000)
        msg = f"无法启动进程: {exc}"
        return ExecutionResult(
            engine_id=spec.engine_id,
            engine_name=spec.engine_name,
            status="failed",
            exit_code=-1,
            stdout_text="",
            stderr_text=msg,
            summary_text=msg,
            duration_ms=elapsed,
        )

    stdout_lines: list[str] = []
    stderr_lines: list[str] = []
    agy_parser = AgyStreamParser() if spec.output_parser == "agy_stream_json" else None

    async def _read_line_safe(stream: asyncio.StreamReader) -> bytes:
        try:
            return await stream.readline()
        except ValueError:
            # Drain an oversized line (> STREAM_LINE_LIMIT) without deadlocking the pipe
            chunks: list[bytes] = []
            while True:
                chunk = await stream.read(65536)
                if not chunk:
                    break
                nl_idx = chunk.find(b"\n")
                if nl_idx != -1:
                    chunks.append(chunk[: nl_idx + 1])
                    break
                chunks.append(chunk)
            return b"".join(chunks)

    async def _emit_line(stream_name: str, text: str) -> None:
        if on_line is not None:
            try:
                await on_line(stream_name, text)
            except Exception:
                pass

    async def _pump(stream: asyncio.StreamReader | None, bucket: list[str], stream_name: str) -> None:
        if stream is None:
            return
        while True:
            raw = await _read_line_safe(stream)
            if not raw:
                break
            line = _decode_line(raw)
            if agy_parser is not None and stream_name == "stdout":
                events = agy_parser.feed_line(line)
                for ev_stream, ev_text in events:
                    await _emit_line(ev_stream, ev_text)
            else:
                bucket.append(line)
                await _emit_line(stream_name, line)

    pump_tasks = [
        asyncio.create_task(_pump(proc.stdout, stdout_lines, "stdout")),
        asyncio.create_task(_pump(proc.stderr, stderr_lines, "stderr")),
    ]

    status = "succeeded"
    wait_task = asyncio.create_task(proc.wait())
    cancel_task = asyncio.create_task(cancel_event.wait()) if cancel_event is not None else None

    try:
        wait_set: set[asyncio.Task[Any]] = {wait_task}
        if cancel_task is not None:
            wait_set.add(cancel_task)
        done, _ = await asyncio.wait(
            wait_set,
            timeout=spec.timeout_seconds,
            return_when=asyncio.FIRST_COMPLETED,
        )
        if not done:
            status = "timeout"
            _kill_process_tree(proc.pid)
            try:
                await asyncio.wait_for(wait_task, timeout=5.0)
            except asyncio.TimeoutError:
                pass
        elif cancel_task is not None and cancel_task in done and not wait_task.done():
            status = "cancelled"
            _kill_process_tree(proc.pid)
            try:
                await asyncio.wait_for(wait_task, timeout=5.0)
            except asyncio.TimeoutError:
                pass
    finally:
        if cancel_task is not None and not cancel_task.done():
            cancel_task.cancel()
        if not wait_task.done():
            wait_task.cancel()
        await asyncio.gather(*pump_tasks, return_exceptions=True)

    exit_code = proc.returncode
    if status == "succeeded" and exit_code not in (0, None):
        status = "failed"

    if agy_parser is not None:
        parsed_stdout, parsed_stderr, proto_err = agy_parser.finalize()
        stdout_text = parsed_stdout
        raw_stderr = "\n".join(stderr_lines).strip()
        stderr_text = "\n".join(p for p in (raw_stderr, parsed_stderr) if p).strip()
        if status == "succeeded" and proto_err:
            status = "failed"
    else:
        stdout_text = "\n".join(stdout_lines).strip()
        stderr_text = "\n".join(stderr_lines).strip()
    duration_ms = int((time.perf_counter() - started) * 1000)
    summary = build_summary(stdout_text, stderr_text, max_chars=max_summary_chars)
    if status == "timeout":
        summary = f"执行超时（超过 {spec.timeout_seconds} 秒已自动终止）。\n" + summary
    elif status == "cancelled":
        summary = "任务已被用户手动取消。\n" + summary

    return ExecutionResult(
        engine_id=spec.engine_id,
        engine_name=spec.engine_name,
        status=status,
        exit_code=exit_code,
        stdout_text=stdout_text,
        stderr_text=stderr_text,
        summary_text=summary,
        duration_ms=duration_ms,
    )
