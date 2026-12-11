"""Windows system notification via tray balloon or non-blocking PowerShell toast."""

from __future__ import annotations

import asyncio
import os
import subprocess
from typing import Any, Callable

from app.notifiers.base import BaseNotifier, NotificationMessage, NotifyResult

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


class WindowsToastNotifier(BaseNotifier):
    channel_id = "windows_toast"
    channel_name = "Windows 桌面弹窗 / 托盘提醒"

    def __init__(self, balloon_fn: Callable[[str, str], bool] | None = None) -> None:
        self.balloon_fn = balloon_fn

    async def send(self, message: NotificationMessage, channel_cfg: dict[str, Any]) -> NotifyResult:
        short_body = (message.summary or "任务已完成").replace("\n", " ")[:180]
        if self.balloon_fn is not None:
            try:
                ok = await asyncio.to_thread(self.balloon_fn, message.title[:60], short_body)
                if ok:
                    return NotifyResult(self.channel_id, self.channel_name, True, "已通过系统托盘弹出通知")
            except Exception:
                pass

        if os.name == "nt":
            def _ps_balloon() -> bool:
                safe_title = message.title[:60].replace("'", "''")
                safe_msg = short_body.replace("'", "''")
                ps = (
                    "Add-Type -AssemblyName System.Windows.Forms;"
                    "$n=New-Object System.Windows.Forms.NotifyIcon;"
                    "$n.Icon=[System.Drawing.SystemIcons]::Information;"
                    "$n.Visible=$true;"
                    f"$n.ShowBalloonTip(4000,'{safe_title}','{safe_msg}',[System.Windows.Forms.ToolTipIcon]::Info);"
                    "Start-Sleep -Milliseconds 1200;$n.Dispose()"
                )
                try:
                    subprocess.Popen(
                        ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        creationflags=CREATE_NO_WINDOW,
                    )
                    return True
                except Exception:
                    return False

            ok = await asyncio.to_thread(_ps_balloon)
            return NotifyResult(
                self.channel_id,
                self.channel_name,
                ok,
                "已触发 Windows 桌面提醒" if ok else "桌面提醒触发失败",
            )

        return NotifyResult(self.channel_id, self.channel_name, False, "仅 Windows 系统支持桌面提醒")
