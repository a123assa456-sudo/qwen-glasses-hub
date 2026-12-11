"""Built-in local QQ client manager: QR login, status panel, contact picker, and OneBot 11 messaging."""

from __future__ import annotations

import base64
import collections
import hashlib
import io
import json
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

import segno

from app.config import ConfigManager
from app.paths import get_qq_dir

if os.name == "nt":
    import winreg
else:  # pragma: no cover
    winreg = None

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

QR_URL_RE = re.compile(r"(https?://(?:ssl\.ptlogin2\.qq\.com|xui\.ptlogin2\.qq\.com|ui\.ptlogin2\.qq\.com|qr\.qq\.com)\S+)", re.I)
WEBUI_TOKEN_RE = re.compile(r"WebUi.*?token[=:\s]+([A-Za-z0-9_\-\.]+)", re.I)


def render_qr_data_url(payload: str) -> str:
    """Render any QR text/URL payload into an SVG data URL using pure-Python segno."""
    qr = segno.make(payload, error="m")
    buf = io.BytesIO()
    qr.save(buf, kind="svg", scale=6, border=2, xmldecl=False)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/svg+xml;base64,{b64}"


def _http_json(
    url: str,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 5.0,
) -> tuple[int, Any]:
    req_headers = {"Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    data: bytes | None = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                return resp.status, json.loads(raw)
            except Exception:
                return resp.status, raw
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace") if exc.fp else str(exc)
        try:
            return exc.code, json.loads(raw)
        except Exception:
            return exc.code, raw


def _detect_qqnt_path(custom_path: str = "") -> str:
    """Locate official QQNT executable on Windows."""
    candidates: list[str] = []
    if custom_path.strip():
        candidates.append(custom_path.strip())
    candidates.extend(
        [
            r"C:\Program Files\Tencent\QQNT\QQ.exe",
            r"C:\Program Files (x86)\Tencent\QQNT\QQ.exe",
            r"D:\Program Files\Tencent\QQNT\QQ.exe",
        ]
    )
    if winreg is not None:
        reg_paths = [
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Tencent\QQNT"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Tencent\QQNT"),
            (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Tencent\QQNT"),
        ]
        for root, sub in reg_paths:
            try:
                with winreg.OpenKey(root, sub) as key:
                    for val_name in ("Install", "InstallPath", "Path"):
                        try:
                            val, _ = winreg.QueryValueEx(key, val_name)
                            if isinstance(val, str) and val.strip():
                                p = Path(val.strip())
                                candidates.append(str(p if p.name.lower() == "qq.exe" else p / "QQ.exe"))
                        except OSError:
                            continue
            except OSError:
                continue

    for c in candidates:
        if c and os.path.isfile(c):
            return str(Path(c).resolve())
    return ""


def _find_napcat_launcher(runtime_dir: Path) -> Path | None:
    if not runtime_dir.exists():
        return None
    preferred = [
        "NapCatWinBootMain.exe",
        "NapCatShell.exe",
        "napcat.bat",
        "launcher-win10.bat",
        "launcher.bat",
    ]
    for name in preferred:
        p = runtime_dir / name
        if p.is_file():
            return p
    # Check one directory deeper (some zips extract into a subfolder)
    for child in runtime_dir.iterdir():
        if child.is_dir():
            for name in preferred:
                p = child / name
                if p.is_file():
                    return p
    return None


def _find_lagrange_exe(lagrange_dir: Path) -> Path | None:
    if not lagrange_dir.exists():
        return None
    for name in ("Lagrange.OneBot.exe", "Lagrange.OneBot"):
        p = lagrange_dir / name
        if p.is_file():
            return p
    for p in lagrange_dir.rglob("Lagrange.OneBot*"):
        if p.is_file() and p.name in {"Lagrange.OneBot.exe", "Lagrange.OneBot"}:
            return p
    return None


class QQClientManager:
    """Manages local QQ runtime (NapCat / Lagrange / external OneBot11), QR login, and messaging."""

    def __init__(self, config: ConfigManager) -> None:
        self.config = config
        self._lock = threading.RLock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._logs: collections.deque[str] = collections.deque(maxlen=250)
        self._discovered_webui_token: str = ""
        self._discovered_qr_url: str = ""
        self._webui_credential: str = ""
        self._last_client_error: str = ""
        self._download_state: dict[str, Any] = {
            "downloading": False,
            "progress": 0,
            "message": "",
            "error": "",
        }

    def _qq_cfg(self) -> dict[str, Any]:
        return self.config.get().get("qq", {})

    def is_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def get_logs(self) -> list[str]:
        with self._lock:
            return list(self._logs)

    def _append_log(self, line: str) -> None:
        text = line.strip()
        if not text:
            return
        with self._lock:
            self._logs.append(text)
            m_qr = QR_URL_RE.search(text)
            if m_qr:
                self._discovered_qr_url = m_qr.group(1)
            m_tok = WEBUI_TOKEN_RE.search(text)
            if m_tok:
                self._discovered_webui_token = m_tok.group(1)

    def _runtime_root(self) -> Path:
        cfg = self._qq_cfg()
        mode = cfg.get("mode", "napcat_managed")
        if mode == "lagrange_managed":
            raw = str(cfg.get("lagrange_dir") or (get_qq_dir() / "lagrange"))
            p = Path(raw)
            exe = _find_lagrange_exe(p)
            return exe.parent if exe else p
        raw = str(cfg.get("runtime_dir") or (get_qq_dir() / "napcat"))
        p = Path(raw)
        launcher = _find_napcat_launcher(p)
        return launcher.parent if launcher else p

    def _ensure_napcat_configs(self, root: Path, uin: str = "") -> None:
        cfg = self._qq_cfg()
        cfg_dir = root / "config"
        cfg_dir.mkdir(parents=True, exist_ok=True)

        webui_path = cfg_dir / "webui.json"
        webui_port = int(cfg.get("webui_port", 6099))
        webui_token = str(cfg.get("webui_token", "")).strip() or "qwenhub"
        webui_data: dict[str, Any] = {}
        if webui_path.is_file():
            try:
                webui_data = json.loads(webui_path.read_text(encoding="utf-8"))
            except Exception:
                webui_data = {}
        webui_data.update(
            {
                "host": "127.0.0.1",
                "port": webui_port,
                "token": webui_token,
                "loginRate": webui_data.get("loginRate", 3),
            }
        )
        webui_path.write_text(json.dumps(webui_data, ensure_ascii=False, indent=2), encoding="utf-8")

        onebot_host = str(cfg.get("onebot_host", "127.0.0.1"))
        onebot_port = int(cfg.get("onebot_port", 3000))
        onebot_token = str(cfg.get("onebot_token", "")).strip()

        def _patch_onebot_file(path: Path) -> None:
            data: dict[str, Any] = {}
            if path.is_file():
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                except Exception:
                    data = {}
            network = data.setdefault("network", {})
            http_servers = list(network.get("httpServers") or [])
            server_entry = {
                "enable": True,
                "name": "qwen_glasses_hub",
                "host": onebot_host,
                "port": onebot_port,
                "enableCors": False,
                "enableWebsocket": False,
                "messagePostFormat": "array",
                "token": onebot_token,
                "debug": False,
            }
            replaced = False
            for idx, item in enumerate(http_servers):
                if isinstance(item, dict) and (item.get("name") == "qwen_glasses_hub" or item.get("port") == onebot_port):
                    http_servers[idx] = server_entry
                    replaced = True
                    break
            if not replaced:
                http_servers.append(server_entry)
            network["httpServers"] = http_servers
            network.setdefault("httpSseServers", [])
            network.setdefault("httpClients", [])
            network.setdefault("websocketServers", [])
            network.setdefault("websocketClients", [])
            data.setdefault("musicSignUrl", "")
            data.setdefault("enableLocalFile2Url", False)
            data.setdefault("parseMultMsg", False)
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

        _patch_onebot_file(cfg_dir / "onebot11.json")
        if uin:
            _patch_onebot_file(cfg_dir / f"onebot11_{uin}.json")

    def _ensure_lagrange_config(self, root: Path) -> None:
        cfg = self._qq_cfg()
        root.mkdir(parents=True, exist_ok=True)
        app_path = root / "appsettings.json"
        data: dict[str, Any] = {}
        if app_path.is_file():
            try:
                data = json.loads(app_path.read_text(encoding="utf-8"))
            except Exception:
                data = {}
        impls = list(data.get("Implementations") or [])
        http_impl = {
            "Type": "Http",
            "Host": str(cfg.get("onebot_host", "127.0.0.1")),
            "Port": int(cfg.get("onebot_port", 3000)),
            "AccessToken": str(cfg.get("onebot_token", "")),
        }
        impls = [i for i in impls if not (isinstance(i, dict) and i.get("Type") == "Http")]
        impls.append(http_impl)
        data["Implementations"] = impls
        app_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def detect_environment(self) -> dict[str, Any]:
        cfg = self._qq_cfg()
        mode = cfg.get("mode", "napcat_managed")
        qqnt_path = _detect_qqnt_path(str(cfg.get("qqnt_path", "")))
        napcat_dir = Path(str(cfg.get("runtime_dir") or (get_qq_dir() / "napcat")))
        lagrange_dir = Path(str(cfg.get("lagrange_dir") or (get_qq_dir() / "lagrange")))
        napcat_launcher = _find_napcat_launcher(napcat_dir)
        lagrange_exe = _find_lagrange_exe(lagrange_dir)

        runtime_installed = bool(
            (mode == "napcat_managed" and napcat_launcher is not None)
            or (mode == "lagrange_managed" and lagrange_exe is not None)
            or (mode == "onebot_external")
        )
        return {
            "mode": mode,
            "qqnt_installed": bool(qqnt_path),
            "qqnt_path": qqnt_path,
            "napcat_installed": napcat_launcher is not None,
            "napcat_launcher": str(napcat_launcher) if napcat_launcher else "",
            "lagrange_installed": lagrange_exe is not None,
            "lagrange_exe": str(lagrange_exe) if lagrange_exe else "",
            "runtime_installed": runtime_installed,
            "download_state": dict(self._download_state),
        }

    def start_client(self) -> dict[str, Any]:
        """Start the configured local QQ runtime process if in managed mode."""
        cfg = self._qq_cfg()
        mode = cfg.get("mode", "napcat_managed")
        if mode == "onebot_external":
            return {"ok": True, "message": "当前为直连外部 OneBot 11 模式，无需启动内置进程。"}

        if self.is_running():
            return {"ok": True, "message": "内置 QQ 客户端已在运行中。"}

        env_info = self.detect_environment()
        if mode == "napcat_managed":
            launcher_str = env_info.get("napcat_launcher", "")
            if not launcher_str:
                return {
                    "ok": False,
                    "message": "尚未检测到 NapCat 内核文件。请点击“一键下载 NapCat 内核”或手动选择已解压的 NapCat 目录。",
                }
            launcher = Path(launcher_str)
            root = launcher.parent
            self._ensure_napcat_configs(root)
            if launcher.suffix.lower() in {".bat", ".cmd"} and os.name == "nt":
                argv = ["cmd.exe", "/c", str(launcher)]
            else:
                argv = [str(launcher)]
            proc_env = os.environ.copy()
            if env_info.get("qqnt_path"):
                proc_env["QQ_PATH"] = env_info["qqnt_path"]
        else:
            exe_str = env_info.get("lagrange_exe", "")
            if not exe_str:
                return {
                    "ok": False,
                    "message": "尚未检测到 Lagrange.OneBot.exe，请先放入对应目录或切换为 NapCat 模式。",
                }
            exe = Path(exe_str)
            root = exe.parent
            self._ensure_lagrange_config(root)
            argv = [str(exe)]
            proc_env = os.environ.copy()

        with self._lock:
            self._logs.clear()
            self._discovered_qr_url = ""
            self._webui_credential = ""
            self._last_client_error = ""
            try:
                self._proc = subprocess.Popen(
                    argv,
                    cwd=str(root),
                    env=proc_env,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
            except OSError as exc:
                if getattr(exc, "winerror", None) == 4551:
                    msg = "Windows 智能应用控制拦截了第三方 QQ 内核程序。强烈建议优先使用上方的「💚 微信官方 Bot」（腾讯官方接口、免装第三方内核），或在高级选项连接外部 OneBot 11。"
                else:
                    msg = f"启动 QQ 内核失败: {exc}"
                self._last_client_error = msg
                self._append_log(msg)
                return {"ok": False, "message": msg}
            proc = self._proc

        def _reader() -> None:
            if not proc.stdout:
                return
            for raw in iter(proc.stdout.readline, b""):
                for enc in ("utf-8", "gbk", "latin-1"):
                    try:
                        self._append_log(raw.decode(enc))
                        break
                    except UnicodeDecodeError:
                        continue

        threading.Thread(target=_reader, daemon=True, name="QQClientLogReader").start()
        return {"ok": True, "message": "已启动内置 QQ 客户端，正在初始化扫码登录服务..."}

    def stop_client(self) -> dict[str, Any]:
        with self._lock:
            proc = self._proc
            self._proc = None
            self._webui_credential = ""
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
        return {"ok": True, "message": "已停止内置 QQ 客户端进程。"}

    def clear_download_error(self) -> None:
        with self._lock:
            if self._download_state.get("error"):
                self._download_state = {
                    "downloading": False,
                    "progress": 0,
                    "message": "",
                    "error": "",
                }

    def download_napcat_runtime(self) -> dict[str, Any]:
        """Download NapCat.Shell Windows zip (with automatic fallback to Lagrange.OneBot) from GitHub."""
        with self._lock:
            if self._download_state["downloading"]:
                return {"ok": False, "message": "正在下载 QQ 运行内核，请稍候。"}
            self._download_state = {
                "downloading": True,
                "progress": 5,
                "message": "正在查询可用的 QQ 内核安装包...",
                "error": "",
            }

        napcat_dir = Path(str(self._qq_cfg().get("runtime_dir") or (get_qq_dir() / "napcat")))
        lagrange_dir = Path(str(self._qq_cfg().get("lagrange_dir") or (get_qq_dir() / "lagrange")))
        napcat_dir.mkdir(parents=True, exist_ok=True)
        lagrange_dir.mkdir(parents=True, exist_ok=True)

        def _fetch_releases(repo: str) -> list[dict[str, Any]]:
            api_url = f"https://api.github.com/repos/{repo}/releases?per_page=5"
            req = urllib.request.Request(api_url, headers={"User-Agent": "QwenGlassesHub/1.0"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data if isinstance(data, list) else []

        def _worker() -> None:
            try:
                chosen = None
                target_mode = "napcat_managed"
                target_dir = napcat_dir

                try:
                    for rel in _fetch_releases("NapNeko/NapCatQQ"):
                        for a in rel.get("assets") or []:
                            name = str(a.get("name", "")).lower()
                            if "napcat.shell" in name and name.endswith(".zip") and "linux" not in name and "arm" not in name:
                                chosen = a
                                break
                        if chosen:
                            break
                except Exception:
                    chosen = None

                if not chosen:
                    target_mode = "lagrange_managed"
                    target_dir = lagrange_dir
                    for rel in _fetch_releases("LagrangeDev/Lagrange.Core"):
                        for a in rel.get("assets") or []:
                            name = str(a.get("name", "")).lower()
                            if "lagrange.onebot" in name and "win-x64" in name and name.endswith(".zip"):
                                chosen = a
                                break
                        if chosen:
                            break

                if not chosen:
                    raise RuntimeError("未找到可用的 NapCat 或 Lagrange Windows 安装包，请检查网络或代理。")

                dl_url = str(chosen["browser_download_url"])
                total = int(chosen.get("size") or 0)
                zip_path = target_dir / "qq_runtime_download.zip"
                self._download_state.update({"progress": 15, "message": f"正在下载 {chosen['name']}..."})

                dl_req = urllib.request.Request(dl_url, headers={"User-Agent": "QwenGlassesHub/1.0"})
                downloaded = 0
                with urllib.request.urlopen(dl_req, timeout=180) as r, open(zip_path, "wb") as f:
                    while True:
                        chunk = r.read(65536)
                        if not chunk:
                            break
                        f.write(chunk)
                        downloaded += len(chunk)
                        if total > 0:
                            pct = min(90, 15 + int(downloaded * 75 / total))
                            self._download_state["progress"] = pct

                self._download_state.update({"progress": 92, "message": f"正在解压 {chosen['name']}..."})
                with zipfile.ZipFile(zip_path, "r") as zf:
                    zf.extractall(target_dir)
                try:
                    zip_path.unlink()
                except OSError:
                    pass

                if target_mode == "lagrange_managed":
                    exe = _find_lagrange_exe(target_dir)
                    self._ensure_lagrange_config(exe.parent if exe else target_dir)
                    self.config.update({"qq": {"mode": "lagrange_managed"}})
                else:
                    self._ensure_napcat_configs(self._runtime_root())

                self._download_state = {
                    "downloading": False,
                    "progress": 100,
                    "message": "QQ 内核已准备就绪，可以启动并扫码登录。",
                    "error": "",
                }
            except Exception as exc:
                self._download_state = {
                    "downloading": False,
                    "progress": 0,
                    "message": "",
                    "error": f"下载 QQ 内核失败（建议使用上方「💚 微信官方 Bot」，或在高级选项手动配置外部 OneBot 11）: {exc}",
                }

        threading.Thread(target=_worker, daemon=True, name="QQRuntimeDownloader").start()
        return {"ok": True, "message": "已开始后台下载 QQ 运行内核"}

    def _webui_base_url(self) -> str:
        port = int(self._qq_cfg().get("webui_port", 6099))
        return f"http://127.0.0.1:{port}"

    def _onebot_base_url(self) -> str:
        cfg = self._qq_cfg()
        host = str(cfg.get("onebot_host", "127.0.0.1")).strip() or "127.0.0.1"
        if host == "0.0.0.0":
            host = "127.0.0.1"
        port = int(cfg.get("onebot_port", 3000))
        return f"http://{host}:{port}"

    def _onebot_headers(self) -> dict[str, str]:
        token = str(self._qq_cfg().get("onebot_token", "")).strip()
        if token:
            return {"Authorization": f"Bearer {token}"}
        return {}

    def _webui_headers(self) -> dict[str, str]:
        cred = self._ensure_webui_auth()
        if cred:
            return {"Authorization": f"Bearer {cred}"}
        return {}

    def _read_webui_token(self) -> str:
        if self._discovered_webui_token:
            return self._discovered_webui_token
        root = self._runtime_root()
        webui_file = root / "config" / "webui.json"
        if webui_file.is_file():
            try:
                data = json.loads(webui_file.read_text(encoding="utf-8"))
                tok = str(data.get("token", "")).strip()
                if tok:
                    return tok
            except Exception:
                pass
        return str(self._qq_cfg().get("webui_token", "")).strip() or "qwenhub"

    def _ensure_webui_auth(self) -> str:
        if self._webui_credential:
            return self._webui_credential
        token = self._read_webui_token()
        if not token:
            return ""
        digest = hashlib.sha256((token + ".napcat").encode("utf-8")).hexdigest()
        try:
            code, body = _http_json(
                f"{self._webui_base_url()}/api/auth/login",
                method="POST",
                payload={"hash": digest},
                timeout=3.0,
            )
            if code == 200 and isinstance(body, dict):
                data = body.get("data") or body
                cred = data.get("Credential") or data.get("credential") or data.get("token") or ""
                if cred:
                    self._webui_credential = str(cred)
                    return self._webui_credential
        except Exception:
            pass
        return ""

    def _call_onebot(self, action: str, payload: dict[str, Any] | None = None, timeout: float = 6.0) -> tuple[bool, Any]:
        url = f"{self._onebot_base_url()}/{action.lstrip('/')}"
        try:
            code, body = _http_json(
                url,
                method="POST",
                payload=payload or {},
                headers=self._onebot_headers(),
                timeout=timeout,
            )
            if code == 200 and isinstance(body, dict):
                retcode = body.get("retcode", 0)
                status = str(body.get("status", "ok")).lower()
                if retcode == 0 or status == "ok":
                    return True, body.get("data")
                return False, body.get("message") or body.get("wording") or f"retcode={retcode}"
            return False, f"HTTP {code}: {body}"
        except Exception as exc:
            return False, str(exc)

    def get_qrcode(self) -> dict[str, Any]:
        """Fetch login QR code as an image Data URL for GUI display."""
        cfg = self._qq_cfg()
        mode = cfg.get("mode", "napcat_managed")
        if mode == "onebot_external":
            return {"ok": False, "message": "当前为外部 OneBot 11 连接模式，请在外部客户端中完成登录。"}

        # 1. Try NapCat WebUI API endpoints
        if mode == "napcat_managed":
            headers = self._webui_headers()
            endpoints = [
                ("POST", "/api/QQLogin/GetQQLoginQrcode", {}),
                ("GET", "/api/QQLogin/GetQQLoginQrcode", None),
                ("POST", "/api/panel/getQQLoginQRcode", {}),
            ]
            for method, path, payload in endpoints:
                try:
                    code, body = _http_json(
                        f"{self._webui_base_url()}{path}",
                        method=method,
                        payload=payload,
                        headers=headers,
                        timeout=4.0,
                    )
                    if code == 200 and isinstance(body, dict):
                        data = body.get("data") if isinstance(body.get("data"), dict) else body
                        qr_str = (
                            data.get("qrcode")
                            or data.get("qrCodeUrl")
                            or data.get("url")
                            or data.get("base64")
                            or ""
                        )
                        if isinstance(qr_str, str) and qr_str.strip():
                            s = qr_str.strip()
                            if s.startswith("data:image/"):
                                return {"ok": True, "qr_image": s, "source": "napcat_webui"}
                            if s.startswith("http://") or s.startswith("https://"):
                                return {
                                    "ok": True,
                                    "qr_image": render_qr_data_url(s),
                                    "qr_url": s,
                                    "source": "napcat_webui_url",
                                }
                            # Raw base64 png
                            return {"ok": True, "qr_image": f"data:image/png;base64,{s}", "source": "napcat_webui_b64"}
                except Exception:
                    continue

        # 2. Check PNG QR files written by NapCat / Lagrange
        root = self._runtime_root()
        for rel in ("qr-0.png", "qrcode.png", "cache/qrcode.png", "data/qrcode.png"):
            p = root / rel
            if p.is_file():
                b64 = base64.b64encode(p.read_bytes()).decode("ascii")
                return {"ok": True, "qr_image": f"data:image/png;base64,{b64}", "source": f"file:{rel}"}
        for p in sorted(root.glob("qr*.png")):
            if p.is_file():
                b64 = base64.b64encode(p.read_bytes()).decode("ascii")
                return {"ok": True, "qr_image": f"data:image/png;base64,{b64}", "source": f"file:{p.name}"}

        # 3. Check QR URL discovered in console logs
        if self._discovered_qr_url:
            return {
                "ok": True,
                "qr_image": render_qr_data_url(self._discovered_qr_url),
                "qr_url": self._discovered_qr_url,
                "source": "process_log",
            }

        return {
            "ok": False,
            "message": "暂未获取到登录二维码，请确认已点击“启动内置 QQ 服务”并等待几秒后刷新。",
        }

    def get_status(self) -> dict[str, Any]:
        """Collect combined environment, process, login, and contact selection status."""
        cfg = self._qq_cfg()
        env_info = self.detect_environment()
        running = self.is_running()
        onebot_url = self._onebot_base_url()

        login_state = "stopped" if (cfg.get("mode") != "onebot_external" and not running) else "waiting_qr"
        uin = ""
        nickname = ""
        online = False
        onebot_ready = False
        status_message = self._last_client_error or (
            "尚未启动内置 QQ 服务" if not running and cfg.get("mode") != "onebot_external" else "等待扫码或连接..."
        )

        # 1. Probe OneBot 11 API
        ok_info, info_data = self._call_onebot("get_login_info", timeout=2.0)
        if ok_info and isinstance(info_data, dict):
            onebot_ready = True
            uin = str(info_data.get("user_id") or "")
            nickname = str(info_data.get("nickname") or "")
            ok_stat, stat_data = self._call_onebot("get_status", timeout=2.0)
            if ok_stat and isinstance(stat_data, dict):
                online = bool(stat_data.get("online", True))
            else:
                online = bool(uin)
            if online and uin:
                login_state = "online"
                status_message = f"已登录：{nickname or uin} ({uin})"
                if cfg.get("mode") == "napcat_managed":
                    # Ensure per-UIN onebot config is also persisted
                    try:
                        self._ensure_napcat_configs(self._runtime_root(), uin=uin)
                    except Exception:
                        pass
            elif uin:
                login_state = "offline"
                status_message = "账号已连接但当前离线"

        # 2. Fallback to NapCat WebUI login info if OneBot isn't up yet
        if not onebot_ready and cfg.get("mode") == "napcat_managed":
            headers = self._webui_headers()
            if headers:
                for path in ("/api/QQLogin/GetQQLoginInfo", "/api/QQLogin/CheckLoginStatus"):
                    try:
                        code, body = _http_json(
                            f"{self._webui_base_url()}{path}",
                            method="POST",
                            payload={},
                            headers=headers,
                            timeout=2.0,
                        )
                        if code == 200 and isinstance(body, dict):
                            data = body.get("data") if isinstance(body.get("data"), dict) else body
                            if data.get("uin"):
                                uin = str(data.get("uin"))
                            if data.get("nick") or data.get("nickname"):
                                nickname = str(data.get("nick") or data.get("nickname"))
                            if data.get("online") is True:
                                online = True
                                login_state = "online"
                                status_message = f"已登录：{nickname or uin} ({uin})"
                                if cfg.get("mode") == "napcat_managed" and uin:
                                    self._ensure_napcat_configs(self._runtime_root(), uin=uin)
                                break
                            elif data.get("isLogin") or data.get("scanned"):
                                login_state = "scanned"
                                status_message = "已扫码，请在手机 QQ 上点击确认登录"
                            elif data.get("qrcode") or running:
                                login_state = "waiting_qr"
                                status_message = "等待手机 QQ 扫码登录"
                    except Exception:
                        continue

        avatar_url = f"https://q1.qlogo.cn/g?b=qq&nk={uin}&s=100" if uin else ""
        return {
            **env_info,
            "client_running": running,
            "login_state": login_state,
            "uin": uin,
            "nickname": nickname,
            "avatar_url": avatar_url,
            "online": online,
            "onebot_ready": onebot_ready,
            "onebot_url": onebot_url,
            "status_message": status_message,
            "notify_self": bool(cfg.get("notify_self", True)),
            "target_users": list(cfg.get("target_users") or []),
            "target_groups": list(cfg.get("target_groups") or []),
            "qq_notifier_enabled": bool(self.config.get().get("notifiers", {}).get("qq", {}).get("enabled", False)),
        }

    def fetch_contacts(self) -> dict[str, Any]:
        """Fetch QQ friends and groups from OneBot 11 API."""
        status = self.get_status()
        self_uin = status.get("uin", "")
        self_nick = status.get("nickname", "")

        ok_f, f_data = self._call_onebot("get_friend_list", timeout=6.0)
        ok_g, g_data = self._call_onebot("get_group_list", timeout=6.0)
        if not ok_f and not ok_g:
            return {
                "ok": False,
                "message": f"拉取好友/群列表失败（请确认 QQ 已扫码登录且 OneBot 11 HTTP 服务已开启）: {f_data}",
                "friends": [],
                "groups": [],
            }

        friends: list[dict[str, Any]] = []
        seen_uids: set[str] = set()
        if self_uin:
            seen_uids.add(self_uin)
            friends.append(
                {
                    "user_id": self_uin,
                    "nickname": self_nick or "当前登录 QQ",
                    "remark": "本人 QQ",
                    "is_self": True,
                }
            )
        if ok_f and isinstance(f_data, list):
            for item in f_data:
                if not isinstance(item, dict):
                    continue
                uid = str(item.get("user_id") or "")
                if not uid or uid in seen_uids:
                    continue
                seen_uids.add(uid)
                friends.append(
                    {
                        "user_id": uid,
                        "nickname": str(item.get("nickname") or ""),
                        "remark": str(item.get("remark") or ""),
                        "is_self": False,
                    }
                )

        groups: list[dict[str, Any]] = []
        if ok_g and isinstance(g_data, list):
            for item in g_data:
                if not isinstance(item, dict):
                    continue
                gid = str(item.get("group_id") or "")
                if not gid:
                    continue
                groups.append(
                    {
                        "group_id": gid,
                        "group_name": str(item.get("group_name") or gid),
                        "member_count": int(item.get("member_count") or 0),
                    }
                )

        return {"ok": True, "friends": friends, "groups": groups, "uin": self_uin}

    def send_private_msg(self, user_id: str | int, message: str) -> tuple[bool, str]:
        try:
            uid: int | str = int(str(user_id).strip())
        except ValueError:
            uid = str(user_id).strip()
        ok, data = self._call_onebot("send_private_msg", {"user_id": uid, "message": message}, timeout=10.0)
        if ok:
            return True, f"已发送给 QQ({uid})"
        return False, f"发送给 QQ({uid}) 失败: {data}"

    def send_group_msg(self, group_id: str | int, message: str) -> tuple[bool, str]:
        try:
            gid: int | str = int(str(group_id).strip())
        except ValueError:
            gid = str(group_id).strip()
        ok, data = self._call_onebot("send_group_msg", {"group_id": gid, "message": message}, timeout=10.0)
        if ok:
            return True, f"已发送给 QQ群({gid})"
        return False, f"发送给 QQ群({gid}) 失败: {data}"
