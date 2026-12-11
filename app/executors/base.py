"""Base executor data structures and output sanitization."""

from __future__ import annotations

import re
from dataclasses import dataclass, field


ANSI_ESCAPE_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")


def strip_ansi(text: str) -> str:
    """Remove ANSI escape sequences and normalize line endings."""
    cleaned = ANSI_ESCAPE_RE.sub("", text or "")
    return cleaned.replace("\r\n", "\n").replace("\r", "\n")


@dataclass
class ExecutionSpec:
    engine_id: str
    engine_name: str
    executable: str
    args: list[str]
    workdir: str
    env: dict[str, str] = field(default_factory=dict)
    timeout_seconds: int = 600
    output_parser: str = ""


@dataclass
class ExecutionResult:
    engine_id: str
    engine_name: str
    status: str  # succeeded | failed | timeout | cancelled
    exit_code: int | None
    stdout_text: str
    stderr_text: str
    summary_text: str
    duration_ms: int
