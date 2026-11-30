#!/usr/bin/env python3
"""生成应用图标（深蓝底 + 白色 M）。

两处产物：
  1. 根目录 ICON.PNG / ICON_256.PNG — fnpack 打包要求，仓库不提交
     （gitignore 排除），打包时生成。
  2. app/ui/images/icon_{64,128,256}.png — 桌面窗口图标，app/ui/config
     引用 images/icon_{0}.png；必须提交进仓库，否则 fpk 里没有图标、
     桌面标题栏显示破图占位（v1.1.6 及之前的实际缺陷）。

用法：python3 scripts/gen_icon.py [输出目录] [--ui-only]
  输出目录默认当前目录（根目录图标落在那里）；--ui-only 只生成 app/ui/images。
"""
import os
import struct
import sys
import zlib

SIZES = (64, 128, 256)
UI_REL = os.path.join("app", "ui", "images")


def chunk(t, d):
    c = t + d
    return struct.pack(">I", len(d)) + c + struct.pack(">I", zlib.crc32(c) & 0xFFFFFFFF)


def png_bytes(size):
    """深蓝底 + 白色 M 的 PNG；几何按 size 等比缩放。"""
    w = h = size
    s = size / 256.0
    bg = (16, 20, 40)      # 深蓝底
    fg = (255, 255, 255)   # 白色 M
    # 原始 256 设计空间: 竖线 x∈(60,80)∪(176,196), y∈(80,176)；V 斜率 ±0.8
    x0, x1, x2, x3 = 60 * s, 80 * s, 176 * s, 196 * s
    y0, y1 = 80 * s, 176 * s
    cx = 128 * s
    raw = bytearray()
    for y in range(h):
        raw.append(0)  # 每行前 filter byte
        for x in range(w):
            px = bg
            if x0 < x < x3 and y0 < y < y1:
                if x < x1 or x > x2:  # 左右竖线
                    px = fg
                if (abs((x - cx) - (y - cx) * 0.8) < 14 * s
                        or abs((x - cx) + (y - cx) * 0.8) < 14 * s):
                    px = fg  # 中间 V
            raw += bytes(px + (255,))
    idat = zlib.compress(bytes(raw), 9)
    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
    png += chunk(b"IDAT", idat)
    png += chunk(b"IEND", b"")
    return png


def write_png(path, size):
    data = png_bytes(size)
    with open(path, "wb") as f:
        f.write(data)
    print("生成", path, len(data), "bytes")


def main():
    out_dir = "."
    ui_only = "--ui-only" in sys.argv
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if args:
        out_dir = args[0]

    if not ui_only:
        # fnpack 要求根目录同时存在 ICON.PNG 和 ICON_256.PNG
        write_png(os.path.join(out_dir, "ICON.PNG"), 256)
        write_png(os.path.join(out_dir, "ICON_256.PNG"), 256)

    ui_dir = os.path.join(out_dir, UI_REL)
    os.makedirs(ui_dir, exist_ok=True)
    for size in SIZES:
        write_png(os.path.join(ui_dir, "icon_%d.png" % size), size)


if __name__ == "__main__":
    main()
