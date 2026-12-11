"""Local CLI detection for installed coding agents with strict gating and Windows deep discovery."""

from __future__ import annotations

import concurrent.futures
import glob
import os
import shutil
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

if os.name == "nt":
    import winreg
else:  # pragma: no cover
    winreg = None


CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

BUILTIN_CANDIDATES: dict[str, list[str]] = {
    "agy": ["agy.exe", "agy.cmd", "agy.bat", "agy.ps1", "agy"],
    "codex": ["codex.exe", "codex.cmd", "codex.bat", "codex.ps1", "codex"],
    "workbuddy": [
        "codebuddy.exe",
        "codebuddy.cmd",
        "codebuddy.bat",
        "codebuddy.ps1",
        "workbuddy.exe",
        "workbuddy.cmd",
        "workbuddy.bat",
        "workbuddy.ps1",
        "codebuddy",
        "workbuddy",
    ],
    "doubao": ["doubao.exe", "doubao.cmd", "doubao.bat", "doubao.ps1", "doubao"],
    "qwen": ["qwen.exe", "qwen.cmd", "qwen.bat", "qwen.ps1", "qwen"],
}

EXT_PRIORITY = {".exe": 0, ".cmd": 1, ".bat": 2, ".ps1": 3, ".com": 4}

_last_detection_logs: list[str] = []


def get_last_detection_logs() -> list[str]:
    """Return diagnostic logs from the most recent CLI detection sweep."""
    return list(_last_detection_logs)


@dataclass
class DetectionResult:
    engine_id: str
    installed: bool
    resolved_path: str
    version: str
    source: str
    checked_at: float
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _read_registry_paths() -> list[str]:
    """Read User and Machine PATH entries from Windows registry."""
    if winreg is None:
        return []
    paths: list[str] = []
    targets = [
        (winreg.HKEY_CURRENT_USER, r"Environment"),
        (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
    ]
    for root, subkey in targets:
        try:
            with winreg.OpenKey(root, subkey) as key:
                i = 0
                while True:
                    try:
                        name, val, _ = winreg.EnumValue(key, i)
                        i += 1
                        if name.lower() == "path" and isinstance(val, str):
                            for part in val.split(";"):
                                expanded = os.path.expandvars(part.strip())
                                if expanded:
                                    paths.append(expanded)
                    except OSError:
                        break
        except OSError:
            continue
    return paths


def _read_npmrc_prefixes() -> list[str]:
    """Parse custom npm prefix from ~/.npmrc if present."""
    npmrc = Path(os.environ.get("USERPROFILE", str(Path.home()))) / ".npmrc"
    if not npmrc.is_file():
        return []
    out: list[str] = []
    try:
        for line in npmrc.read_text(encoding="utf-8", errors="ignore").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or stripped.startswith(";"):
                continue
            if "=" in stripped:
                k, v = stripped.split("=", 1)
                if k.strip().lower() == "prefix":
                    p = os.path.expandvars(v.strip().strip('"').strip("'"))
                    if p:
                        out.append(p)
                        out.append(os.path.join(p, "bin"))
    except OSError:
        pass
    return out


def get_augmented_search_paths() -> list[str]:
    """Combine process PATH, Windows registry PATH, npmrc prefixes, and common tool directories."""
    raw_dirs: list[str] = []
    env_path = os.environ.get("PATH", "")
    raw_dirs.extend(p.strip() for p in env_path.split(os.pathsep) if p.strip())
    raw_dirs.extend(_read_registry_paths())
    raw_dirs.extend(_read_npmrc_prefixes())

    user_profile = os.environ.get("USERPROFILE", str(Path.home()))
    app_data = os.environ.get("APPDATA", "")
    local_app_data = os.environ.get("LOCALAPPDATA", "")

    common = [
        os.path.join(app_data, "npm") if app_data else "",
        os.path.join(local_app_data, "pnpm") if local_app_data else "",
        os.path.join(user_profile, ".bun", "bin"),
        os.path.join(local_app_data, "Volta", "bin") if local_app_data else "",
        os.path.join(user_profile, ".npm-global"),
        os.path.join(user_profile, ".npm-global", "bin"),
        os.path.join(local_app_data, "Yarn", "bin") if local_app_data else "",
        os.path.join(user_profile, ".yarn", "bin"),
        r"C:\nvm4w\nodejs",
        os.path.join(local_app_data, "Programs") if local_app_data else "",
        os.path.join(local_app_data, "Microsoft", "WindowsApps") if local_app_data else "",
        os.path.join(local_app_data, "Microsoft", "WinGet", "Links") if local_app_data else "",
        os.path.join(user_profile, ".local", "bin"),
        os.path.join(user_profile, ".codex", "bin"),
        os.path.join(user_profile, ".codex", "plugins", ".plugin-appserver"),
        os.path.join(user_profile, ".gemini", "antigravity", "bin"),
        os.path.join(app_data, "Antigravity", "bin") if app_data else "",
        os.path.join(local_app_data, "Programs", "antigravity", "bin") if local_app_data else "",
        os.path.join(local_app_data, "Programs", "antigravity", "resources", "app", "bin") if local_app_data else "",
        os.path.join(user_profile, ".cargo", "bin"),
        os.path.join(user_profile, "scoop", "shims"),
        r"C:\ProgramData\chocolatey\bin",
        r"C:\Program Files\nodejs",
        r"C:\Program Files (x86)\nodejs",
    ]
    raw_dirs.extend(c for c in common if c)

    if app_data:
        raw_dirs.extend(glob.glob(os.path.join(app_data, "nvm", "v*")))
        raw_dirs.extend(glob.glob(os.path.join(app_data, "fnm", "node-versions", "*", "installation")))
    if local_app_data:
        raw_dirs.extend(glob.glob(os.path.join(local_app_data, "fnm_multishells", "*")))

    seen: set[str] = set()
    unique: list[str] = []
    for d in raw_dirs:
        norm = os.path.normcase(os.path.normpath(d))
        if norm not in seen and os.path.isdir(d):
            seen.add(norm)
            unique.append(d)
    return unique


def _glob_special_candidates(eid: str) -> list[tuple[str, str]]:
    """Probe IDE extensions, WindowsApps packages, and app-bundled CLI binaries."""
    if os.name != "nt":
        return []
    user_profile = os.environ.get("USERPROFILE", str(Path.home()))
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    patterns: list[tuple[str, str]] = []

    if eid == "codex":
        patterns = [
            (os.path.join(user_profile, ".codex", "plugins", ".plugin-appserver", "codex.exe"), "Codex 桌面版内核"),
            (os.path.join(user_profile, ".codex", "bin", "codex.exe"), "Codex 用户目录"),
            (os.path.join(user_profile, ".vscode", "extensions", "openai.*", "bin", "windows-*", "codex.exe"), "VS Code Codex 扩展"),
            (os.path.join(user_profile, ".antigravity", "extensions", "openai.*", "bin", "windows-*", "codex.exe"), "Antigravity Codex 扩展"),
            (os.path.join(user_profile, ".cursor", "extensions", "openai.*", "bin", "windows-*", "codex.exe"), "Cursor Codex 扩展"),
            (r"C:\Program Files\WindowsApps\OpenAI.Codex*\**\codex.exe", "Microsoft Store Codex"),
        ]
        if local_app_data:
            patterns.extend(
                [
                    (os.path.join(local_app_data, "Microsoft", "WinGet", "Packages", "*codex*", "**", "codex.exe"), "WinGet Codex"),
                    (os.path.join(local_app_data, "Programs", "*codex*", "codex.exe"), "本地程序 Codex"),
                ]
            )
    elif eid == "agy":
        if local_app_data:
            patterns = [
                (os.path.join(local_app_data, "Programs", "antigravity", "**", "agy.exe"), "Antigravity 安装目录"),
                (os.path.join(local_app_data, "Programs", "antigravity", "**", "agy.cmd"), "Antigravity 安装目录"),
            ]
    elif eid == "workbuddy":
        if local_app_data:
            patterns = [
                (os.path.join(local_app_data, "Programs", "WorkBuddy*", "**", "workbuddy.exe"), "WorkBuddy 安装目录"),
                (os.path.join(local_app_data, "Programs", "CodeBuddy*", "**", "codebuddy.exe"), "CodeBuddy 安装目录"),
            ]

    hits: list[tuple[str, str]] = []
    for pat, label in patterns:
        try:
            matches = sorted(glob.glob(pat, recursive=True), reverse=True)
            for m in matches:
                if os.path.isfile(m):
                    hits.append((m, label))
        except OSError:
            continue
    return hits


def _where_fallback(names: list[str], env: dict[str, str]) -> list[tuple[str, str]]:
    """Run Windows where.exe to catch registered app execution aliases."""
    if os.name != "nt":
        return []
    hits: list[tuple[str, str]] = []
    for name in names:
        stem = Path(name).stem
        if not stem:
            continue
        try:
            proc = subprocess.run(
                ["where.exe", name],
                capture_output=True,
                env=env,
                timeout=2.0,
                creationflags=CREATE_NO_WINDOW,
            )
            if proc.returncode == 0 and proc.stdout:
                for line in proc.stdout.decode("utf-8", errors="ignore").splitlines():
                    p = line.strip()
                    if p and os.path.isfile(p):
                        hits.append((p, "系统 where.exe"))
        except Exception:
            continue
    return hits


def _probe_version(resolved_path: str, search_path_str: str) -> tuple[bool, str, str]:
    """Run `<cli> --version` safely with augmented PATH to verify execution."""
    ext = Path(resolved_path).suffix.lower()
    if os.name == "nt":
        if ext in {".cmd", ".bat"}:
            cmd = ["cmd.exe", "/c", resolved_path, "--version"]
        elif ext == ".ps1":
            cmd = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", resolved_path, "--version"]
        else:
            cmd = [resolved_path, "--version"]
    else:
        cmd = [resolved_path, "--version"]

    env = os.environ.copy()
    if search_path_str:
        env["PATH"] = search_path_str

    try:
        proc = subprocess.run(
            cmd,
            env=env,
            capture_output=True,
            timeout=5.0,
            creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        raw = (proc.stdout or b"") + (b"\n" + proc.stderr if proc.stderr else b"")
        text = ""
        for enc in ("utf-8", "gbk", "latin-1"):
            try:
                text = raw.decode(enc).strip()
                break
            except UnicodeDecodeError:
                continue
        first_line = next((line.strip() for line in text.splitlines() if line.strip()), "")
        if proc.returncode == 0:
            return True, first_line[:120] or "已安装", ""
        return True, first_line[:120] or "已检测到可执行文件", ""
    except subprocess.TimeoutExpired:
        return True, "已检测到（版本探测超时）", ""
    except OSError as exc:
        return False, "", str(exc)


def _collect_candidates(eid: str, candidates: list[str], search_paths: list[str]) -> list[tuple[str, str]]:
    """Collect and prioritize all existing candidate paths, skipping extensionless POSIX scripts on Windows."""
    path_str = os.pathsep.join(search_paths)
    raw_hits: list[tuple[str, str]] = []

    for d in search_paths:
        for name in candidates:
            p = os.path.join(d, name)
            if os.path.isfile(p):
                raw_hits.append((p, "PATH/常见目录"))

    for name in candidates:
        found = shutil.which(name, path=path_str)
        if found and os.path.isfile(found):
            raw_hits.append((found, "PATH 查找"))

    raw_hits.extend(_glob_special_candidates(eid))

    env = os.environ.copy()
    env["PATH"] = path_str
    stems = list(dict.fromkeys(Path(c).stem for c in candidates if Path(c).stem))
    raw_hits.extend(_where_fallback(stems, env))

    seen: set[str] = set()
    filtered: list[tuple[str, str]] = []
    for p, src in raw_hits:
        norm = os.path.normcase(os.path.normpath(p))
        if norm in seen:
            continue
        ext = Path(p).suffix.lower()
        if os.name == "nt" and ext == "":
            continue
        seen.add(norm)
        filtered.append((str(Path(p)), src))

    filtered.sort(key=lambda item: EXT_PRIORITY.get(Path(item[0]).suffix.lower(), 99))
    return filtered


def detect_single_engine(
    engine: dict[str, Any],
    search_paths: list[str] | None = None,
    logs_out: list[str] | None = None,
) -> DetectionResult:
    """Detect whether a single configured CLI engine is installed on this PC."""
    eid = str(engine.get("id", ""))
    ename = str(engine.get("name", eid))
    custom_path = str(engine.get("custom_path", "")).strip()
    now = time.time()
    paths = search_paths if search_paths is not None else get_augmented_search_paths()
    path_str = os.pathsep.join(paths)

    def _log(msg: str) -> None:
        if logs_out is not None:
            logs_out.append(f"[{eid}] {msg}")

    if custom_path:
        expanded = os.path.expandvars(os.path.expanduser(custom_path))
        target = ""
        source = "手动指定路径"
        if os.path.isfile(expanded):
            target = str(Path(expanded).resolve())
        else:
            found = shutil.which(expanded, path=path_str)
            if found and os.path.isfile(found):
                target = found
                source = "手动指定命令"

        if not target:
            _log(f"{ename}: 自定义路径无效 -> {custom_path}")
            return DetectionResult(
                engine_id=eid,
                installed=False,
                resolved_path="",
                version="",
                source="路径无效",
                checked_at=now,
                error=f"未找到指定文件: {custom_path}",
            )
        ok, version, err = _probe_version(target, path_str)
        _log(f"{ename}: 手动路径探测 {'成功' if ok else '失败'} -> {target} ({version or err})")
        return DetectionResult(
            engine_id=eid,
            installed=ok,
            resolved_path=target if ok else "",
            version=version,
            source=source if ok else "",
            checked_at=now,
            error=err,
        )

    candidates = BUILTIN_CANDIDATES.get(eid)
    if not candidates:
        cmd_tpl = str(engine.get("command_template", "")).strip()
        exe_token = cmd_tpl.split()[0] if cmd_tpl else eid
        candidates = [f"{exe_token}.exe", f"{exe_token}.cmd", f"{exe_token}.bat", f"{exe_token}.ps1", exe_token]

    hits = _collect_candidates(eid, candidates, paths)
    if not hits:
        _log(f"{ename}: 未在常见目录、注册表 PATH 或扩展目录中找到可执行文件")
        return DetectionResult(
            engine_id=eid,
            installed=False,
            resolved_path="",
            version="",
            source="",
            checked_at=now,
            error="未在本机检测到",
        )

    last_err = ""
    for path_hit, source in hits:
        ok, version, err = _probe_version(path_hit, path_str)
        if ok:
            _log(f"{ename}: 已检测到 ({source}) -> {path_hit} [{version}]")
            return DetectionResult(
                engine_id=eid,
                installed=True,
                resolved_path=path_hit,
                version=version,
                source=source,
                checked_at=now,
                error="",
            )
        last_err = err
        _log(f"{ename}: 候选文件无法执行 {path_hit} -> {err}")

    return DetectionResult(
        engine_id=eid,
        installed=False,
        resolved_path="",
        version="",
        source="",
        checked_at=now,
        error=last_err or "检测到文件但无法启动",
    )


def detect_all_engines(engines: list[dict[str, Any]]) -> dict[str, DetectionResult]:
    """Detect all configured CLI engines concurrently and record diagnostic logs."""
    global _last_detection_logs
    search_paths = get_augmented_search_paths()
    logs: list[str] = [
        f"扫描开始（共 {len(search_paths)} 个有效目录）: " + "; ".join(search_paths[:10]) + (" ..." if len(search_paths) > 10 else "")
    ]
    results: dict[str, DetectionResult] = {}
    per_engine_logs: dict[str, list[str]] = {str(e.get("id", "")): [] for e in engines}

    with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, max(1, len(engines)))) as pool:
        future_map = {
            pool.submit(detect_single_engine, engine, search_paths, per_engine_logs[str(engine.get("id", ""))]): str(
                engine.get("id", "")
            )
            for engine in engines
        }
        for future in concurrent.futures.as_completed(future_map):
            eid = future_map[future]
            try:
                res = future.result()
            except Exception as exc:
                res = DetectionResult(
                    engine_id=eid,
                    installed=False,
                    resolved_path="",
                    version="",
                    source="",
                    checked_at=time.time(),
                    error=str(exc),
                )
            results[eid] = res

    for e in engines:
        logs.extend(per_engine_logs.get(str(e.get("id", "")), []))
    _last_detection_logs = logs
    return results
