"""Main entrypoint for Qwen Glasses Hub desktop application."""

from __future__ import annotations

import argparse
import asyncio
import ctypes
import os
import signal
import sys
import threading
import time
import urllib.request
from pathlib import Path

import uvicorn

from app import APP_DISPLAY_NAME, APP_NAME
from app.autostart import is_autostart_enabled, set_autostart
from app.config import ConfigManager
from app.database import Database
from app.icon_gen import ensure_app_ico
from app.notifiers.manager import NotificationManager
from app.paths import get_data_dir
from app.qq_bridge import QQClientManager
from app.server import create_gateway_app, create_ui_app
from app.support_review_bridge import handle_weixin_review_message
from app.task_manager import TaskManager
from app.tray_win32 import Win32Tray
from app.tunnel import TunnelManager
from app.weixin_bot import WeixinBotManager
from app.window_shell import open_desktop_window


def _acquire_single_instance_mutex() -> tuple[bool, int | None]:
    """Ensure only one instance runs on Windows using a named mutex."""
    if os.environ.get("QWEN_HUB_ALLOW_MULTI", "").strip() == "1":
        return True, None
    if os.name != "nt":
        return True, None
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.CreateMutexW(None, False, f"Global\\{APP_NAME}_SingleInstance")
        last_err = kernel32.GetLastError()
        ERROR_ALREADY_EXISTS = 183
        if last_err == ERROR_ALREADY_EXISTS:
            return False, handle
        return True, handle
    except Exception:
        return True, None


def _wait_local_ui_ready(ui_port: int, timeout: float = 8.0) -> bool:
    deadline = time.time() + timeout
    url = f"http://127.0.0.1:{ui_port}/api/status"
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.0) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            time.sleep(0.15)
    return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=APP_DISPLAY_NAME)
    parser.add_argument("--no-window", action="store_true", help="启动时最小化到托盘，不自动弹出主窗口")
    parser.add_argument("--no-tray", action="store_true", help="不创建系统托盘图标（调试/服务模式）")
    parser.add_argument("--cwd", type=str, default="", help="工作目录")
    args = parser.parse_args(argv)

    if args.cwd and os.path.isdir(args.cwd):
        os.chdir(args.cwd)

    from app.paths import get_logs_dir

    if sys.stdout is None or sys.stderr is None:
        log_file = open(get_logs_dir() / "runtime.log", "a", encoding="utf-8", buffering=1)
        if sys.stdout is None:
            sys.stdout = log_file
        if sys.stderr is None:
            sys.stderr = log_file

    config = ConfigManager()
    cfg = config.get()
    ui_port = int(cfg["server"].get("ui_port", 18766))
    gw_port = int(cfg["server"].get("gateway_port", 18765))
    gw_host = str(cfg["server"].get("gateway_host", "127.0.0.1"))

    acquired, _mutex = _acquire_single_instance_mutex()
    if not acquired:
        if not args.no_window:
            open_desktop_window(f"http://127.0.0.1:{ui_port}")
        return 0

    db = Database()
    qq_manager = QQClientManager(config)
    weixin_bot = WeixinBotManager(
        config,
        message_handler=lambda text, msg_id, raw: handle_weixin_review_message(config, text, msg_id, raw),
    )
    tunnel_manager = TunnelManager()
    notifier_manager = NotificationManager(config, qq_manager=qq_manager, weixin_bot=weixin_bot)
    task_manager = TaskManager(config, db, notifier_manager)

    # Initial CLI detection before serving requests
    task_manager.refresh_detections_sync()

    # Auto-start QQ client if configured
    if cfg.get("qq", {}).get("auto_start_qq"):
        qq_manager.start_client()

    # Auto-start WeChat official Bot polling if logged in
    wx_cfg = cfg.get("weixin_bot", {})
    if wx_cfg.get("bot_token") and wx_cfg.get("auto_start", True):
        weixin_bot.start_polling()

    # Auto-start tunnel on launch (fixed named tunnel or quick tunnel if previously onboarded)
    srv_cfg = cfg.get("server", {})
    cf_token = str(srv_cfg.get("cloudflare_tunnel_token", "")).strip()
    custom_pub = str(srv_cfg.get("public_base_url", "")).strip()
    glasses_cfg = cfg.get("glasses", {})
    if tunnel_manager.find_cloudflared():
        if cf_token:
            tunnel_manager.start_named(cf_token, custom_pub)
        elif not custom_pub and (glasses_cfg.get("connected") or glasses_cfg.get("last_configured_url")):
            tunnel_manager.start(gw_port)

    stop_event = threading.Event()
    servers: list[uvicorn.Server] = []

    def request_quit() -> None:
        if stop_event.is_set():
            return
        stop_event.set()
        for srv in servers:
            srv.should_exit = True

    gateway_app = create_gateway_app(config, task_manager, tunnel_manager)
    ui_app = create_ui_app(
        config,
        task_manager,
        tunnel_manager,
        qq_manager,
        weixin_bot=weixin_bot,
        on_quit=request_quit,
    )

    gw_config = uvicorn.Config(gateway_app, host=gw_host, port=gw_port, log_level="warning", log_config=None)
    ui_config = uvicorn.Config(ui_app, host="127.0.0.1", port=ui_port, log_level="warning", log_config=None)
    gw_server = uvicorn.Server(gw_config)
    ui_server = uvicorn.Server(ui_config)
    servers.extend([gw_server, ui_server])

    def _run_server(srv: uvicorn.Server) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(srv.serve())
        finally:
            loop.close()

    t_gw = threading.Thread(target=_run_server, args=(gw_server,), daemon=True, name="GatewayServer")
    t_ui = threading.Thread(target=_run_server, args=(ui_server,), daemon=True, name="LocalUIServer")
    t_gw.start()
    t_ui.start()

    _wait_local_ui_ready(ui_port, timeout=10.0)

    ico_path = ensure_app_ico(get_data_dir() / "app.ico")
    ui_url = f"http://127.0.0.1:{ui_port}"
    tray: Win32Tray | None = None

    if not args.no_tray and os.name == "nt":
        def _status_text() -> str:
            c = config.get()
            cnt = sum(1 for e in c.get("engines", []) if e.get("enabled"))
            return f"千问眼镜中枢运行中 | 已启用 {cnt} 个 CLI"

        tray = Win32Tray(
            ico_path=ico_path,
            tooltip=APP_DISPLAY_NAME,
            on_open=lambda: open_desktop_window(ui_url),
            on_detect=lambda: task_manager.refresh_detections_sync(),
            on_toggle_autostart=lambda: set_autostart(not is_autostart_enabled()),
            is_autostart=is_autostart_enabled,
            on_quit=request_quit,
            status_label=_status_text,
        )
        tray.start()
        notifier_manager.set_balloon_fn(tray.show_balloon)

    def _handle_sig(*_a) -> None:
        request_quit()

    signal.signal(signal.SIGINT, _handle_sig)
    signal.signal(signal.SIGTERM, _handle_sig)

    if not args.no_window and cfg.get("ui", {}).get("auto_open_window", True):
        open_desktop_window(ui_url)

    try:
        while not stop_event.is_set():
            if not t_gw.is_alive() and not t_ui.is_alive():
                break
            stop_event.wait(0.4)
    finally:
        for srv in servers:
            srv.should_exit = True
        tunnel_manager.stop()
        qq_manager.stop_client()
        weixin_bot.stop_polling()
        if tray is not None:
            tray.stop()
        t_gw.join(timeout=3.0)
        t_ui.join(timeout=3.0)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
