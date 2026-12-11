"""Pure-Python Win32 system tray icon, context menu, and balloon notifications via ctypes."""

from __future__ import annotations

import ctypes
import os
import threading
from ctypes import wintypes
from pathlib import Path
from typing import Callable

if os.name == "nt":
    user32 = ctypes.windll.user32
    shell32 = ctypes.windll.shell32
    kernel32 = ctypes.windll.kernel32
else:  # pragma: no cover
    user32 = None
    shell32 = None
    kernel32 = None

WM_USER = 0x0400
WM_TRAYICON = WM_USER + 20
WM_COMMAND = 0x0111
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_QUERYENDSESSION = 0x0011
WM_ENDSESSION = 0x0016
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIF_INFO = 0x00000010
NIIF_INFO = 0x00000001

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040

TPM_LEFTALIGN = 0x0000
TPM_BOTTOMALIGN = 0x0020
TPM_RETURNCMD = 0x0100
TPM_RIGHTBUTTON = 0x0002

MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800
MF_CHECKED = 0x00000008
MF_GRAYED = 0x00000001

CMD_OPEN = 1001
CMD_DETECT = 1002
CMD_AUTOSTART = 1003
CMD_QUIT = 1004


if os.name == "nt":
    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [
            ("style", wintypes.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON),
            ("hCursor", wintypes.HANDLE),
            ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR),
            ("lpszClassName", wintypes.LPCWSTR),
        ]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("hWnd", wintypes.HWND),
            ("uID", wintypes.UINT),
            ("uFlags", wintypes.UINT),
            ("uCallbackMessage", wintypes.UINT),
            ("hIcon", wintypes.HICON),
            ("szTip", wintypes.WCHAR * 128),
            ("dwState", wintypes.DWORD),
            ("dwStateMask", wintypes.DWORD),
            ("szInfo", wintypes.WCHAR * 256),
            ("uTimeoutOrVersion", wintypes.UINT),
            ("szInfoTitle", wintypes.WCHAR * 64),
            ("dwInfoFlags", wintypes.DWORD),
        ]

    class POINT(ctypes.Structure):
        _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]

    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.DefWindowProcW.restype = LRESULT


class Win32Tray:
    """Manages a native Windows notification area icon and menu."""

    def __init__(
        self,
        ico_path: Path,
        tooltip: str,
        on_open: Callable[[], None],
        on_detect: Callable[[], None],
        on_toggle_autostart: Callable[[], None],
        is_autostart: Callable[[], bool],
        on_quit: Callable[[], None],
        status_label: Callable[[], str] | None = None,
    ) -> None:
        self.ico_path = ico_path
        self.tooltip = tooltip[:120]
        self.on_open = on_open
        self.on_detect = on_detect
        self.on_toggle_autostart = on_toggle_autostart
        self.is_autostart = is_autostart
        self.on_quit = on_quit
        self.status_label = status_label
        self._hwnd: int | None = None
        self._hicon: int | None = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._wndproc_ref = None
        self._stopping = False

    def start(self) -> None:
        if os.name != "nt":
            return
        self._thread = threading.Thread(target=self._run_loop, daemon=True, name="Win32TrayThread")
        self._thread.start()
        self._ready.wait(timeout=3.0)

    def stop(self) -> None:
        self._stopping = True
        if os.name != "nt" or not self._hwnd:
            return
        try:
            user32.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)
        except Exception:
            pass

    def show_balloon(self, title: str, message: str) -> bool:
        if os.name != "nt" or not self._hwnd:
            return False
        try:
            nid = NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
            nid.hWnd = self._hwnd
            nid.uID = 1
            nid.uFlags = NIF_INFO
            nid.szInfoTitle = title[:60]
            nid.szInfo = message[:240]
            nid.uTimeoutOrVersion = 4000
            nid.dwInfoFlags = NIIF_INFO
            return bool(shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid)))
        except Exception:
            return False

    def _run_loop(self) -> None:
        hinst = kernel32.GetModuleHandleW(None)
        class_name = "QwenGlassesHubTrayWindow"

        def _wnd_proc(hwnd, msg, wparam, lparam):
            if msg == WM_TRAYICON:
                if lparam in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                    threading.Thread(target=self.on_open, daemon=True).start()
                    return 0
                if lparam == WM_RBUTTONUP:
                    self._show_menu(hwnd)
                    return 0
            elif msg == WM_QUERYENDSESSION:
                return 1
            elif msg == WM_ENDSESSION:
                if wparam:
                    self._stopping = True
                    threading.Thread(target=self.on_quit, daemon=True).start()
                return 0
            elif msg == WM_CLOSE:
                if not self._stopping:
                    self._stopping = True
                    threading.Thread(target=self.on_quit, daemon=True).start()
                self._remove_icon(hwnd)
                user32.DestroyWindow(hwnd)
                return 0
            elif msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        self._wndproc_ref = WNDPROC(_wnd_proc)
        wc = WNDCLASSW()
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = class_name
        user32.RegisterClassW(ctypes.byref(wc))

        hwnd = user32.CreateWindowExW(0, class_name, "QwenGlassesHubTray", 0, 0, 0, 0, 0, None, None, hinst, None)
        self._hwnd = hwnd

        hicon = user32.LoadImageW(None, str(self.ico_path), IMAGE_ICON, 32, 32, LR_LOADFROMFILE)
        if not hicon:
            hicon = user32.LoadIconW(None, 32512)  # IDI_APPLICATION fallback
        self._hicon = hicon

        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = hicon
        nid.szTip = self.tooltip
        shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))
        self._ready.set()

        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    def _remove_icon(self, hwnd: int) -> None:
        try:
            nid = NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
            nid.hWnd = hwnd
            nid.uID = 1
            shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
        except Exception:
            pass

    def _show_menu(self, hwnd: int) -> None:
        hmenu = user32.CreatePopupMenu()
        try:
            if self.status_label:
                user32.AppendMenuW(hmenu, MF_STRING | MF_GRAYED, 0, self.status_label()[:60])
                user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(hmenu, MF_STRING, CMD_OPEN, "打开控制台界面")
            user32.AppendMenuW(hmenu, MF_STRING, CMD_DETECT, "重新检测本机 CLI")
            flags = MF_STRING | (MF_CHECKED if self.is_autostart() else 0)
            user32.AppendMenuW(hmenu, flags, CMD_AUTOSTART, "开机自动启动")
            user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            user32.AppendMenuW(hmenu, MF_STRING, CMD_QUIT, "退出程序")

            pt = POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            user32.SetForegroundWindow(hwnd)
            cmd = user32.TrackPopupMenu(
                hmenu,
                TPM_LEFTALIGN | TPM_BOTTOMALIGN | TPM_RETURNCMD | TPM_RIGHTBUTTON,
                pt.x,
                pt.y,
                0,
                hwnd,
                None,
            )
            if cmd == CMD_OPEN:
                threading.Thread(target=self.on_open, daemon=True).start()
            elif cmd == CMD_DETECT:
                threading.Thread(target=self.on_detect, daemon=True).start()
            elif cmd == CMD_AUTOSTART:
                threading.Thread(target=self.on_toggle_autostart, daemon=True).start()
            elif cmd == CMD_QUIT:
                threading.Thread(target=self.on_quit, daemon=True).start()
        finally:
            user32.DestroyMenu(hmenu)
