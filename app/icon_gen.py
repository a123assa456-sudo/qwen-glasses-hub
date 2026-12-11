"""Pure-Python multi-size Windows .ico generator for Qwen Glasses Hub."""

from __future__ import annotations

import struct
from pathlib import Path


def _draw_glasses_rgba(size: int) -> bytes:
    """Draw a sleek blue-violet rounded badge with futuristic smart-glasses silhouette (BGRA bottom-up)."""
    rows: list[bytes] = []
    cx = (size - 1) / 2.0
    cy = (size - 1) / 2.0
    r_outer = size * 0.45

    for y in range(size - 1, -1, -1):  # ICO BMP expects bottom-up rows
        row = bytearray()
        for x in range(size):
            nx = (x - cx) / (size / 2.0)
            ny = (y - cy) / (size / 2.0)
            dist = max(abs(nx), abs(ny))
            corner = (max(0.0, abs(nx) - 0.55) ** 2 + max(0.0, abs(ny) - 0.55) ** 2) ** 0.5

            if dist > 0.94 or corner > 0.40:
                row.extend((0, 0, 0, 0))
                continue

            # Gradient background: deep indigo -> cyan-blue
            t = (x + y) / (2.0 * max(1, size - 1))
            b = int(235 - 35 * t)
            g = int(115 + 75 * t)
            r = int(75 + 45 * (1.0 - t))
            a = 255

            # Stylized smart glasses lenses + bridge
            in_left_lens = (-0.68 <= nx <= -0.14) and (-0.24 <= ny <= 0.18)
            in_right_lens = (0.14 <= nx <= 0.68) and (-0.24 <= ny <= 0.18)
            in_bridge = (-0.16 <= nx <= 0.16) and (-0.14 <= ny <= -0.04)

            if in_left_lens or in_right_lens:
                # White frame border, glowing cyan interior
                border = (
                    (in_left_lens and (nx < -0.58 or nx > -0.24 or ny < -0.15 or ny > 0.09))
                    or (in_right_lens and (nx < 0.24 or nx > 0.58 or ny < -0.15 or ny > 0.09))
                )
                if border:
                    b, g, r = 255, 255, 255
                else:
                    b, g, r = 248, 224, 150
            elif in_bridge:
                b, g, r = 255, 255, 255

            # Subtle indicator dot (bottom-right of glasses)
            if ((nx - 0.54) ** 2 + (ny + 0.10) ** 2) <= 0.006:
                b, g, r = 130, 245, 90

            row.extend((b, g, r, a))
        rows.append(bytes(row))
    return b"".join(rows)


def generate_ico_bytes(sizes: tuple[int, ...] = (16, 24, 32, 48, 64, 128, 256)) -> bytes:
    """Create a valid multi-resolution ICO binary using DIB/BMP entries."""
    images: list[tuple[int, bytes]] = []
    for sz in sizes:
        pixels = _draw_glasses_rgba(sz)
        mask_row_bytes = ((sz + 31) // 32) * 4
        and_mask = b"\x00" * (mask_row_bytes * sz)
        # BITMAPINFOHEADER (40 bytes): height is 2*sz for XOR + AND masks
        header = struct.pack(
            "<IIIHHIIIIII",
            40,
            sz,
            sz * 2,
            1,
            32,
            0,
            len(pixels) + len(and_mask),
            0,
            0,
            0,
            0,
        )
        images.append((sz, header + pixels + and_mask))

    count = len(images)
    ico_header = struct.pack("<HHH", 0, 1, count)
    offset = 6 + count * 16
    entries: list[bytes] = []
    blobs: list[bytes] = []
    for sz, blob in images:
        dim = 0 if sz >= 256 else sz
        entries.append(struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(blob), offset))
        blobs.append(blob)
        offset += len(blob)
    return ico_header + b"".join(entries) + b"".join(blobs)


def ensure_app_ico(target_path: Path, overwrite: bool = False) -> Path:
    """Write the .ico file if missing (or overwrite is True) and return its path."""
    target_path.parent.mkdir(parents=True, exist_ok=True)
    if overwrite or not target_path.is_file():
        target_path.write_bytes(generate_ico_bytes())
    return target_path
