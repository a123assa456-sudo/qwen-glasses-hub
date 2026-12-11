"""Generate formal Windows installer assets (multi-DPI .ico, wizard BMPs, version_info.txt, markers)."""

from __future__ import annotations

import struct
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app import APP_DISPLAY_NAME, APP_NAME, __version__
from app.icon_gen import ensure_app_ico


def _parse_version_tuple(version_str: str) -> tuple[int, int, int, int]:
    parts = [int(p) for p in version_str.strip().split(".") if p.isdigit()]
    while len(parts) < 4:
        parts.append(0)
    return tuple(parts[:4])  # type: ignore[return-value]


def _write_bmp_24(path: Path, width: int, height: int, pixel_fn) -> None:
    """Write a 24-bit uncompressed Windows BMP (bottom-up rows, 4-byte padded)."""
    row_raw = width * 3
    pad_len = (4 - (row_raw % 4)) % 4
    pad = b"\x00" * pad_len

    rows: list[bytes] = []
    for y in range(height - 1, -1, -1):
        row = bytearray()
        for x in range(width):
            b, g, r = pixel_fn(x, y, width, height)
            row.extend((max(0, min(255, b)), max(0, min(255, g)), max(0, min(255, r))))
        row.extend(pad)
        rows.append(bytes(row))

    pixel_bytes = b"".join(rows)
    file_size = 14 + 40 + len(pixel_bytes)
    bmp_header = struct.pack("<2sIHHI", b"BM", file_size, 0, 0, 54)
    dib_header = struct.pack(
        "<IIIHHIIIIII",
        40,
        width,
        height,
        1,
        24,
        0,
        len(pixel_bytes),
        2835,
        2835,
        0,
        0,
    )
    path.write_bytes(bmp_header + dib_header + pixel_bytes)


def _glasses_banner_pixel(x: int, y: int, w: int, h: int, emblem_cx: float, emblem_cy: float, emblem_r: float) -> tuple[int, int, int]:
    """Render deep indigo-to-cyan gradient with subtle grid glow and smart-glasses silhouette."""
    t = (0.35 * (x / max(1, w - 1))) + (0.65 * (y / max(1, h - 1)))
    b = int(195 - 30 * t)
    g = int(48 + 105 * t)
    r = int(28 + 20 * (1.0 - t))

    # Subtle radial glow behind emblem
    dx = (x - emblem_cx) / max(1.0, emblem_r)
    dy = (y - emblem_cy) / max(1.0, emblem_r)
    d2 = dx * dx + dy * dy
    if d2 < 2.4:
        glow = max(0.0, 1.0 - (d2 / 2.4))
        b = min(255, int(b + 45 * glow))
        g = min(255, int(g + 55 * glow))
        r = min(255, int(r + 18 * glow))

    # Stylized rounded badge + glasses silhouette
    dist = max(abs(dx), abs(dy))
    corner = (max(0.0, abs(dx) - 0.55) ** 2 + max(0.0, abs(dy) - 0.55) ** 2) ** 0.5
    if dist <= 0.94 and corner <= 0.40:
        t_badge = (dx + dy + 2.0) / 4.0
        b = int(235 - 35 * t_badge)
        g = int(115 + 75 * t_badge)
        r = int(75 + 45 * (1.0 - t_badge))

        in_left = (-0.68 <= dx <= -0.14) and (-0.24 <= dy <= 0.18)
        in_right = (0.14 <= dx <= 0.68) and (-0.24 <= dy <= 0.18)
        in_bridge = (-0.16 <= dx <= 0.16) and (-0.14 <= dy <= -0.04)
        if in_left or in_right:
            border = (
                (in_left and (dx < -0.58 or dx > -0.24 or dy < -0.15 or dy > 0.09))
                or (in_right and (dx < 0.24 or dx > 0.58 or dy < -0.15 or dy > 0.09))
            )
            if border:
                b, g, r = 255, 255, 255
            else:
                b, g, r = 248, 224, 150
        elif in_bridge:
            b, g, r = 255, 255, 255

        if ((dx - 0.54) ** 2 + (dy + 0.10) ** 2) <= 0.006:
            b, g, r = 130, 245, 90

    return b, g, r


def _build_version_info(version_str: str) -> str:
    ver_tuple = _parse_version_tuple(version_str)
    ver_dot = ".".join(str(x) for x in ver_tuple)
    return f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={ver_tuple},
    prodvers={ver_tuple},
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo(
      [
        StringTable(
          u'080404b0',
          [
            StringStruct(u'CompanyName', u'Qwen Glasses Hub'),
            StringStruct(u'FileDescription', u'{APP_DISPLAY_NAME} ({APP_NAME})'),
            StringStruct(u'FileVersion', u'{ver_dot}'),
            StringStruct(u'InternalName', u'{APP_NAME}'),
            StringStruct(u'LegalCopyright', u'Copyright (C) 2026 Qwen Glasses Hub'),
            StringStruct(u'OriginalFilename', u'{APP_NAME}.exe'),
            StringStruct(u'ProductName', u'{APP_DISPLAY_NAME}'),
            StringStruct(u'ProductVersion', u'{version_str}')
          ]
        )
      ]
    ),
    VarFileInfo([VarStruct(u'Translation', [2052, 1200])])
  ]
)
"""


def _build_install_info_zh(version_str: str) -> str:
    return f"""欢迎安装 {APP_DISPLAY_NAME}（v{version_str}）

本软件是专为千问 G1 Pro AI 眼镜打造的本地桌面中枢，支持将眼镜语音指令安全路由到本机编程智能体 CLI，并通过 QQ、微信或桌面通知回传结果。

核心特性：
1. 本机智能体协同：自动识别 Antigravity、Codex、腾讯 WorkBuddy/CodeBuddy、豆包 CLI、阿里 Qwen Code 等本机工具，支持关键词精确路由。
2. 三分钟眼镜接入：内置 Cloudflare 隧道支持（安装包可选内置 cloudflared），一键生成标准 MCP Server 与 OpenAPI Schema。
3. 多通道通知回传：支持 QQ 扫码/好友群推送、微信 Bot、企业微信、钉钉、飞书及 Windows 桌面弹窗。

隐私与数据目录说明：
- 所有配置文件、任务记录与运行日志均保存在您的本地用户目录：%LOCALAPPDATA%\\QwenGlassesHub\\data
- 升级覆盖安装不会清除您现有的配置、数据库和登录状态。
- 卸载时默认保留用户数据，您也可在卸载向导结束时自行选择是否清理。
"""


def generate_all(out_dir: Path | None = None) -> Path:
    target = out_dir or (ROOT_DIR / "build" / "installer_assets")
    target.mkdir(parents=True, exist_ok=True)

    ensure_app_ico(target / "app.ico", overwrite=True)

    _write_bmp_24(
        target / "wizard_large.bmp",
        164,
        314,
        lambda x, y, w, h: _glasses_banner_pixel(x, y, w, h, w / 2.0, h * 0.36, 52.0),
    )
    _write_bmp_24(
        target / "wizard_small.bmp",
        55,
        58,
        lambda x, y, w, h: _glasses_banner_pixel(x, y, w, h, w / 2.0, h / 2.0, 22.0),
    )

    (target / "version_info.txt").write_text(_build_version_info(__version__), encoding="utf-8")
    (target / ".installed").write_text("installed=1\n", encoding="utf-8")
    (target / "INSTALL_INFO_ZH.txt").write_text(_build_install_info_zh(__version__), encoding="utf-8-sig")
    return target


if __name__ == "__main__":
    out = generate_all()
    print(f"Generated installer assets in: {out}")
