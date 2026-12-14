#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成全平台 Mihomo Core 架构图（亮色与暗色 SVG）。"""
import html
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS_DIR = os.path.join(ROOT, "docs")

PALETTES = {
    "light": {
        "bg": "#ffffff",
        "col_bg": "#f8fafc",
        "col_border": "#e2e8f0",
        "col_title": "#475569",
        "card_bg": "#ffffff",
        "card_border": "#cbd5e1",
        "accent_bg": "#fff7ed",
        "accent_border": "#fb923c",
        "core_bg": "#ecfdf5",
        "core_border": "#34d399",
        "title": "#0f172a",
        "sub": "#475569",
        "muted": "#64748b",
        "arrow": "#64748b",
        "arrow_accent": "#ea580c",
        "badge_bg": "#ffedd5",
        "badge_fg": "#c2410c",
    },
    "dark": {
        "bg": "#0d1117",
        "col_bg": "#161b22",
        "col_border": "#30363d",
        "col_title": "#8b949e",
        "card_bg": "#1c2128",
        "card_border": "#30363d",
        "accent_bg": "#271b12",
        "accent_border": "#f97316",
        "core_bg": "#0f241c",
        "core_border": "#10b981",
        "title": "#f0f6fc",
        "sub": "#c9d1d9",
        "muted": "#8b949e",
        "arrow": "#8b949e",
        "arrow_accent": "#fb923c",
        "badge_bg": "#431407",
        "badge_fg": "#fdba74",
    },
}


def _esc(s):
    return html.escape(str(s), quote=True)


def _box(x, y, w, h, title, lines, p, kind="normal", badge=None):
    if kind == "accent":
        bg, bd = p["accent_bg"], p["accent_border"]
    elif kind == "core":
        bg, bd = p["core_bg"], p["core_border"]
    else:
        bg, bd = p["card_bg"], p["card_border"]
    out = [
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="12" fill="{bg}" stroke="{bd}" stroke-width="1.6"/>',
        f'<text x="{x + 16}" y="{y + 26}" font-size="14.5" font-weight="700" fill="{p["title"]}">{_esc(title)}</text>',
    ]
    if badge:
        bw = max(56, len(badge) * 9 + 18)
        bx = x + w - bw - 12
        out.append(
            f'<rect x="{bx}" y="{y + 10}" width="{bw}" height="22" rx="11" fill="{p["badge_bg"]}"/>'
            f'<text x="{bx + bw / 2}" y="{y + 25}" text-anchor="middle" font-size="11" font-weight="700" fill="{p["badge_fg"]}">{_esc(badge)}</text>'
        )
    cy = y + 48
    for ln in lines:
        out.append(
            f'<text x="{x + 16}" y="{cy}" font-size="12.2" fill="{p["sub"]}">{_esc(ln)}</text>'
        )
        cy += 19
    return "\n".join(out)


def _arrow(x1, y1, x2, y2, color, dashed=False, label=None):
    mx = (x1 + x2) / 2
    dash = ' stroke-dasharray="5,4"' if dashed else ""
    path = f'<path d="M {x1} {y1} C {mx} {y1}, {mx} {y2}, {x2} {y2}" fill="none" stroke="{color}" stroke-width="1.8"{dash} marker-end="url(#arr)"/>'
    if label:
        lx = mx
        ly = (y1 + y2) / 2 - 6
        path += (
            f'\n<text x="{lx}" y="{ly}" text-anchor="middle" font-size="11" font-weight="600" fill="{color}">{_esc(label)}</text>'
        )
    return path


def render_svg(theme):
    p = PALETTES[theme]
    W, H = 1200, 560
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-label="Mihomo Core Cross-Platform Architecture">',
        '<style>text{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"PingFang SC","Microsoft YaHei",sans-serif;}</style>',
        "<defs>",
        f'<marker id="arr" viewBox="0 0 10 10" refX="8.5" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
        f'<path d="M 0 1.5 L 8.5 5 L 0 8.5 z" fill="{p["arrow"]}"/></marker>',
        "</defs>",
        f'<rect width="{W}" height="{H}" rx="16" fill="{p["bg"]}"/>',
        # Header
        f'<text x="32" y="38" font-size="20" font-weight="800" fill="{p["title"]}">Mihomo Core 全平台架构</text>',
        f'<text x="274" y="38" font-size="13" fill="{p["muted"]}">轻量托盘 · 同源面板反代 · 状态页初始化 · Agent CLI · 一份引擎全端运行</text>',
        # 3 Columns backdrop
        f'<rect x="28" y="58" width="352" height="476" rx="14" fill="{p["col_bg"]}" stroke="{p["col_border"]}"/>',
        f'<text x="44" y="82" font-size="12" font-weight="700" letter-spacing="0.6" fill="{p["col_title"]}">1. 控制入口与交互层</text>',
        f'<rect x="424" y="58" width="356" height="476" rx="14" fill="{p["col_bg"]}" stroke="{p["col_border"]}"/>',
        f'<text x="440" y="82" font-size="12" font-weight="700" letter-spacing="0.6" fill="{p["col_title"]}">2. 跨平台管理引擎（Python）</text>',
        f'<rect x="824" y="58" width="348" height="476" rx="14" fill="{p["col_bg"]}" stroke="{p["col_border"]}"/>',
        f'<text x="840" y="82" font-size="12" font-weight="700" letter-spacing="0.6" fill="{p["col_title"]}">3. 内核运行时与分发产物</text>',
        # Column 1 Cards
        _box(44, 98, 320, 96, "桌面轻量托盘 (Win / macOS)", [
            "pystray + Pillow · 默认监听 127.0.0.1",
            "一键开关系统代理 / 允许局域网 / 规则模式",
            "首次无订阅自动打开 /setup 初始化向导",
        ], p, kind="accent", badge="Desktop"),
        _box(44, 208, 320, 96, "Web 状态页与初始化 (:9092)", [
            "/ · /setup · /init — 订阅初始化与更换",
            "自定义规则弹窗 · 内核与面板一键热更新",
            "全平台接入提示卡 + /ui/ & /_api/ 同源反代",
        ], p, kind="accent", badge=":9092"),
        _box(44, 318, 320, 96, "CLI 与 Agent 接口 (mihomoctl)", [
            "doctor / status / sub / rules / sysproxy / api",
            "--json 结构化输出 · --yes 非交互确认",
            "本地直调引擎或 --remote 远程 HTTP 控制",
        ], p, badge="CLI"),
        _box(44, 428, 320, 90, "平台配置入口与环境变量", [
            "fnOS 应用设置 (config_callback) · Docker Env",
            "MIHOMO_DATA_DIR / MIHOMO_ALLOW_LAN / KEY",
        ], p),
        # Column 2 Cards
        _box(440, 98, 324, 130, "CoreManager 运行时与路径隔离", [
            "按平台隔离数据目录 (DATA_DIR)：",
            "  fnOS @appdata · Win %APPDATA% · ~/.mihomo-core",
            "自动探测/提取内核 (.gz/.zip) + 预置 Geo 数据",
            "桌面/容器托管内核子进程与 Win/Mac 系统代理",
        ], p, badge="core_manager"),
        _box(440, 242, 324, 134, "订阅校验 · 规则注入 · 原子落盘", [
            "拉取订阅并适配当前端口与 allow-lan 策略",
            "保留 custom-rules.txt，幂等注入 Ai 策略组规则",
            "mihomo -t 校验通过才替换 config.yaml",
            "失败自动回滚保留原配置，不破坏代理链路",
        ], p, kind="accent", badge="校验闭环"),
        _box(440, 390, 324, 128, "同源反代与跨端更新引擎", [
            ":9092/ui/* 与 /_api/* 同源 HTTP + WS 透传",
            "局域网 HTTP 与外网 HTTPS (FN Connect) 即连",
            "内核 & MetaCubeXD 只读目录降级落盘热更新",
        ], p, badge="status_server"),
        # Column 3 Cards
        _box(840, 98, 316, 148, "mihomo 内核 & MetaCubeXD", [
            "Mixed 代理 :7890 (HTTP + SOCKS5)",
            "Clash RESTful API :9090",
            "内置 MetaCubeXD 面板 (:9090/ui/)",
            "桌面走 127.0.0.1 · 服务端走局域网 0.0.0.0",
        ], p, kind="core", badge="Core"),
        _box(840, 260, 316, 258, "全平台交付矩阵 (v2.0.0)", [
            "• Windows：Setup 安装器 / Portable / mihomoctl.exe",
            "• macOS：arm64 & x64 .dmg (ad-hoc 签名)",
            "• Docker：ghcr.io/techysy/mihomo-core (多架构)",
            "• Linux Server：独立 .tar.gz + systemd unit",
            "• 包管理器：PyPI · Homebrew · winget",
            "• 飞牛 fnOS：x86 / ARM (.fpk & iframe)",
            "  保留 appname=mihomo-core，1.2.6 无缝升级",
        ], p, badge="6 大渠道"),
        # Arrows Col 1 -> Col 2
        _arrow(364, 146, 440, 152, p["arrow_accent"]),
        _arrow(364, 256, 440, 305, p["arrow_accent"]),
        _arrow(364, 272, 440, 442, p["arrow"], dashed=True),
        _arrow(364, 366, 440, 326, p["arrow"]),
        _arrow(364, 472, 440, 200, p["arrow"], dashed=True),
        # Arrows Col 2 -> Col 3
        _arrow(764, 162, 840, 148, p["arrow"]),
        _arrow(764, 308, 840, 180, p["arrow_accent"], label="热重载"),
        _arrow(764, 448, 840, 214, p["arrow"], label="/ui/ /_api/"),
        _arrow(764, 472, 840, 385, p["arrow"], dashed=True),
        "</svg>",
    ]
    return "\n".join(parts)


def main():
    os.makedirs(DOCS_DIR, exist_ok=True)
    for name, fname in (("light", "architecture-light.svg"), ("dark", "architecture.svg")):
        out = os.path.join(DOCS_DIR, fname)
        with open(out, "w", encoding="utf-8", newline="\n") as f:
            f.write(render_svg(name))
        print("Wrote", out)


if __name__ == "__main__":
    main()
