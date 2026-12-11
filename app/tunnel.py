"""Cloudflare Quick Tunnel (cloudflared) manager with one-click download."""

from __future__ import annotations

import collections
import os
import re
import shutil
import subprocess
import threading
import urllib.request
from pathlib import Path
from typing import Any

from app.paths import get_bin_dir, get_bundled_bin_dir

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
TRYCF_RE = re.compile(r"(https://[a-zA-Z0-9\-]+\.trycloudflare\.com)")


class TunnelManager:
    """Manages an optional cloudflared quick tunnel forwarding only the gateway port."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._public_url: str = ""
        self._mode: str = ""
        self._logs: collections.deque[str] = collections.deque(maxlen=100)
        self._downloading: bool = False
        self._download_error: str = ""
        self._last_error: str = ""

    def find_cloudflared(self) -> str:
        local_bin = get_bin_dir() / "cloudflared.exe"
        if local_bin.is_file():
            return str(local_bin)
        bundled_bin = get_bundled_bin_dir() / "cloudflared.exe"
        if bundled_bin.is_file():
            return str(bundled_bin)
        found = shutil.which("cloudflared") or shutil.which("cloudflared.exe")
        return found or ""

    def is_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def get_status(self) -> dict[str, Any]:
        with self._lock:
            exe = self.find_cloudflared()
            return {
                "installed": bool(exe),
                "binary_path": exe,
                "running": self.is_running(),
                "mode": self._mode,
                "public_url": self._public_url,
                "downloading": self._downloading,
                "download_error": self._download_error,
                "last_error": self._last_error,
                "logs": list(self._logs)[-20:],
            }

    def download_cloudflared(self) -> dict[str, Any]:
        with self._lock:
            if self._downloading:
                return {"ok": False, "message": "正在下载 cloudflared，请稍候..."}
            self._downloading = True
            self._download_error = ""

        target = get_bin_dir() / "cloudflared.exe"
        url = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"

        def _worker() -> None:
            tmp = target.with_suffix(".tmp")
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "QwenGlassesHub/1.0"})
                with urllib.request.urlopen(req, timeout=120) as resp, open(tmp, "wb") as f:
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        f.write(chunk)
                os.replace(tmp, target)
                with self._lock:
                    self._downloading = False
            except Exception as exc:
                try:
                    if tmp.exists():
                        tmp.unlink()
                except OSError:
                    pass
                with self._lock:
                    self._downloading = False
                    self._download_error = f"下载 cloudflared 失败: {exc}"

        threading.Thread(target=_worker, daemon=True, name="CloudflaredDownloader").start()
        return {"ok": True, "message": "已开始后台下载 cloudflared.exe"}

    def start(self, gateway_port: int) -> dict[str, Any]:
        exe = self.find_cloudflared()
        if not exe:
            return {"ok": False, "message": "未检测到 cloudflared，请先点击“一键下载隧道工具”。"}
        if self.is_running():
            return {"ok": True, "message": "隧道已在运行中", "public_url": self._public_url}

        with self._lock:
            self._public_url = ""
            self._mode = "quick"
            self._last_error = ""
            self._logs.clear()
            self._proc = subprocess.Popen(
                [exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{gateway_port}"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            proc = self._proc

        def _reader() -> None:
            if not proc.stdout:
                return
            for raw in iter(proc.stdout.readline, b""):
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                with self._lock:
                    self._logs.append(line)
                    m = TRYCF_RE.search(line)
                    if m:
                        self._public_url = m.group(1)

        threading.Thread(target=_reader, daemon=True, name="CloudflaredReader").start()
        return {"ok": True, "message": "正在建立 Cloudflare 临时 HTTPS 隧道，请等待几秒生成公网域名..."}

    def start_named(self, token: str, public_url: str) -> dict[str, Any]:
        """Start a Cloudflare Named (Fixed) Tunnel using a Zero Trust tunnel token."""
        exe = self.find_cloudflared()
        clean_tok = (token or "").strip()
        clean_url = (public_url or "").strip().rstrip("/")
        if not exe:
            return {"ok": False, "message": "未检测到 cloudflared，请先点击自动下载。"}
        if not clean_tok:
            return {"ok": False, "message": "请填写 Cloudflare 固定隧道 Token。"}

        if self.is_running():
            self.stop()

        with self._lock:
            self._public_url = clean_url
            self._mode = "named"
            self._last_error = ""
            self._logs.clear()
            self._proc = subprocess.Popen(
                [exe, "tunnel", "--no-autoupdate", "run", "--token", clean_tok],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            proc = self._proc

        def _reader() -> None:
            if not proc.stdout:
                return
            for raw in iter(proc.stdout.readline, b""):
                line = raw.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                with self._lock:
                    self._logs.append(line)

        threading.Thread(target=_reader, daemon=True, name="CloudflaredNamedReader").start()
        return {"ok": True, "message": "已启动 Cloudflare 永久固定隧道", "public_url": clean_url}

    def stop(self) -> dict[str, Any]:
        with self._lock:
            proc = self._proc
            self._proc = None
            self._public_url = ""
            self._mode = ""
        if proc and proc.poll() is None:
            if os.name == "nt":
                try:
                    subprocess.run(
                        ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                        capture_output=True,
                        timeout=5,
                        creationflags=CREATE_NO_WINDOW,
                    )
                except Exception:
                    proc.terminate()
            else:
                proc.terminate()
        return {"ok": True, "message": "已停止公网隧道"}
