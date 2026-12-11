"""Task attachment discovery, archiving, and prompt delivery conventions."""

from __future__ import annotations

import base64
import hashlib
import mimetypes
import os
import re
import shutil
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from app.paths import get_artifacts_dir

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg"}
WEIXIN_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
DELIVERABLE_FILE_EXTENSIONS = {
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".zip", ".rar", ".7z", ".tar", ".gz", ".csv", ".txt", ".md",
    ".html", ".htm", ".json", ".xml", ".mp4", ".mov", ".webm",
    ".mp3", ".wav", ".m4a", ".ogg", ".rtf", ".epub",
}
ALL_DELIVERABLE_EXTENSIONS = IMAGE_EXTENSIONS | DELIVERABLE_FILE_EXTENSIONS

IGNORED_DIR_NAMES = {
    ".git", "node_modules", ".venv", "venv", "__pycache__",
    ".pytest_cache", "build", "_internal", "data", ".mypy_cache",
    ".ruff_cache", ".system_generated",
}
IGNORED_FILENAMES = {
    "config.json", "hub.db", "hub.db-shm", "hub.db-wal",
    "runtime.log", "skill.md", "app.ico",
}

MAX_ATTACHMENT_BYTES = 100 * 1024 * 1024  # 100 MB
MAX_ATTACHMENTS_PER_TASK = 10

_FALLBACK_MIME_MAP = {
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".md": "text/markdown",
    ".json": "application/json",
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
}

_ATTACHMENT_LINE_RE = re.compile(r"^\s*(?:[-*•]\s*)?ATTACHMENT\s*[:：]\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE)
_MD_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)\r\n]+)\)")
_WIN_QUOTED_PATH_RE = re.compile(r'["`]([A-Za-z]:[\\/][^"`<>*?\r\n]+?\.[A-Za-z0-9]{2,5})["`]')
_WIN_PLAIN_PATH_RE = re.compile(r'([A-Za-z]:[\\/][^\s"\'`<>|*?\r\n]+?\.[A-Za-z0-9]{2,5})')
_BACKTICK_REL_RE = re.compile(r'`([^`\r\n\\/:*?"<>|]+?\.[A-Za-z0-9]{2,5})`')


def classify_attachment(filename_or_path: str | Path) -> tuple[str, str]:
    """Return (kind, mime_type) where kind is 'image' or 'file'."""
    name = str(filename_or_path)
    ext = Path(name).suffix.lower()
    kind = "image" if ext in IMAGE_EXTENSIONS else "file"
    mime = _FALLBACK_MIME_MAP.get(ext)
    if not mime:
        guessed, _ = mimetypes.guess_type(name)
        mime = guessed or "application/octet-stream"
    return kind, mime


def sanitize_filename(name: str) -> str:
    """Normalize a filename safely for Windows and web downloads."""
    base = Path(str(name or "").replace("\\", "/")).name
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base).strip(" .")
    if not cleaned:
        cleaned = "attachment"
    return cleaned[:180]


def append_artifact_instruction(prompt: str) -> str:
    """Append delivery convention telling CLI engines to emit ATTACHMENT lines for generated deliverables."""
    suffix = (
        "\n\n[文件与图片交付约定] 如果你在本任务中生成了图片或需要交付给用户的文件，"
        "请务必将最终成品保存到当前工作目录（或保留本地文件），并在最终回复末尾为每个交付文件单独输出一行："
        "ATTACHMENT: <文件完整绝对路径>（仅列出实际存在且需要发给用户的成品文件，不要编造路径）。"
    )
    return (prompt or "").rstrip() + suffix


def strip_attachment_markers(text: str) -> str:
    """Remove ATTACHMENT: marker lines from summary text while preserving readable prose."""
    if not text:
        return ""
    lines = text.splitlines()
    kept = [line for line in lines if not _ATTACHMENT_LINE_RE.match(line)]
    return "\n".join(kept).strip()


def get_engine_artifact_dirs(engine_ids: list[str]) -> list[Path]:
    """Return known artifact directories for enabled CLI engines."""
    dirs: list[Path] = []
    id_set = {str(x).lower() for x in (engine_ids or [])}
    if "codex" in id_set:
        codex_home = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))
        dirs.extend(
            [
                codex_home / "generated_images",
                codex_home / "outputs",
                codex_home / "tmp",
            ]
        )
    if "agy" in id_set:
        dirs.append(Path.home() / ".gemini" / "antigravity" / "brain")
        dirs.append(Path.home() / ".gemini" / "antigravity-cli" / "brain")
    return dirs


def _walk_snapshot(root: Path, max_depth: int, max_files: int, out: dict[str, tuple[int, int]]) -> None:
    if not root.is_dir():
        return
    try:
        root_resolved = root.resolve()
    except OSError:
        return

    stack: list[tuple[Path, int]] = [(root_resolved, 0)]
    count = 0
    while stack and count < max_files:
        cur, depth = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    if count >= max_files:
                        break
                    name_lower = entry.name.lower()
                    if entry.is_dir(follow_symlinks=False):
                        if depth < max_depth and name_lower not in IGNORED_DIR_NAMES:
                            stack.append((Path(entry.path), depth + 1))
                    elif entry.is_file(follow_symlinks=False):
                        try:
                            st = entry.stat(follow_symlinks=False)
                            resolved = str(Path(entry.path).resolve())
                            out[resolved] = (st.st_mtime_ns, st.st_size)
                            count += 1
                        except OSError:
                            continue
        except OSError:
            continue


def take_directory_snapshot(workdir: str, engine_ids: list[str]) -> dict[str, tuple[int, int]]:
    """Snapshot file mtime/size in workdir and known engine artifact directories."""
    snap: dict[str, tuple[int, int]] = {}
    if workdir and os.path.isdir(workdir):
        _walk_snapshot(Path(workdir), max_depth=2, max_files=2000, out=snap)
    for d in get_engine_artifact_dirs(engine_ids):
        if d.is_dir():
            _walk_snapshot(d, max_depth=2, max_files=1000, out=snap)
    return snap


def _is_excluded_path(path: Path) -> bool:
    norm_lower = str(path).replace("\\", "/").lower()
    if "/.codex/skills/" in norm_lower or "/node_modules/" in norm_lower:
        return True
    name_lower = path.name.lower()
    if name_lower in IGNORED_FILENAMES or name_lower.startswith("~$"):
        return True
    parts_lower = {p.lower() for p in path.parts}
    if parts_lower & {"node_modules", ".git", "__pycache__", ".pytest_cache", ".system_generated"}:
        return True
    return False


def _clean_candidate_token(raw: str) -> str:
    s = raw.strip().strip("`'\"<>")
    if s.lower().startswith("file:///"):
        s = unquote(s[8:])
        if len(s) >= 2 and s[0] == "/" and s[2] == ":":
            s = s[1:]
    return s.strip()


def _resolve_candidate(token: str, workdir: str) -> Path | None:
    cleaned = _clean_candidate_token(token)
    if not cleaned or cleaned.lower().startswith(("http://", "https://", "data:")):
        return None
    p = Path(cleaned)
    if not p.is_absolute():
        if not workdir:
            return None
        p = Path(workdir) / p
    try:
        resolved = p.resolve()
    except OSError:
        return None
    if not resolved.is_file() or _is_excluded_path(resolved):
        return None
    return resolved


def _is_inside_dir(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except (ValueError, OSError):
        return False


def extract_explicit_paths(
    text: str,
    workdir: str,
    *,
    strict_stderr: bool = False,
    started_at: float = 0.0,
    allowed_dirs: list[Path] | None = None,
) -> list[Path]:
    """Extract existing deliverable file paths from CLI stdout/stderr text."""
    if not text:
        return []

    found: list[Path] = []
    seen: set[str] = set()

    def _add(p: Path | None, from_marker: bool = False) -> None:
        if p is None:
            return
        key = str(p).lower()
        if key in seen:
            return
        if strict_stderr and not from_marker:
            try:
                st = p.stat()
            except OSError:
                return
            if st.st_mtime < started_at - 2.0:
                return
            dirs = list(allowed_dirs or [])
            if workdir and os.path.isdir(workdir):
                dirs.append(Path(workdir))
            if dirs and not any(_is_inside_dir(p, d) for d in dirs):
                return
        seen.add(key)
        found.append(p)

    for m in _ATTACHMENT_LINE_RE.finditer(text):
        _add(_resolve_candidate(m.group(1), workdir), from_marker=True)

    if strict_stderr:
        return found

    for m in _MD_LINK_RE.finditer(text):
        _add(_resolve_candidate(m.group(1), workdir))

    for m in _WIN_QUOTED_PATH_RE.finditer(text):
        _add(_resolve_candidate(m.group(1), workdir))

    for m in _WIN_PLAIN_PATH_RE.finditer(text):
        _add(_resolve_candidate(m.group(1), workdir))

    for m in _BACKTICK_REL_RE.finditer(text):
        _add(_resolve_candidate(m.group(1), workdir))

    return found


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _unique_target_path(dest_dir: Path, filename: str) -> Path:
    safe = sanitize_filename(filename)
    candidate = dest_dir / safe
    if not candidate.exists():
        return candidate
    stem = Path(safe).stem
    ext = Path(safe).suffix
    return dest_dir / f"{stem}_{uuid.uuid4().hex[:6]}{ext}"


def archive_file_for_task(
    task_id: str,
    src_path: Path,
    direction: str = "output",
    display_name: str = "",
) -> dict[str, Any] | None:
    """Copy a deliverable file into data/artifacts/<task_id>/<direction>/ and return DB metadata."""
    try:
        resolved = src_path.resolve()
        if not resolved.is_file():
            return None
        size = resolved.stat().st_size
        if size <= 0 or size > MAX_ATTACHMENT_BYTES:
            return None
    except OSError:
        return None

    filename = sanitize_filename(display_name or resolved.name)
    kind, mime_type = classify_attachment(filename)
    dest_dir = get_artifacts_dir() / sanitize_filename(task_id) / sanitize_filename(direction)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_path = _unique_target_path(dest_dir, filename)

    shutil.copy2(resolved, dest_path)
    sha256 = _sha256_file(dest_path)
    att_id = f"att_{uuid.uuid4().hex[:12]}"
    return {
        "id": att_id,
        "task_id": task_id,
        "direction": direction,
        "kind": kind,
        "filename": filename,
        "mime_type": mime_type,
        "size_bytes": size,
        "storage_path": str(dest_path),
        "original_path": str(resolved),
        "sha256": sha256,
    }


def save_uploaded_bytes_for_task(
    task_id: str,
    filename: str,
    raw_bytes: bytes,
    mime_type: str = "",
    direction: str = "input",
) -> dict[str, Any] | None:
    """Persist raw uploaded bytes into data/artifacts/<task_id>/<direction>/."""
    if not raw_bytes or len(raw_bytes) > MAX_ATTACHMENT_BYTES:
        return None
    safe_name = sanitize_filename(filename)
    kind, inferred_mime = classify_attachment(safe_name)
    effective_mime = (mime_type or "").strip() or inferred_mime
    dest_dir = get_artifacts_dir() / sanitize_filename(task_id) / sanitize_filename(direction)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest_path = _unique_target_path(dest_dir, safe_name)
    dest_path.write_bytes(raw_bytes)
    sha256 = hashlib.sha256(raw_bytes).hexdigest()
    att_id = f"att_{uuid.uuid4().hex[:12]}"
    return {
        "id": att_id,
        "task_id": task_id,
        "direction": direction,
        "kind": kind,
        "filename": safe_name,
        "mime_type": effective_mime,
        "size_bytes": len(raw_bytes),
        "storage_path": str(dest_path),
        "original_path": str(dest_path),
        "sha256": sha256,
    }


def decode_base64_payload(data_b64: str) -> bytes:
    """Decode raw base64 or data URL base64 payload."""
    raw = (data_b64 or "").strip()
    if raw.startswith("data:") and "," in raw:
        raw = raw.split(",", 1)[1]
    return base64.b64decode(raw)


def collect_task_attachments(
    task_id: str,
    workdir: str,
    engine_ids: list[str],
    before_snapshot: dict[str, tuple[int, int]],
    started_at: float,
    stdout_texts: list[str],
    stderr_texts: list[str],
) -> list[dict[str, Any]]:
    """Discover and archive deliverable images/files produced during a task run."""
    engine_dirs = [d for d in get_engine_artifact_dirs(engine_ids) if d.is_dir()]
    candidates: list[Path] = []

    for out in stdout_texts or []:
        candidates.extend(extract_explicit_paths(out, workdir, strict_stderr=False))

    for err in stderr_texts or []:
        candidates.extend(
            extract_explicit_paths(
                err,
                workdir,
                strict_stderr=True,
                started_at=started_at,
                allowed_dirs=engine_dirs,
            )
        )

    after_snapshot = take_directory_snapshot(workdir, engine_ids)
    workdir_resolved = Path(workdir).resolve() if workdir and os.path.isdir(workdir) else None
    cutoff_ns = int((started_at - 2.0) * 1_000_000_000)

    diff_candidates: list[tuple[int, Path]] = []
    for path_str, (mtime_ns, size) in after_snapshot.items():
        if size <= 0 or size > MAX_ATTACHMENT_BYTES:
            continue
        p = Path(path_str)
        if _is_excluded_path(p):
            continue
        if p.name.startswith((".", "~")):
            continue
        ext = p.suffix.lower()
        if ext not in ALL_DELIVERABLE_EXTENSIONS:
            continue

        prev = before_snapshot.get(path_str)
        in_engine_dir = any(_is_inside_dir(p, d) for d in engine_dirs)
        if in_engine_dir:
            if (prev is None or prev != (mtime_ns, size)) and mtime_ns >= cutoff_ns:
                diff_candidates.append((mtime_ns, p))
        elif workdir_resolved is not None and _is_inside_dir(p, workdir_resolved):
            is_new = prev is None
            is_modified_image = prev is not None and prev != (mtime_ns, size) and ext in IMAGE_EXTENSIONS
            if (is_new or is_modified_image) and mtime_ns >= cutoff_ns:
                diff_candidates.append((mtime_ns, p))

    diff_candidates.sort(key=lambda item: item[0], reverse=True)
    candidates.extend(p for _, p in diff_candidates)

    archived: list[dict[str, Any]] = []
    seen_paths: set[str] = set()
    seen_hashes: set[str] = set()

    for cand in candidates:
        if len(archived) >= MAX_ATTACHMENTS_PER_TASK:
            break
        try:
            resolved = cand.resolve()
        except OSError:
            continue
        path_key = str(resolved).lower()
        if path_key in seen_paths or not resolved.is_file() or _is_excluded_path(resolved):
            continue
        seen_paths.add(path_key)

        item = archive_file_for_task(task_id, resolved, direction="output")
        if item is None:
            continue
        sha = item.get("sha256", "")
        if sha and sha in seen_hashes:
            try:
                Path(item["storage_path"]).unlink(missing_ok=True)
            except OSError:
                pass
            continue
        if sha:
            seen_hashes.add(sha)
        archived.append(item)

    return archived
