"""Official Tencent Personal WeChat Bot (iLink / ClawBot HTTP Protocol)."""

from __future__ import annotations

import base64
import ctypes
import hashlib
import json
import os
import random
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from ctypes import wintypes
from pathlib import Path
from typing import Any, Callable

from app.attachments import MAX_ATTACHMENT_BYTES, WEIXIN_IMAGE_EXTENSIONS, classify_attachment
from app.config import ConfigManager
from app.qq_bridge import render_qr_data_url

DEFAULT_ILINK_BASE_URL = "https://ilinkai.weixin.qq.com"
DEFAULT_CDN_BASE_URL = "https://novac2c.cdn.weixin.qq.com/c2c"
ILINK_CLIENT_VERSION = "1"
ILINK_CHANNEL_VERSION = "2.0.1"

MEDIA_TYPE_IMAGE = 1
MEDIA_TYPE_VIDEO = 2
MEDIA_TYPE_FILE = 3
MEDIA_TYPE_VOICE = 4

ITEM_TYPE_TEXT = 1
ITEM_TYPE_IMAGE = 2
ITEM_TYPE_VOICE = 3
ITEM_TYPE_FILE = 4
ITEM_TYPE_VIDEO = 5


_AES_SBOX = (
    0x63, 0x7C, 0x77, 0x7B, 0xF2, 0x6B, 0x6F, 0xC5, 0x30, 0x01, 0x67, 0x2B, 0xFE, 0xD7, 0xAB, 0x76,
    0xCA, 0x82, 0xC9, 0x7D, 0xFA, 0x59, 0x47, 0xF0, 0xAD, 0xD4, 0xA2, 0xAF, 0x9C, 0xA4, 0x72, 0xC0,
    0xB7, 0xFD, 0x93, 0x26, 0x36, 0x3F, 0xF7, 0xCC, 0x34, 0xA5, 0xE5, 0xF1, 0x71, 0xD8, 0x31, 0x15,
    0x04, 0xC7, 0x23, 0xC3, 0x18, 0x96, 0x05, 0x9A, 0x07, 0x12, 0x80, 0xE2, 0xEB, 0x27, 0xB2, 0x75,
    0x09, 0x83, 0x2C, 0x1A, 0x1B, 0x6E, 0x5A, 0xA0, 0x52, 0x3B, 0xD6, 0xB3, 0x29, 0xE3, 0x2F, 0x84,
    0x53, 0xD1, 0x00, 0xED, 0x20, 0xFC, 0xB1, 0x5B, 0x6A, 0xCB, 0xBE, 0x39, 0x4A, 0x4C, 0x58, 0xCF,
    0xD0, 0xEF, 0xAA, 0xFB, 0x43, 0x4D, 0x33, 0x85, 0x45, 0xF9, 0x02, 0x7F, 0x50, 0x3C, 0x9F, 0xA8,
    0x51, 0xA3, 0x40, 0x8F, 0x92, 0x9D, 0x38, 0xF5, 0xBC, 0xB6, 0xDA, 0x21, 0x10, 0xFF, 0xF3, 0xD2,
    0xCD, 0x0C, 0x13, 0xEC, 0x5F, 0x97, 0x44, 0x17, 0xC4, 0xA7, 0x7E, 0x3D, 0x64, 0x5D, 0x19, 0x73,
    0x60, 0x81, 0x4F, 0xDC, 0x22, 0x2A, 0x90, 0x88, 0x46, 0xEE, 0xB8, 0x14, 0xDE, 0x5E, 0x0B, 0xDB,
    0xE0, 0x32, 0x3A, 0x0A, 0x49, 0x06, 0x24, 0x5C, 0xC2, 0xD3, 0xAC, 0x62, 0x91, 0x95, 0xE4, 0x79,
    0xE7, 0xC8, 0x37, 0x6D, 0x8D, 0xD5, 0x4E, 0xA9, 0x6C, 0x56, 0xF4, 0xEA, 0x65, 0x7A, 0xAE, 0x08,
    0xBA, 0x78, 0x25, 0x2E, 0x1C, 0xA6, 0xB4, 0xC6, 0xE8, 0xDD, 0x74, 0x1F, 0x4B, 0xBD, 0x8B, 0x8A,
    0x70, 0x3E, 0xB5, 0x66, 0x48, 0x03, 0xF6, 0x0E, 0x61, 0x35, 0x57, 0xB9, 0x86, 0xC1, 0x1D, 0x9E,
    0xE1, 0xF8, 0x98, 0x11, 0x69, 0xD9, 0x8E, 0x94, 0x9B, 0x1E, 0x87, 0xE9, 0xCE, 0x55, 0x28, 0xDF,
    0x8C, 0xA1, 0x89, 0x0D, 0xBF, 0xE6, 0x42, 0x68, 0x41, 0x99, 0x2D, 0x0F, 0xB0, 0x54, 0xBB, 0x16,
)
_AES_RCON = (0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36)


def _xtime(a: int) -> int:
    return ((a << 1) ^ 0x1B) & 0xFF if (a & 0x80) else (a << 1)


def _aes128_expand_key(key: bytes) -> list[list[int]]:
    rk = [list(key[i : i + 4]) for i in range(0, 16, 4)]
    for i in range(4, 44):
        temp = list(rk[i - 1])
        if i % 4 == 0:
            temp = [_AES_SBOX[temp[1]] ^ _AES_RCON[(i // 4) - 1], _AES_SBOX[temp[2]], _AES_SBOX[temp[3]], _AES_SBOX[temp[0]]]
        rk.append([rk[i - 4][j] ^ temp[j] for j in range(4)])
    return rk


def _aes128_encrypt_block(block: bytes, rk: list[list[int]]) -> bytes:
    s = [[block[r + 4 * c] for c in range(4)] for r in range(4)]
    for c in range(4):
        for r in range(4):
            s[r][c] ^= rk[c][r]
    for rnd in range(1, 11):
        for r in range(4):
            for c in range(4):
                s[r][c] = _AES_SBOX[s[r][c]]
        s[1] = s[1][1:] + s[1][:1]
        s[2] = s[2][2:] + s[2][:2]
        s[3] = s[3][3:] + s[3][:3]
        if rnd < 10:
            for c in range(4):
                a0, a1, a2, a3 = s[0][c], s[1][c], s[2][c], s[3][c]
                t = a0 ^ a1 ^ a2 ^ a3
                s[0][c] ^= t ^ _xtime(a0 ^ a1)
                s[1][c] ^= t ^ _xtime(a1 ^ a2)
                s[2][c] ^= t ^ _xtime(a2 ^ a3)
                s[3][c] ^= t ^ _xtime(a3 ^ a0)
        for c in range(4):
            w = rk[4 * rnd + c]
            for r in range(4):
                s[r][c] ^= w[r]
    return bytes(s[r][c] for c in range(4) for r in range(4))


def _aes128_ecb_pure_python(padded: bytes, key: bytes) -> bytes:
    rk = _aes128_expand_key(key)
    out = bytearray()
    for i in range(0, len(padded), 16):
        out.extend(_aes128_encrypt_block(padded[i : i + 16], rk))
    return bytes(out)


def _aes128_ecb_windows_cng(padded: bytes, key: bytes) -> bytes:
    bcrypt = ctypes.WinDLL("bcrypt")
    NTSTATUS = ctypes.c_long
    BCRYPT_ALG_HANDLE = ctypes.c_void_p
    BCRYPT_KEY_HANDLE = ctypes.c_void_p

    bcrypt.BCryptOpenAlgorithmProvider.argtypes = [ctypes.POINTER(BCRYPT_ALG_HANDLE), wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.ULONG]
    bcrypt.BCryptOpenAlgorithmProvider.restype = NTSTATUS
    bcrypt.BCryptSetProperty.argtypes = [BCRYPT_ALG_HANDLE, wintypes.LPCWSTR, ctypes.c_void_p, wintypes.ULONG, wintypes.ULONG]
    bcrypt.BCryptSetProperty.restype = NTSTATUS
    bcrypt.BCryptGenerateSymmetricKey.argtypes = [
        BCRYPT_ALG_HANDLE, ctypes.POINTER(BCRYPT_KEY_HANDLE), ctypes.c_void_p, wintypes.ULONG,
        ctypes.c_void_p, wintypes.ULONG, wintypes.ULONG,
    ]
    bcrypt.BCryptGenerateSymmetricKey.restype = NTSTATUS
    bcrypt.BCryptEncrypt.argtypes = [
        BCRYPT_KEY_HANDLE, ctypes.c_void_p, wintypes.ULONG, ctypes.c_void_p,
        ctypes.c_void_p, wintypes.ULONG, ctypes.c_void_p, wintypes.ULONG,
        ctypes.POINTER(wintypes.ULONG), wintypes.ULONG,
    ]
    bcrypt.BCryptEncrypt.restype = NTSTATUS
    bcrypt.BCryptDestroyKey.argtypes = [BCRYPT_KEY_HANDLE]
    bcrypt.BCryptDestroyKey.restype = NTSTATUS
    bcrypt.BCryptCloseAlgorithmProvider.argtypes = [BCRYPT_ALG_HANDLE, wintypes.ULONG]
    bcrypt.BCryptCloseAlgorithmProvider.restype = NTSTATUS

    alg = BCRYPT_ALG_HANDLE()
    st = bcrypt.BCryptOpenAlgorithmProvider(ctypes.byref(alg), "AES", None, 0)
    if st != 0:
        raise OSError(f"BCryptOpenAlgorithmProvider failed: 0x{st & 0xFFFFFFFF:08x}")
    try:
        mode = ctypes.create_unicode_buffer("ChainingModeECB")
        st = bcrypt.BCryptSetProperty(alg, "ChainingMode", ctypes.cast(mode, ctypes.c_void_p), ctypes.sizeof(mode), 0)
        if st != 0:
            raise OSError(f"BCryptSetProperty failed: 0x{st & 0xFFFFFFFF:08x}")
        key_buf = ctypes.create_string_buffer(key, len(key))
        key_h = BCRYPT_KEY_HANDLE()
        st = bcrypt.BCryptGenerateSymmetricKey(
            alg, ctypes.byref(key_h), None, 0,
            ctypes.cast(key_buf, ctypes.c_void_p), len(key), 0,
        )
        if st != 0:
            raise OSError(f"BCryptGenerateSymmetricKey failed: 0x{st & 0xFFFFFFFF:08x}")
        try:
            in_buf = ctypes.create_string_buffer(padded, len(padded))
            out_buf = ctypes.create_string_buffer(len(padded))
            out_len = wintypes.ULONG(0)
            st = bcrypt.BCryptEncrypt(
                key_h,
                ctypes.cast(in_buf, ctypes.c_void_p),
                len(padded),
                None,
                None,
                0,
                ctypes.cast(out_buf, ctypes.c_void_p),
                len(padded),
                ctypes.byref(out_len),
                0,
            )
            if st != 0:
                raise OSError(f"BCryptEncrypt failed: 0x{st & 0xFFFFFFFF:08x}")
            return out_buf.raw[: out_len.value]
        finally:
            bcrypt.BCryptDestroyKey(key_h)
    finally:
        bcrypt.BCryptCloseAlgorithmProvider(alg, 0)


def aes_128_ecb_encrypt(data: bytes, key: bytes) -> bytes:
    """Encrypt bytes with AES-128-ECB and PKCS#7 padding."""
    if len(key) != 16:
        raise ValueError("AES-128 key must be 16 bytes")
    pad_len = 16 - (len(data) % 16)
    padded = data + bytes([pad_len] * pad_len)
    if os.name == "nt":
        try:
            return _aes128_ecb_windows_cng(padded, key)
        except Exception:
            pass
    try:
        from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes  # type: ignore

        enc = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
        return enc.update(padded) + enc.finalize()
    except Exception:
        return _aes128_ecb_pure_python(padded, key)


def _build_wechat_uin() -> str:
    val = random.randint(1, 0xFFFFFFFF)
    return base64.b64encode(str(val).encode("utf-8")).decode("ascii")


def _http_call(
    url: str,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 12.0,
) -> tuple[int, Any]:
    req_headers = {"Accept": "application/json", "User-Agent": "QwenGlassesHub/1.0"}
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


def _http_upload_bytes(url: str, data: bytes, timeout: float = 60.0) -> tuple[int, dict[str, str], str]:
    req_headers = {
        "Content-Type": "application/octet-stream",
        "User-Agent": "QwenGlassesHub/1.0",
    }
    req = urllib.request.Request(url, data=data, headers=req_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            headers = {k.lower(): v for k, v in resp.headers.items()}
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, headers, raw
    except urllib.error.HTTPError as exc:
        headers = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
        raw = exc.read().decode("utf-8", errors="replace") if exc.fp else str(exc)
        return exc.code, headers, raw


class WeixinBotManager:
    """Manages official Tencent iLink personal WeChat bot QR login, message sync, and push."""

    def __init__(
        self,
        config: ConfigManager,
        message_handler: Callable[[str, str, dict[str, Any]], str | None] | None = None,
    ) -> None:
        self.config = config
        self._lock = threading.RLock()
        self._qr_token: str = ""
        self._qr_img_content: str = ""
        self._qr_state: str = "idle"  # idle | wait | scaned | confirmed | expired | error
        self._last_error: str = ""
        self._session_expired: bool = False
        self._poll_thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._auth_base_url: str = DEFAULT_ILINK_BASE_URL
        self._cdn_base_url_override: str = ""
        self._message_handler = message_handler
        self._seen_msg_ids: list[str] = []
        self._seen_msg_set: set[str] = set()

    def set_message_handler(
        self, handler: Callable[[str, str, dict[str, Any]], str | None] | None
    ) -> None:
        with self._lock:
            self._message_handler = handler

    def _cfg(self) -> dict[str, Any]:
        return self.config.get().get("weixin_bot", {})

    def _base_url(self) -> str:
        raw = str(self._cfg().get("base_url") or DEFAULT_ILINK_BASE_URL).strip()
        return raw.rstrip("/") or DEFAULT_ILINK_BASE_URL

    def _cdn_base_url(self) -> str:
        if self._cdn_base_url_override:
            return self._cdn_base_url_override.rstrip("/")
        raw = str(self._cfg().get("cdn_base_url") or DEFAULT_CDN_BASE_URL).strip()
        return raw.rstrip("/") or DEFAULT_CDN_BASE_URL

    def _bot_headers(self, bot_token: str) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "AuthorizationType": "ilink_bot_token",
            "Authorization": f"Bearer {bot_token}",
            "X-WECHAT-UIN": _build_wechat_uin(),
        }

    def is_polling(self) -> bool:
        with self._lock:
            return self._poll_thread is not None and self._poll_thread.is_alive()

    def get_status(self) -> dict[str, Any]:
        cfg = self._cfg()
        n_cfg = self.config.get().get("notifiers", {}).get("weixin_official", {})
        bot_token = str(cfg.get("bot_token", "")).strip()
        peer_user_id = str(cfg.get("peer_user_id", "")).strip()
        context_token = str(cfg.get("context_token", "")).strip()
        logged_in = bool(bot_token) and not self._session_expired
        bound = logged_in and bool(peer_user_id and context_token)

        if self._session_expired:
            msg = "微信登录凭证已过期，请点击「微信扫码接入」重新扫码"
        elif not bot_token:
            msg = "尚未扫码接入微信官方 Bot（点击上方按钮即可用手机微信扫码）"
        elif not bound:
            msg = "已扫码登录！请用刚才扫码的手机微信给该助手发任意一句消息（例如“绑定”）以激活推送"
        elif self.is_polling():
            msg = f"微信官方 Bot 已连通并保持同步（接收账号：{peer_user_id}）"
        else:
            msg = f"微信官方 Bot 已绑定（接收账号：{peer_user_id}）"

        return {
            "logged_in": logged_in,
            "bound": bound,
            "polling": self.is_polling(),
            "session_expired": self._session_expired,
            "qr_state": self._qr_state,
            "ilink_bot_id": str(cfg.get("ilink_bot_id", "")),
            "ilink_user_id": str(cfg.get("ilink_user_id", "")),
            "peer_user_id": peer_user_id,
            "enabled": bool(n_cfg.get("enabled", False)),
            "status_message": msg,
            "last_error": self._last_error,
        }

    def start_qr_login(self) -> dict[str, Any]:
        base = self._auth_base_url
        url = f"{base}/ilink/bot/get_bot_qrcode?bot_type=3"
        try:
            code, body = _http_call(
                url,
                method="GET",
                headers={"iLink-App-ClientVersion": ILINK_CLIENT_VERSION},
                timeout=12.0,
            )
            if code != 200 or not isinstance(body, dict):
                raise RuntimeError(f"HTTP {code}: {body}")
            qr_token = str(body.get("qrcode", "")).strip()
            qr_content = str(body.get("qrcode_img_content", "")).strip()
            if not qr_token or not qr_content:
                raise RuntimeError(f"未获取到有效二维码字段: {body}")

            with self._lock:
                self._qr_token = qr_token
                self._qr_img_content = qr_content
                self._qr_state = "wait"
                self._last_error = ""
            qr_image = render_qr_data_url(qr_content)
            return {
                "ok": True,
                "stage": "wait",
                "qr_image": qr_image,
                "qr_url": qr_content,
                "message": "请打开手机微信「扫一扫」，扫描下方官方二维码并确认绑定",
                "status": self.get_status(),
            }
        except Exception as exc:
            err = f"获取微信官方二维码失败: {exc}"
            with self._lock:
                self._qr_state = "error"
                self._last_error = err
            return {"ok": False, "stage": "error", "message": err, "status": self.get_status()}

    def poll_qr_status(self) -> dict[str, Any]:
        with self._lock:
            qr_token = self._qr_token
        if not qr_token:
            return {"ok": False, "stage": "idle", "message": "请先点击获取二维码", "status": self.get_status()}

        qs = urllib.parse.urlencode({"qrcode": qr_token})
        url = f"{self._auth_base_url}/ilink/bot/get_qrcode_status?{qs}"
        try:
            code, body = _http_call(
                url,
                method="GET",
                headers={"iLink-App-ClientVersion": ILINK_CLIENT_VERSION},
                timeout=15.0,
            )
            if code != 200 or not isinstance(body, dict):
                return {
                    "ok": False,
                    "stage": "wait",
                    "message": f"等待扫码状态响应 ({code})",
                    "status": self.get_status(),
                }
            st = str(body.get("status", "wait")).strip().lower()
            with self._lock:
                self._qr_state = st

            if st == "confirmed":
                bot_token = str(body.get("bot_token", "")).strip()
                bot_id = str(body.get("ilink_bot_id", "")).strip()
                user_id = str(body.get("ilink_user_id", "")).strip()
                baseurl = str(body.get("baseurl") or DEFAULT_ILINK_BASE_URL).strip().rstrip("/")
                if not bot_token:
                    return {
                        "ok": False,
                        "stage": "error",
                        "message": "微信已确认但未返回 bot_token，请重试",
                        "status": self.get_status(),
                    }

                prev_cfg = self._cfg()
                same_bot = bool(bot_id and prev_cfg.get("ilink_bot_id") == bot_id)
                wx_patch: dict[str, Any] = {
                    "base_url": baseurl or DEFAULT_ILINK_BASE_URL,
                    "bot_token": bot_token,
                    "ilink_bot_id": bot_id,
                    "ilink_user_id": user_id,
                    "auto_start": True,
                }
                if not same_bot:
                    wx_patch["peer_user_id"] = user_id if user_id.endswith("@im.wechat") else ""
                    wx_patch["context_token"] = ""
                    wx_patch["get_updates_buf"] = ""

                self._session_expired = False
                self._last_error = ""
                self.config.update(
                    {
                        "weixin_bot": wx_patch,
                        "notifiers": {"weixin_official": {"enabled": True}},
                    }
                )
                with self._lock:
                    self._qr_token = ""
                self.start_polling()
                return {
                    "ok": True,
                    "stage": "confirmed",
                    "message": "微信扫码成功！请在手机微信里给这个刚添加的助手发一句“绑定”即可激活推送。",
                    "status": self.get_status(),
                }

            if st == "expired":
                with self._lock:
                    self._qr_token = ""
                return {
                    "ok": False,
                    "stage": "expired",
                    "message": "二维码已过期，请点击重新获取",
                    "status": self.get_status(),
                }

            if st == "scaned":
                return {
                    "ok": True,
                    "stage": "scaned",
                    "message": "已扫描二维码，请在手机微信上点击确认绑定",
                    "status": self.get_status(),
                }

            return {
                "ok": True,
                "stage": "wait",
                "message": "等待手机微信扫码确认...",
                "status": self.get_status(),
            }
        except Exception as exc:
            return {
                "ok": False,
                "stage": "wait",
                "message": f"等待扫码确认: {exc}",
                "status": self.get_status(),
            }

    def process_updates_once(self, timeout: float = 38.0) -> bool:
        """Execute a single /ilink/bot/getupdates long-poll round; returns True to continue."""
        cfg = self._cfg()
        bot_token = str(cfg.get("bot_token", "")).strip()
        if not bot_token:
            return False

        buf = str(cfg.get("get_updates_buf", ""))
        url = f"{self._base_url()}/ilink/bot/getupdates"
        code, body = _http_call(
            url,
            method="POST",
            payload={
                "get_updates_buf": buf,
                "base_info": {"channel_version": ILINK_CHANNEL_VERSION},
            },
            headers=self._bot_headers(bot_token),
            timeout=timeout,
        )
        if code != 200 or not isinstance(body, dict):
            self._last_error = f"sync HTTP {code}: {body}"
            time.sleep(2.0)
            return True

        ret = body.get("ret", 0)
        if ret == -14:
            self._session_expired = True
            self._last_error = "微信 Bot 登录凭证已过期 (ret=-14)"
            return False

        new_buf = body.get("get_updates_buf")
        patch: dict[str, Any] = {}
        if isinstance(new_buf, str) and new_buf != buf:
            patch["get_updates_buf"] = new_buf

        msgs = body.get("msgs") or []
        expected_owner = str(cfg.get("peer_user_id") or "").strip()
        was_bound = bool(expected_owner and str(cfg.get("context_token", "")).strip())
        newly_bound = False
        pending_commands: list[tuple[str, str, dict[str, Any]]] = []
        for m in msgs:
            if not isinstance(m, dict):
                continue
            if int(m.get("message_type") or 1) != 1 or m.get("group_id"):
                continue
            from_uid = str(m.get("from_user_id", "")).strip()
            ctx_tok = str(m.get("context_token", "")).strip()
            if not from_uid:
                continue
            if was_bound and expected_owner and from_uid != expected_owner:
                continue
            if ctx_tok:
                patch["peer_user_id"] = from_uid
                patch["context_token"] = ctx_tok
                expected_owner = from_uid
                if not was_bound:
                    newly_bound = True
                    was_bound = True
            text_parts = []
            for item in m.get("item_list") or []:
                if isinstance(item, dict) and item.get("type") == ITEM_TYPE_TEXT:
                    t = str((item.get("text_item") or {}).get("text") or "")
                    if t:
                        text_parts.append(t)
            text = "\n".join(text_parts).strip()
            msg_id = str(m.get("msg_id") or m.get("message_id") or m.get("client_id") or "").strip()
            if text and expected_owner and from_uid == expected_owner:
                pending_commands.append((text, msg_id, m))

        if patch:
            self.config.update({"weixin_bot": patch})

        if newly_bound:
            self.send_text("✅ 已成功绑定「千问眼镜 AI 助手」！之后电脑执行完成的结果都会自动推送到这个微信对话中。")

        handler = self._message_handler
        if handler is not None and not newly_bound:
            for text, msg_id, raw_msg in pending_commands:
                dedup_key = msg_id or f"{raw_msg.get('create_time', '')}:{hashlib.sha256(text.encode('utf-8')).hexdigest()[:16]}"
                with self._lock:
                    if dedup_key in self._seen_msg_set:
                        continue
                    self._seen_msg_set.add(dedup_key)
                    self._seen_msg_ids.append(dedup_key)
                    if len(self._seen_msg_ids) > 500:
                        old = self._seen_msg_ids.pop(0)
                        self._seen_msg_set.discard(old)
                try:
                    reply = handler(text, msg_id, raw_msg)
                except Exception:
                    reply = None
                if isinstance(reply, str) and reply.strip():
                    self.send_text(reply.strip())

        self._last_error = ""
        return True

    def start_polling(self) -> None:
        cfg = self._cfg()
        if not str(cfg.get("bot_token", "")).strip():
            return
        with self._lock:
            if self._poll_thread is not None and self._poll_thread.is_alive():
                return
            self._stop_event.clear()

            def _loop() -> None:
                while not self._stop_event.is_set():
                    try:
                        cont = self.process_updates_once()
                        if not cont:
                            break
                    except Exception as exc:
                        self._last_error = str(exc)
                        self._stop_event.wait(3.0)

            self._poll_thread = threading.Thread(target=_loop, daemon=True, name="WeixinBotPoller")
            self._poll_thread.start()

    def stop_polling(self) -> None:
        self._stop_event.set()
        with self._lock:
            t = self._poll_thread
            self._poll_thread = None
        if t is not None and t.is_alive():
            t.join(timeout=1.5)

    def _require_ready_session(self) -> tuple[bool, str, str, str, str]:
        cfg = self._cfg()
        bot_token = str(cfg.get("bot_token", "")).strip()
        if not bot_token or self._session_expired:
            return False, "微信官方 Bot 尚未扫码登录或已过期，请先扫码接入", "", "", ""

        to_user = str(cfg.get("peer_user_id", "")).strip()
        ctx_tok = str(cfg.get("context_token", "")).strip()
        if not to_user or not ctx_tok:
            return False, "已完成扫码！请先在手机微信里给该机器人发任意一句消息（例如“绑定”）以激活双向对话", "", "", ""
        return True, "", bot_token, to_user, ctx_tok

    def _send_items_detailed(
        self,
        item_list: list[dict[str, Any]],
        label: str = "消息",
        client_id: str | None = None,
    ) -> dict[str, Any]:
        cid = str(client_id or uuid.uuid4().hex)
        ok_sess, err_msg, bot_token, to_user, ctx_tok = self._require_ready_session()
        if not ok_sess:
            return {
                "ok": False,
                "outcome": "rejected",
                "http_status": None,
                "ret": None,
                "errcode": None,
                "errmsg": err_msg,
                "detail": err_msg,
                "to_user": to_user,
                "client_id": cid,
            }

        url = f"{self._base_url()}/ilink/bot/sendmessage"
        payload = {
            "msg": {
                "from_user_id": "",
                "to_user_id": to_user,
                "client_id": cid,
                "message_type": 2,
                "message_state": 2,
                "context_token": ctx_tok,
                "item_list": item_list,
            },
            "base_info": {"channel_version": ILINK_CHANNEL_VERSION},
        }
        try:
            code, body = _http_call(
                url,
                method="POST",
                payload=payload,
                headers=self._bot_headers(bot_token),
                timeout=15.0,
            )
            if code != 200:
                outcome = "rejected" if 400 <= code < 500 else "unknown"
                detail = f"微信官方推送{label}失败 HTTP {code}: {body}"
                return {
                    "ok": False,
                    "outcome": outcome,
                    "http_status": code,
                    "ret": None,
                    "errcode": None,
                    "errmsg": str(body)[:200],
                    "detail": detail,
                    "to_user": to_user,
                    "client_id": cid,
                }
            if not isinstance(body, dict):
                detail = f"微信官方推送{label}返回非JSON响应，状态未知"
                return {
                    "ok": False,
                    "outcome": "unknown",
                    "http_status": code,
                    "ret": None,
                    "errcode": None,
                    "errmsg": str(body)[:200],
                    "detail": detail,
                    "to_user": to_user,
                    "client_id": cid,
                }
            ret = body.get("ret", 0)
            errcode = body.get("errcode", 0)
            errmsg = str(body.get("errmsg") or "")
            if ret == -14 or errcode == -14:
                self._session_expired = True
                detail = "微信登录凭证已过期 (ret=-14)，请重新扫码"
                return {
                    "ok": False,
                    "outcome": "rejected",
                    "http_status": code,
                    "ret": ret,
                    "errcode": errcode,
                    "errmsg": errmsg or detail,
                    "detail": detail,
                    "to_user": to_user,
                    "client_id": cid,
                }
            if ret in (0, None) and errcode in (0, None) and not errmsg:
                detail = f"已通过微信官方 Bot 推送{label}至 {to_user}"
                return {
                    "ok": True,
                    "outcome": "accepted",
                    "http_status": code,
                    "ret": 0 if ret is None else ret,
                    "errcode": 0 if errcode is None else errcode,
                    "errmsg": "",
                    "detail": detail,
                    "to_user": to_user,
                    "client_id": cid,
                }
            detail = f"微信返回错误 ret={ret} errcode={errcode}: {errmsg or body}"
            return {
                "ok": False,
                "outcome": "rejected",
                "http_status": code,
                "ret": ret,
                "errcode": errcode,
                "errmsg": errmsg or str(body)[:200],
                "detail": detail,
                "to_user": to_user,
                "client_id": cid,
            }
        except Exception as exc:
            detail = f"微信官方推送{label}异常: {exc}"
            return {
                "ok": False,
                "outcome": "unknown",
                "http_status": None,
                "ret": None,
                "errcode": None,
                "errmsg": str(exc),
                "detail": detail,
                "to_user": to_user,
                "client_id": cid,
            }

    def _send_items(self, item_list: list[dict[str, Any]], label: str = "消息") -> tuple[bool, str]:
        res = self._send_items_detailed(item_list, label=label)
        return bool(res["ok"]), str(res["detail"])

    def send_text_detailed(self, text: str, client_id: str | None = None) -> dict[str, Any]:
        return self._send_items_detailed(
            [{"type": ITEM_TYPE_TEXT, "text_item": {"text": text}}],
            label="文本",
            client_id=client_id,
        )

    def send_text(self, text: str) -> tuple[bool, str]:
        return self._send_items([{"type": ITEM_TYPE_TEXT, "text_item": {"text": text}}], label="文本")

    def upload_media(self, file_path: Path | str, media_type: int) -> dict[str, Any]:
        ok_sess, err_msg, bot_token, to_user, _ = self._require_ready_session()
        if not ok_sess:
            raise RuntimeError(err_msg)

        path = Path(file_path)
        if not path.is_file():
            raise FileNotFoundError(f"待发送文件不存在: {path}")
        raw = path.read_bytes()
        rawsize = len(raw)
        if rawsize <= 0:
            raise ValueError(f"文件内容为空，无法发送: {path.name}")
        if rawsize > MAX_ATTACHMENT_BYTES:
            raise ValueError(f"文件过大（{rawsize} 字节），超过微信上传上限")

        rawfilemd5 = hashlib.md5(raw).hexdigest()
        aes_key_bytes = os.urandom(16)
        aes_key_hex = aes_key_bytes.hex()
        aes_key_b64 = base64.b64encode(aes_key_hex.encode("ascii")).decode("ascii")
        filekey = os.urandom(16).hex()

        encrypted = aes_128_ecb_encrypt(raw, aes_key_bytes)
        filesize = len(encrypted)

        url = f"{self._base_url()}/ilink/bot/getuploadurl"
        req_payload = {
            "filekey": filekey,
            "media_type": media_type,
            "to_user_id": to_user,
            "rawsize": rawsize,
            "rawfilemd5": rawfilemd5,
            "filesize": filesize,
            "no_need_thumb": True,
            "aeskey": aes_key_hex,
            "base_info": {"channel_version": ILINK_CHANNEL_VERSION},
        }
        code, body = _http_call(
            url,
            method="POST",
            payload=req_payload,
            headers=self._bot_headers(bot_token),
            timeout=15.0,
        )
        if code != 200 or not isinstance(body, dict):
            raise RuntimeError(f"获取微信上传地址失败 HTTP {code}: {body}")

        ret = body.get("ret", 0)
        if ret == -14:
            self._session_expired = True
            raise RuntimeError("微信登录凭证已过期 (ret=-14)，请重新扫码")
        if ret not in (0, None):
            raise RuntimeError(f"获取微信上传地址返回错误 ret={ret}: {body.get('errmsg', body)}")

        upload_full_url = str(body.get("upload_full_url") or "").strip()
        upload_param = str(body.get("upload_param") or "").strip()
        if upload_full_url:
            cdn_url = upload_full_url
        elif upload_param:
            qs = urllib.parse.urlencode({"encrypted_query_param": upload_param, "filekey": filekey})
            cdn_url = f"{self._cdn_base_url()}/upload?{qs}"
        else:
            raise RuntimeError(f"微信未返回 upload_param 或 upload_full_url: {body}")

        last_err = ""
        download_param = ""
        for attempt in range(2):
            try:
                c_code, c_headers, c_body = _http_upload_bytes(cdn_url, encrypted, timeout=60.0)
                if c_code == 200:
                    download_param = str(c_headers.get("x-encrypted-param") or "").strip()
                    if download_param:
                        break
                    last_err = f"CDN 响应缺少 x-encrypted-param 头 ({c_body[:160]})"
                else:
                    last_err = f"CDN 上传失败 HTTP {c_code}: {c_body[:160]}"
            except Exception as exc:
                last_err = f"CDN 上传异常: {exc}"
            if attempt == 0:
                time.sleep(0.5)

        if not download_param:
            raise RuntimeError(last_err or "CDN 上传失败")

        return {
            "filekey": filekey,
            "download_param": download_param,
            "aes_key_hex": aes_key_hex,
            "aes_key_b64": aes_key_b64,
            "raw_size": rawsize,
            "cipher_size": filesize,
            "raw_md5": rawfilemd5,
            "filename": path.name,
        }

    def send_image(self, file_path: Path | str, filename: str | None = None) -> tuple[bool, str]:
        path = Path(file_path)
        if path.suffix.lower() not in WEIXIN_IMAGE_EXTENSIONS:
            return self.send_file(path, filename=filename)
        try:
            info = self.upload_media(path, MEDIA_TYPE_IMAGE)
            item = {
                "type": ITEM_TYPE_IMAGE,
                "image_item": {
                    "media": {
                        "encrypt_query_param": info["download_param"],
                        "aes_key": info["aes_key_b64"],
                        "encrypt_type": 1,
                    },
                    "mid_size": info["cipher_size"],
                },
            }
            return self._send_items([item], label=f"图片({filename or info['filename']})")
        except Exception as exc:
            return False, f"微信图片发送失败: {exc}"

    def send_file(self, file_path: Path | str, filename: str | None = None) -> tuple[bool, str]:
        path = Path(file_path)
        try:
            info = self.upload_media(path, MEDIA_TYPE_FILE)
            display_name = filename or info["filename"]
            item = {
                "type": ITEM_TYPE_FILE,
                "file_item": {
                    "media": {
                        "encrypt_query_param": info["download_param"],
                        "aes_key": info["aes_key_b64"],
                        "encrypt_type": 1,
                    },
                    "file_name": display_name,
                    "len": str(info["raw_size"]),
                },
            }
            return self._send_items([item], label=f"文件({display_name})")
        except Exception as exc:
            return False, f"微信文件发送失败: {exc}"

    def send_media(
        self, file_path: Path | str, kind: str | None = None, filename: str | None = None
    ) -> tuple[bool, str]:
        path = Path(file_path)
        inferred_kind, _ = classify_attachment(filename or path.name)
        eff_kind = kind or inferred_kind
        if eff_kind == "image" and path.suffix.lower() in WEIXIN_IMAGE_EXTENSIONS:
            return self.send_image(path, filename=filename)
        return self.send_file(path, filename=filename)

    def logout(self) -> dict[str, Any]:
        self.stop_polling()
        with self._lock:
            self._qr_token = ""
            self._qr_img_content = ""
            self._qr_state = "idle"
            self._last_error = ""
            self._session_expired = False
        self.config.update(
            {
                "weixin_bot": {
                    "bot_token": "",
                    "ilink_bot_id": "",
                    "ilink_user_id": "",
                    "peer_user_id": "",
                    "context_token": "",
                    "get_updates_buf": "",
                },
                "notifiers": {"weixin_official": {"enabled": False}},
            }
        )
        return self.get_status()
