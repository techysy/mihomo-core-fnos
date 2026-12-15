#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Mihomo Core 桌面托盘纯逻辑层（仅 Python 标准库，无 GUI 依赖，可在无头 CI 自测）。"""
import json
import locale
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request
import webbrowser

APP_NAME = "MihomoCore"
REPO_SLUG = "techysy/mihomo-core"
RELEASES_URL = "https://github.com/%s/releases" % REPO_SLUG

DEFAULT_DESKTOP_CONFIG = {
    "allow_lan": False,
    "auto_sys_proxy": False,
    "proxy_port": 7890,
    "api_port": 9090,
    "status_port": 9092,
}

STRINGS = {
    "zh-CN": {
        "status.running": "运行中 · v{ver}",
        "status.runningNoVer": "运行中",
        "status.starting": "正在启动…",
        "status.stopped": "已停止",
        "menu.openPanel": "打开 MetaCubeXD 面板",
        "menu.openStatus": "打开状态页（订阅 / 规则 / 更新）",
        "menu.sysProxy": "系统代理（127.0.0.1:{port}）",
        "menu.sysProxyExternal": "接管系统代理（当前外部：{server}）",
        "menu.sysProxyRestore": "系统代理（127.0.0.1:{port} · 关闭恢复 {backup}）",
        "menu.allowLan": "允许局域网连接",
        "menu.mode": "代理模式",
        "menu.mode.rule": "规则模式 (Rule)",
        "menu.mode.global": "全局代理 (Global)",
        "menu.mode.direct": "全局直连 (Direct)",
        "menu.coreStart": "启动内核",
        "menu.coreStop": "停止内核",
        "menu.coreRestart": "重启内核",
        "menu.autostart": "开机自启",
        "menu.openDataDir": "打开数据目录",
        "menu.openLogs": "查看运行日志",
        "menu.checkUpdate": "检查桌面端更新",
        "menu.quit": "退出",
        "tooltip.running": "Mihomo Core — 运行中 (:{proxy})",
        "tooltip.stopped": "Mihomo Core — 已停止",
    },
    "en": {
        "status.running": "Running · v{ver}",
        "status.runningNoVer": "Running",
        "status.starting": "Starting…",
        "status.stopped": "Stopped",
        "menu.openPanel": "Open MetaCubeXD Panel",
        "menu.openStatus": "Open Status Page (Sub / Rules / Update)",
        "menu.sysProxy": "System Proxy (127.0.0.1:{port})",
        "menu.sysProxyExternal": "Take Over System Proxy (Current: {server})",
        "menu.sysProxyRestore": "System Proxy (127.0.0.1:{port} · Restores {backup})",
        "menu.allowLan": "Allow LAN",
        "menu.mode": "Proxy Mode",
        "menu.mode.rule": "Rule",
        "menu.mode.global": "Global",
        "menu.mode.direct": "Direct",
        "menu.coreStart": "Start Core",
        "menu.coreStop": "Stop Core",
        "menu.coreRestart": "Restart Core",
        "menu.autostart": "Launch at Login",
        "menu.openDataDir": "Open Data Folder",
        "menu.openLogs": "Open Log File",
        "menu.checkUpdate": "Check for Updates",
        "menu.quit": "Quit",
        "tooltip.running": "Mihomo Core — Running (:{proxy})",
        "tooltip.stopped": "Mihomo Core — Stopped",
    },
}


def detect_locale():
    for key in ("MIHOMO_LANG", "LC_ALL", "LANG"):
        val = (os.environ.get(key) or "").strip().lower().replace("_", "-")
        if val.startswith("zh"):
            return "zh-CN"
        if val.startswith("en"):
            return "en"
    if os.name == "nt":
        try:
            import ctypes
            lang_id = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            if (lang_id & 0xFF) == 0x04:
                return "zh-CN"
        except Exception:
            pass
    try:
        loc = (locale.getlocale()[0] or "").lower()
        if loc.startswith("zh"):
            return "zh-CN"
    except Exception:
        pass
    return "en"


def tr(key, loc=None, **params):
    lang = loc or detect_locale()
    table = STRINGS.get(lang) or STRINGS["en"]
    text = table.get(key) or STRINGS["en"].get(key) or key
    if params:
        for k, v in params.items():
            text = text.replace("{%s}" % k, str(v))
    return text


def desktop_config_path(data_dir):
    return os.path.join(data_dir, "desktop.json")


def load_desktop_config(data_dir):
    cfg = dict(DEFAULT_DESKTOP_CONFIG)
    path = desktop_config_path(data_dir)
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as f:
                raw = json.load(f)
            if isinstance(raw, dict):
                for k in ("allow_lan", "auto_sys_proxy"):
                    if k in raw:
                        cfg[k] = bool(raw[k])
                for k in ("proxy_port", "api_port", "status_port"):
                    if k in raw and isinstance(raw[k], int) and 1 <= raw[k] <= 65535:
                        cfg[k] = raw[k]
        except Exception:
            pass
    return cfg


def save_desktop_config(data_dir, cfg):
    os.makedirs(data_dir, exist_ok=True)
    path = desktop_config_path(data_dir)
    tmp = path + ".tmp.%d" % os.getpid()
    merged = dict(DEFAULT_DESKTOP_CONFIG)
    merged.update(cfg or {})
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(merged, f, ensure_ascii=False, indent=2)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    return merged


def desktop_env_from_config(cfg, data_dir):
    """生成桌面端默认环境变量：默认仅监听 127.0.0.1（防防火墙弹窗与局域网暴露）。"""
    allow_lan = bool((cfg or {}).get("allow_lan", False))
    return {
        "MIHOMO_DATA_DIR": data_dir,
        "MIHOMO_MANAGE_CORE": "1",
        "MIHOMO_INSTALL_CHANNEL": "desktop",
        "MIHOMO_ALLOW_SYS_PROXY": "1",
        "MIHOMO_ALLOW_LAN": "1" if allow_lan else "0",
        "MIHOMO_BIND_HOST": "0.0.0.0" if allow_lan else "127.0.0.1",
        "MIHOMO_PROXY_PORT": str((cfg or {}).get("proxy_port", 7890)),
        "MIHOMO_API_PORT": str((cfg or {}).get("api_port", 9090)),
        "MIHOMO_STATUS_PORT": str((cfg or {}).get("status_port", 9092)),
    }


def probe_existing_instance(status_port=9092, timeout=1.2):
    """探测是否已有本地实例在运行。"""
    url = "http://127.0.0.1:%d/api/health" % int(status_port)
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            if r.status == 200:
                data = json.loads(r.read().decode("utf-8", "replace"))
                return bool(data.get("app_version"))
    except Exception:
        pass
    return False


def _mac_launch_agent_path():
    return os.path.join(os.path.expanduser("~"), "Library", "LaunchAgents",
                        "com.techysy.mihomo-core.plist")


def _linux_autostart_path():
    cfg_home = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(cfg_home, "autostart", "mihomo-core.desktop")


def is_autostart_enabled(app_name=APP_NAME):
    if os.name == "nt":
        try:
            import winreg
            key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as k:
                val, _ = winreg.QueryValueEx(k, app_name)
                return bool(val)
        except Exception:
            return False
    if sys.platform == "darwin":
        return os.path.isfile(_mac_launch_agent_path())
    return os.path.isfile(_linux_autostart_path())


def set_autostart(enable, exe_path=None, app_name=APP_NAME):
    exe = exe_path or sys.executable
    enable = bool(enable)
    if os.name == "nt":
        import winreg
        key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as k:
            if enable:
                winreg.SetValueEx(k, app_name, 0, winreg.REG_SZ, '"%s"' % exe)
            else:
                try:
                    winreg.DeleteValue(k, app_name)
                except FileNotFoundError:
                    pass
        return True
    if sys.platform == "darwin":
        plist = _mac_launch_agent_path()
        if not enable:
            if os.path.isfile(plist):
                os.remove(plist)
            return True
        os.makedirs(os.path.dirname(plist), exist_ok=True)
        body = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
            '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
            '<plist version="1.0"><dict>\n'
            '  <key>Label</key><string>com.techysy.mihomo-core</string>\n'
            '  <key>ProgramArguments</key><array><string>%s</string></array>\n'
            '  <key>RunAtLoad</key><true/>\n'
            '</dict></plist>\n'
        ) % exe.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        with open(plist, "w", encoding="utf-8", newline="\n") as f:
            f.write(body)
        return True
    desk = _linux_autostart_path()
    if not enable:
        if os.path.isfile(desk):
            os.remove(desk)
        return True
    os.makedirs(os.path.dirname(desk), exist_ok=True)
    with open(desk, "w", encoding="utf-8", newline="\n") as f:
        f.write("[Desktop Entry]\nType=Application\nName=Mihomo Core\nExec=%s\nX-GNOME-Autostart-enabled=true\n" % exe)
    return True


def _ver_tuple(v):
    out = []
    for part in re.split(r"[.\-+]", str(v or "").strip().lstrip("vV")):
        m = re.match(r"^(\d+)", part)
        out.append(int(m.group(1)) if m else 0)
    return tuple(out or [0])


def check_desktop_release(current_version, repo=REPO_SLUG, gh_api="https://api.github.com",
                          platform_name=None, machine=None, timeout=10):
    """查询 GitHub 最新桌面端 Release 并匹配当前系统安装产物。"""
    url = "%s/repos/%s/releases/latest" % (gh_api.rstrip("/"), repo)
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                               "User-Agent": "mihomo-core-desktop"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        rel = json.loads(r.read().decode("utf-8", "replace"))
    tag = (rel.get("tag_name") or "").strip()
    latest = tag.lstrip("vV")
    cur = str(current_version or "").strip().lstrip("vV")
    plat = platform_name or sys.platform
    mach = (machine or os.environ.get("PROCESSOR_ARCHITECTURE") or "").lower()
    assets = rel.get("assets") or []
    picked = None
    if plat.startswith("win"):
        for a in assets:
            n = a.get("name") or ""
            if re.match(r"^MihomoCore-Win-Setup-.*\.exe$", n, re.I):
                picked = a
                break
    elif plat == "darwin":
        want_arch = "arm64" if ("arm" in mach or "aarch64" in mach) else "x64"
        for a in assets:
            n = a.get("name") or ""
            if re.match(r"^MihomoCore-Mac-Setup-.*-%s\.dmg$" % want_arch, n, re.I):
                picked = a
                break
    return {
        "ok": True,
        "current": cur,
        "latest": latest,
        "has_update": bool(latest) and _ver_tuple(latest) > _ver_tuple(cur),
        "asset": (picked or {}).get("name", ""),
        "url": (picked or {}).get("browser_download_url") or rel.get("html_url") or RELEASES_URL,
        "releases_url": rel.get("html_url") or RELEASES_URL,
    }


def open_url(url):
    webbrowser.open(url)


def open_path(path):
    p = os.path.abspath(path)
    if os.name == "nt":
        os.startfile(p)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", p])
    else:
        subprocess.Popen(["xdg-open", p])
