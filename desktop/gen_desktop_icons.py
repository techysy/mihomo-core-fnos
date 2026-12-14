#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 Mihomo Core 桌面版图标（依赖 Pillow）：
  - desktop/icon.png          (512x512 应用图标，macOS / 通用)
  - desktop/icon.ico          (多尺寸 Windows 图标)
  - desktop/icon.icns         (macOS .app 图标)
  - desktop/icon-tray-on.png  (64x64 托盘在线态图标：橙色圆角底 + 白色 M)
  - desktop/icon-tray-off.png (64x64 托盘离线态图标：灰底 + 白色 M)
  - desktop/icon-template.png (32x32 macOS 菜单栏单色模板图标)
"""
from pathlib import Path
from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
SIZE = 512
ORANGE_TOP = (255, 122, 24)
ORANGE_BOT = (232, 82, 10)
GREY_TOP = (130, 136, 148)
GREY_BOT = (96, 102, 114)


def draw_brand_icon(size=512, top=ORANGE_TOP, bot=ORANGE_BOT, pad_ratio=0.08):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    pad = int(size * pad_ratio)
    box_size = size - 2 * pad
    radius = int(box_size * 0.24)

    grad = Image.new("RGBA", (box_size, box_size), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(grad)
    for y in range(box_size):
        t = y / max(1, box_size - 1)
        c = tuple(round(a + (b - a) * t) for a, b in zip(top, bot)) + (255,)
        gdraw.line([(0, y), (box_size - 1, y)], fill=c)

    mask = Image.new("L", (box_size, box_size), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, box_size - 1, box_size - 1], radius=radius, fill=255
    )
    tile = Image.new("RGBA", (box_size, box_size), (0, 0, 0, 0))
    tile.paste(grad, (0, 0), mask)

    # 居中绘制粗体 "M" 折线图形（不依赖系统字体，跨平台一致）
    draw = ImageDraw.Draw(tile)
    w = box_size
    stroke = max(4, int(w * 0.125))
    left = int(w * 0.24)
    right = int(w * 0.76)
    top_y = int(w * 0.26)
    bot_y = int(w * 0.74)
    mid_x = w // 2
    mid_y = int(w * 0.54)
    pts = [(left, bot_y), (left, top_y), (mid_x, mid_y), (right, top_y), (right, bot_y)]
    draw.line(pts, fill=(255, 255, 255, 255), width=stroke, joint="curve")
    # 圆头收尾
    r_cap = stroke // 2
    for px, py in pts:
        draw.ellipse([px - r_cap, py - r_cap, px + r_cap, py + r_cap], fill=(255, 255, 255, 255))

    img.paste(tile, (pad, pad), tile)
    return img


def draw_template_icon(size=32):
    """macOS 菜单栏单色透明模板图标（纯黑轮廓 + M）。"""
    img = Image.new("RGBA", (size * 4, size * 4), (0, 0, 0, 0))
    s = img.width
    draw = ImageDraw.Draw(img)
    bw = max(4, int(s * 0.08))
    pad = int(s * 0.08)
    draw.rounded_rectangle(
        [pad, pad, s - 1 - pad, s - 1 - pad],
        radius=int(s * 0.22), outline=(0, 0, 0, 255), width=bw
    )
    stroke = max(4, int(s * 0.11))
    left = int(s * 0.29)
    right = int(s * 0.71)
    top_y = int(s * 0.31)
    bot_y = int(s * 0.69)
    mid_x = s // 2
    mid_y = int(s * 0.53)
    pts = [(left, bot_y), (left, top_y), (mid_x, mid_y), (right, top_y), (right, bot_y)]
    draw.line(pts, fill=(0, 0, 0, 255), width=stroke, joint="curve")
    return img.resize((size, size), Image.LANCZOS)


def main():
    master = draw_brand_icon(512, ORANGE_TOP, ORANGE_BOT, pad_ratio=0.08)
    master.save(HERE / "icon.png")
    ico_sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    master.resize((256, 256), Image.LANCZOS).save(HERE / "icon.ico", sizes=ico_sizes)
    try:
        master.save(HERE / "icon.icns", format="ICNS")
    except Exception as e:
        print("WARN: icon.icns save skipped:", e)

    tray_on = draw_brand_icon(128, ORANGE_TOP, ORANGE_BOT, pad_ratio=0.04).resize((64, 64), Image.LANCZOS)
    tray_off = draw_brand_icon(128, GREY_TOP, GREY_BOT, pad_ratio=0.04).resize((64, 64), Image.LANCZOS)
    tray_on.save(HERE / "icon-tray-on.png")
    tray_off.save(HERE / "icon-tray-off.png")
    draw_template_icon(32).save(HERE / "icon-template.png")
    print("Generated desktop icons in", HERE)


if __name__ == "__main__":
    main()
