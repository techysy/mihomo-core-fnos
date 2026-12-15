#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Mihomo Core 轻量桌面托盘（Windows / macOS / Linux GUI）。

架构：
  - 单进程承载托盘（pystray）+ Web 状态页/MetaCubeXD 反代（status_server.py）
  - 通过 CoreManager 托管 mihomo 内核子进程（默认绑定 127.0.0.1，防防火墙弹窗与局域网暴露）
  - 托盘提供：打开 MetaCubeXD / 状态页、一键系统代理开关、允许局域网切换、
    代理模式切换（Rule/Global/Direct）、内核启停/重启、开机自启、检查桌面端更新
"""
import argparse
import os
import sys
import threading
import time

DESKTOP_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(DESKTOP_DIR)

for _p in (DESKTOP_DIR, os.path.join(ROOT_DIR, "app"), getattr(sys, "_MEIPASS", "")):
    if _p and os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

import tray_core  # noqa: E402
import core_manager  # noqa: E402


def _asset_path(filename):
    cands = [
        os.path.join(DESKTOP_DIR, filename),
        os.path.join(getattr(sys, "_MEIPASS", ""), filename),
        os.path.join(os.path.dirname(os.path.abspath(sys.executable)), filename),
    ]
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return None


def _load_tray_image(running):
    from PIL import Image
    if sys.platform == "darwin":
        tpl = _asset_path("icon-template.png")
        if tpl:
            return Image.open(tpl)
    name = "icon-tray-on.png" if running else "icon-tray-off.png"
    p = _asset_path(name) or _asset_path("icon.png")
    if p:
        return Image.open(p)
    # 兜底纯色小图，避免缺文件崩掉
    return Image.new("RGBA", (64, 64), (255, 106, 0, 255) if running else (120, 125, 135, 255))


class DesktopTrayApp(object):
    def __init__(self):
        self.loc = tray_core.detect_locale()
        self.data_dir = core_manager.resolve_data_dir(
            os.path.join(ROOT_DIR, "app", "status_server.py")
        )
        self.cfg = tray_core.load_desktop_config(self.data_dir)
        self._apply_env()

        import status_server as S  # noqa: E402
        self.S = S
        self.httpd = None
        self.server_thread = None
        self.icon = None
        self._quitting = False
        self._sys_proxy_enabled_by_us = False
        self._last_running = False
        self._last_ver = ""
        self._last_sp = (False, "")

    def _apply_env(self):
        for k, v in tray_core.desktop_env_from_config(self.cfg, self.data_dir).items():
            os.environ[k] = v

    def _t(self, key, **params):
        return tray_core.tr(key, self.loc, **params)

    @property
    def status_url(self):
        return "http://127.0.0.1:%s/" % self.S.PORT

    @property
    def panel_url(self):
        return "http://127.0.0.1:%s/ui/" % self.S.PORT

    def start_backend(self):
        S = self.S
        os.makedirs(S.DATA_DIR, exist_ok=True)
        S.bootstrap_managed_core()
        note = S.bootstrap_panel()
        if note:
            S._log("panel bootstrap: %s" % note)
        self.httpd = S.Server((S.BIND_HOST, S.PORT), S.Handler)
        S._HTTPD_REF = self.httpd
        self.server_thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.server_thread.start()
        if self.cfg.get("auto_sys_proxy"):
            res = core_manager.set_system_proxy(True, int(S.PROXY_PORT), data_dir=self.data_dir)
            if res.get("ok"):
                self._sys_proxy_enabled_by_us = True

    def stop_backend(self):
        sp = self._sys_proxy_status()
        if self._sys_proxy_enabled_by_us or sp.get("is_ours"):
            try:
                core_manager.set_system_proxy(False, int(self.S.PROXY_PORT), data_dir=self.data_dir)
            except Exception:
                pass
            self._sys_proxy_enabled_by_us = False
        if self.S.CORE_MANAGER is not None:
            self.S.CORE_MANAGER.stop()
        if self.httpd is not None:
            try:
                self.httpd.shutdown()
                self.httpd.server_close()
            except Exception:
                pass
            self.httpd = None

    def _core_running(self):
        return bool(self.S.CORE_MANAGER is not None and self.S.CORE_MANAGER.is_running())

    def _core_ver(self):
        return self.S.api_version() or self.S.core_version()

    def _sys_proxy_status(self):
        try:
            return core_manager.get_system_proxy_status(
                expected_port=int(self.S.PROXY_PORT), data_dir=self.data_dir
            )
        except Exception:
            return {}

    def _sys_proxy_on(self):
        return bool(self._sys_proxy_status().get("is_ours"))

    def _current_mode(self):
        cfg = self.S.clash_api("/configs", timeout=1.5) or {}
        return str(cfg.get("mode") or "").lower()

    def _on_open_panel(self, _icon=None, _item=None):
        tray_core.open_url(self.panel_url)

    def _on_open_status(self, _icon=None, _item=None):
        tray_core.open_url(self.status_url)

    def _on_toggle_sys_proxy(self, icon, _item):
        cur_ours = self._sys_proxy_on()
        res = core_manager.set_system_proxy(
            not cur_ours, int(self.S.PROXY_PORT), data_dir=self.data_dir
        )
        if res.get("ok"):
            is_ours_now = bool(res.get("is_ours"))
            self._sys_proxy_enabled_by_us = is_ours_now
            self.cfg["auto_sys_proxy"] = is_ours_now
            tray_core.save_desktop_config(self.data_dir, self.cfg)
        self._refresh_menu(icon)

    def _on_toggle_allow_lan(self, icon, _item):
        new_val = not bool(self.cfg.get("allow_lan"))
        self.cfg["allow_lan"] = new_val
        tray_core.save_desktop_config(self.data_dir, self.cfg)
        self.S.ALLOW_LAN = new_val
        self.S.BIND_HOST = "0.0.0.0" if new_val else "127.0.0.1"
        self.S.SUB_PORT_KEYS["allow-lan"] = "allow-lan: %s" % ("true" if new_val else "false")
        self.S.SUB_PORT_KEYS["external-controller"] = "external-controller: '%s:%s'" % (
            self.S.BIND_HOST, self.S.API_PORT
        )
        # 更新配置并重启托管内核使其生效
        self.S.clash_api_strict("/configs", "PATCH", {"allow-lan": new_val}, timeout=3)
        if os.path.isfile(self.S.CONFIG_PATH):
            try:
                txt = open(self.S.CONFIG_PATH, encoding="utf-8", errors="replace").read()
                txt = self.S._force_top_key(txt, "allow-lan", self.S.SUB_PORT_KEYS["allow-lan"])
                txt = self.S._force_top_key(txt, "bind-address", "bind-address: '%s'" % self.S.BIND_HOST)
                txt = self.S._force_top_key(txt, "external-controller", self.S.SUB_PORT_KEYS["external-controller"])
                self.S.atomic_write(self.S.CONFIG_PATH, txt)
            except Exception:
                pass
        # 需重建 HTTP Server 绑定地址 & 重启内核
        def _restart():
            if self.S.CORE_MANAGER is not None:
                self.S.CORE_MANAGER.restart(wait_seconds=15)
            self._refresh_menu(icon)
        threading.Thread(target=_restart, daemon=True).start()

    def _set_mode(self, mode):
        def _handler(icon, _item):
            self.S.clash_api_strict("/configs", "PATCH", {"mode": mode}, timeout=4)
            self._refresh_menu(icon)
        return _handler

    def _on_core_toggle(self, icon, _item):
        def _run():
            if self.S.CORE_MANAGER is None:
                return
            if self.S.CORE_MANAGER.is_running():
                self.S.CORE_MANAGER.stop()
            else:
                self.S.CORE_MANAGER.start(wait_seconds=15)
            self._refresh_menu(icon)
        threading.Thread(target=_run, daemon=True).start()

    def _on_core_restart(self, icon, _item):
        def _run():
            if self.S.CORE_MANAGER is not None:
                self.S.CORE_MANAGER.restart(wait_seconds=15)
            self._refresh_menu(icon)
        threading.Thread(target=_run, daemon=True).start()

    def _on_toggle_autostart(self, icon, _item):
        cur = tray_core.is_autostart_enabled()
        exe = sys.executable if getattr(sys, "frozen", False) else (
            "%s %s" % (sys.executable, os.path.abspath(__file__))
        )
        try:
            tray_core.set_autostart(not cur, exe_path=exe)
        except Exception as e:
            self.S._log("autostart error: %s" % e)
        self._refresh_menu(icon)

    def _on_open_data_dir(self, _icon=None, _item=None):
        os.makedirs(self.data_dir, exist_ok=True)
        tray_core.open_path(self.data_dir)

    def _on_open_logs(self, _icon=None, _item=None):
        if os.path.isfile(self.S.LOG_PATH):
            tray_core.open_path(self.S.LOG_PATH)
        else:
            self._on_open_data_dir()

    def _on_check_update(self, icon, _item):
        def _run():
            try:
                res = tray_core.check_desktop_release(self.S.APP_VERSION)
                if res.get("has_update"):
                    try:
                        icon.notify("v%s → v%s" % (res["current"], res["latest"]), "Mihomo Core")
                    except Exception:
                        pass
                    tray_core.open_url(res.get("releases_url") or tray_core.RELEASES_URL)
                else:
                    try:
                        icon.notify("v%s (%s)" % (self.S.APP_VERSION, "up to date"), "Mihomo Core")
                    except Exception:
                        pass
            except Exception:
                tray_core.open_url(tray_core.RELEASES_URL)
        threading.Thread(target=_run, daemon=True).start()

    def _on_quit(self, icon, _item):
        self._quitting = True
        self.stop_backend()
        icon.stop()

    def _build_menu(self):
        import pystray
        Item = pystray.MenuItem
        Menu = pystray.Menu

        running = self._core_running()
        ver = self._core_ver() if running else ""
        status_text = (
            self._t("status.running", ver=ver) if (running and ver)
            else (self._t("status.runningNoVer") if running else self._t("status.stopped"))
        )
        cur_mode = self._current_mode() if running else ""
        sp = self._sys_proxy_status()
        if sp.get("external"):
            sys_proxy_label = self._t("menu.sysProxyExternal", server=sp.get("server") or "external")
        elif sp.get("is_ours") and sp.get("has_backup") and sp.get("backup_server"):
            sys_proxy_label = self._t(
                "menu.sysProxyRestore", port=self.S.PROXY_PORT, backup=sp.get("backup_server")
            )
        else:
            sys_proxy_label = self._t("menu.sysProxy", port=self.S.PROXY_PORT)

        return Menu(
            Item(status_text, None, enabled=False),
            Item(self._t("menu.openPanel"), self._on_open_panel, default=True),
            Item(self._t("menu.openStatus"), self._on_open_status),
            Menu.SEPARATOR,
            Item(
                sys_proxy_label,
                self._on_toggle_sys_proxy,
                checked=lambda _it: self._sys_proxy_on(),
            ),
            Item(
                self._t("menu.allowLan"),
                self._on_toggle_allow_lan,
                checked=lambda _it: bool(self.cfg.get("allow_lan")),
            ),
            Item(
                self._t("menu.mode"),
                Menu(
                    Item(self._t("menu.mode.rule"), self._set_mode("rule"),
                         checked=lambda _it: cur_mode == "rule", enabled=running),
                    Item(self._t("menu.mode.global"), self._set_mode("global"),
                         checked=lambda _it: cur_mode == "global", enabled=running),
                    Item(self._t("menu.mode.direct"), self._set_mode("direct"),
                         checked=lambda _it: cur_mode == "direct", enabled=running),
                ),
            ),
            Menu.SEPARATOR,
            Item(self._t("menu.coreStop" if running else "menu.coreStart"), self._on_core_toggle),
            Item(self._t("menu.coreRestart"), self._on_core_restart, enabled=running),
            Menu.SEPARATOR,
            Item(
                self._t("menu.autostart"),
                self._on_toggle_autostart,
                checked=lambda _it: tray_core.is_autostart_enabled(),
                enabled=getattr(sys, "frozen", False),
            ),
            Item(self._t("menu.openDataDir"), self._on_open_data_dir),
            Item(self._t("menu.openLogs"), self._on_open_logs),
            Item(self._t("menu.checkUpdate"), self._on_check_update),
            Menu.SEPARATOR,
            Item(self._t("menu.quit"), self._on_quit),
        )

    def _refresh_menu(self, icon):
        if not icon or self._quitting:
            return
        running = self._core_running()
        try:
            icon.icon = _load_tray_image(running)
            icon.title = self._t("tooltip.running" if running else "tooltip.stopped",
                                 proxy=self.S.PROXY_PORT)
            icon.menu = self._build_menu()
            icon.update_menu()
        except Exception:
            pass

    def _poll_loop(self, icon):
        while not self._quitting:
            time.sleep(4)
            if self._quitting:
                break
            running = self._core_running()
            ver = self._core_ver() if running else ""
            sp = self._sys_proxy_status()
            sp_key = (bool(sp.get("is_ours")), str(sp.get("server") or ""))
            if running != self._last_running or ver != self._last_ver or sp_key != self._last_sp:
                self._last_running = running
                self._last_ver = ver
                self._last_sp = sp_key
                self._refresh_menu(icon)

    def run(self, auto_open_setup=True):
        import pystray
        self.start_backend()
        if auto_open_setup and not os.path.isfile(self.S.SUBSCRIPTION_PATH):
            threading.Timer(
                0.8, lambda: tray_core.open_url(self.status_url.rstrip("/") + "/setup")
            ).start()
        running = self._core_running()
        self._last_running = running
        self._last_ver = self._core_ver() if running else ""
        icon = pystray.Icon(
            "mihomo-core",
            _load_tray_image(running),
            self._t("tooltip.running" if running else "tooltip.stopped", proxy=self.S.PROXY_PORT),
            menu=self._build_menu(),
        )
        self.icon = icon
        threading.Thread(target=self._poll_loop, args=(icon,), daemon=True).start()
        try:
            icon.run()
        finally:
            self._quitting = True
            self.stop_backend()


def main(argv=None):
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv and raw_argv[0] == "ctl":
        from importlib.machinery import SourceFileLoader
        from importlib.util import module_from_spec, spec_from_loader
        for cand in (
            os.path.join(getattr(sys, "_MEIPASS", ""), "mihomoctl.py"),
            os.path.join(ROOT_DIR, "app", "mihomoctl"),
        ):
            if cand and os.path.isfile(cand):
                loader = SourceFileLoader("mihomoctl", cand)
                spec = spec_from_loader("mihomoctl", loader)
                mod = module_from_spec(spec)
                sys.modules["mihomoctl"] = mod
                loader.exec_module(mod)
                return mod.main(raw_argv[1:])

    ap = argparse.ArgumentParser(description="Mihomo Core Desktop Tray")
    ap.add_argument("--headless-check", action="store_true",
                    help="验证模块与资产加载后退出（CI 冒烟用）")
    ap.add_argument("--no-browser", action="store_true",
                    help="单实例探测命中或首次无订阅时不自动弹浏览器")
    args = ap.parse_args(raw_argv)

    if args.headless_check:
        data_dir = core_manager.resolve_data_dir(
            os.path.join(ROOT_DIR, "app", "status_server.py")
        )
        cfg = tray_core.load_desktop_config(data_dir)
        for k, v in tray_core.desktop_env_from_config(cfg, data_dir).items():
            os.environ[k] = v
        import status_server as S  # noqa: E402
        print("OK", "version=" + S.APP_VERSION, "core_bin=" + str(S.CORE_BIN or ""))
        return 0

    data_dir = core_manager.resolve_data_dir(
        os.path.join(ROOT_DIR, "app", "status_server.py")
    )
    cfg = tray_core.load_desktop_config(data_dir)
    port = int(cfg.get("status_port") or 9092)
    if tray_core.probe_existing_instance(port):
        if not args.no_browser:
            sub_file = os.path.join(data_dir, "subscription_url")
            target = ("http://127.0.0.1:%d/ui/" % port) if os.path.isfile(sub_file) else ("http://127.0.0.1:%d/setup" % port)
            tray_core.open_url(target)
        return 0

    DesktopTrayApp().run(auto_open_setup=not args.no_browser)
    return 0


if __name__ == "__main__":
    sys.exit(main())
