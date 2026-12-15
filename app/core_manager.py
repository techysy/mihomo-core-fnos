#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""跨平台核心运行时辅助模块（仅 Python 标准库）。

为 status_server.py 与 mihomoctl 提供跨平台能力，同时保持飞牛 fnOS 现有行为 100% 兼容：
  - 平台/架构解析与资产名匹配（Linux .gz / macOS .gz / Windows .zip）
  - 数据目录隔离（MIHOMO_DATA_DIR -> fnOS @appcenter -> Win %APPDATA% / Unix ~/.mihomo-core）
  - 只读安装目录与可写 DATA_DIR/bin 内核二进制回退
  - 独立运行模式下的内核子进程托管（CoreManager）与资产初始化（config / geo / panel）
  - 桌面端系统代理读写（Windows WinINET / macOS networksetup）
"""
import gzip
import json
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile

APP_NAME = "mihomo-core"

ARCH_MAP = {
    "x86_64": ["amd64"], "amd64": ["amd64"],
    "aarch64": ["arm64"], "arm64": ["arm64"],
    "i386": ["386"], "i686": ["386"], "x86": ["386"],
    "armv8l": ["arm64", "armv7"], "armv7l": ["armv7", "armv6"],
    "armv6l": ["armv6", "armv5"], "armv5": ["armv5"],
    "ppc64le": ["ppc64le"], "riscv64": ["riscv64"], "s390x": ["s390x"],
    "loongarch64": ["loong64-abi1", "loong64-abi2"],
    "mips64": ["mips64"], "mips64l": ["mips64le"], "mips": ["mips-hardfloat"],
    "mipsel": ["mipsle-hardfloat", "mipsle-softfloat"],
}


def core_os(override=""):
    """返回上游 mihomo release 资产使用的操作系统标识：linux | darwin | windows。"""
    ov = (override or os.environ.get("MIHOMO_CORE_OS") or "").strip().lower()
    if ov in ("linux", "darwin", "windows"):
        return ov
    p = sys.platform.lower()
    if p.startswith("win") or p == "cygwin":
        return "windows"
    if p == "darwin":
        return "darwin"
    return "linux"


def core_bin_name(os_name=None):
    return "mihomo.exe" if core_os(os_name or "") == "windows" else "mihomo"


def core_arch_candidates(override_arch="", machine=None):
    """当前平台可尝试的资产架构名（按优先级）。"""
    ov = (override_arch or os.environ.get("MIHOMO_CORE_ARCH") or "").strip()
    if ov:
        return [ov]
    m = (machine if machine is not None else (platform.machine() or "")).lower()
    return ARCH_MAP.get(m) or [m or "amd64"]


def core_asset_candidates(os_name, arch, tag):
    """按 OS + 架构 + tag 生成上游 mihomo release 候选文件名列表。"""
    os_n = core_os(os_name)
    if os_n == "windows":
        return [
            "mihomo-windows-%s-%s.zip" % (arch, tag),
            "mihomo-windows-%s-compatible-%s.zip" % (arch, tag),
        ]
    if os_n == "darwin":
        return [
            "mihomo-darwin-%s-%s.gz" % (arch, tag),
            "mihomo-darwin-%s-compatible-%s.gz" % (arch, tag),
        ]
    return ["mihomo-linux-%s-%s.gz" % (arch, tag)]


def resolve_data_dir(script_path, app_name=APP_NAME):
    """解析运行数据目录：环境变量 > fnOS @appcenter > 平台用户数据目录。"""
    env_dir = (os.environ.get("MIHOMO_DATA_DIR") or "").strip()
    if env_dir:
        return env_dir

    script = os.path.abspath(script_path)
    parts = script.split(os.sep)
    if "@appcenter" in parts:
        idx = parts.index("@appcenter")
        if idx + 1 < len(parts):
            vol = os.sep.join(parts[:idx])
            app = parts[idx + 1]
            if vol and app:
                return os.path.join(vol, "@appdata", app)

    d = os.path.dirname(script)
    for _ in range(4):
        if os.path.basename(os.path.dirname(d)) == "@appdata":
            return os.path.dirname(d)
        d = os.path.dirname(d)

    if os.name == "nt":
        base = (os.environ.get("APPDATA") or "").strip() or os.path.expanduser("~")
        return os.path.join(base, app_name)
    return os.path.join(os.path.expanduser("~"), "." + app_name)


def is_dir_writable(path):
    """探测目录是否可写（不留残留文件）。"""
    if not path or not os.path.isdir(path):
        return False
    probe = os.path.join(path, ".write_probe_%d" % os.getpid())
    try:
        with open(probe, "wb") as f:
            f.write(b"")
        os.remove(probe)
        return True
    except OSError:
        return False


def _frozen_search_dirs():
    """PyInstaller 打包运行时的资源目录（--onefile 的 _MEIPASS 与 --onedir 可执行文件同级目录）。"""
    dirs = []
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", "")
        if meipass:
            dirs.append(meipass)
        dirs.append(os.path.dirname(os.path.abspath(sys.executable)))
    return dirs


def bundled_core_candidates(app_dir):
    names = ("mihomo.exe", "mihomo") if os.name == "nt" else ("mihomo",)
    out = []
    bases = [app_dir, os.path.join(app_dir, "target")]
    for fd in _frozen_search_dirs():
        if fd not in bases:
            bases.append(fd)
    for base in bases:
        for n in names:
            out.append(os.path.join(base, n))
    return out


def data_core_path(data_dir, os_name=None):
    return os.path.join(data_dir, "bin", core_bin_name(os_name))


def _ver_from_bin(path):
    if not path or not os.path.isfile(path):
        return ()
    try:
        out = subprocess.run([path, "-v"], capture_output=True, text=True, timeout=8).stdout or ""
    except Exception:
        return ()
    import re
    m = re.search(r"v?(\d+)\.(\d+)\.(\d+)", out)
    if not m:
        return ()
    return tuple(int(g) for g in m.groups())


def find_core_binary(app_dir, data_dir=None):
    """定位内核二进制：MIHOMO_CORE_BIN > DATA_DIR/bin > APP_DIR(/target)。"""
    forced = (os.environ.get("MIHOMO_CORE_BIN") or "").strip()
    if forced and os.path.isfile(forced):
        return forced

    bundled = None
    for cand in bundled_core_candidates(app_dir):
        if os.path.isfile(cand):
            bundled = cand
            break

    if data_dir:
        for cand in (os.path.join(data_dir, "bin", "mihomo.exe"),
                     os.path.join(data_dir, "bin", "mihomo")):
            if os.path.isfile(cand):
                if not bundled:
                    return cand
                # 若随包内核比 data_dir/bin 里的更新（例如刚升级了桌面安装包），优先随包内核
                v_data = _ver_from_bin(cand)
                v_bundled = _ver_from_bin(bundled)
                if v_data and v_bundled and v_bundled > v_data:
                    return bundled
                return cand
    return bundled


def should_store_core_in_data_dir(core_bin, data_dir):
    """当安装包目录不可写（如 Program Files / macOS .app）或显式指定时，热更新落到 DATA_DIR/bin。"""
    if (os.environ.get("MIHOMO_CORE_STORE") or "").strip().lower() == "data":
        return True
    if not core_bin:
        return bool(data_dir)
    if data_dir and os.path.abspath(core_bin).startswith(os.path.abspath(os.path.join(data_dir, "bin")) + os.sep):
        return True
    if getattr(sys, "frozen", False):
        return True
    parent = os.path.dirname(os.path.abspath(core_bin))
    if sys.platform == "darwin" and ".app/Contents/" in parent.replace("\\", "/"):
        return True
    return not is_dir_writable(parent)


def extract_core_archive(archive_path, dest_bin_path, is_zip=False):
    """安全解压 .gz 或 .zip 内核归档到 dest_bin_path，并赋予可执行权限。"""
    os.makedirs(os.path.dirname(os.path.abspath(dest_bin_path)), exist_ok=True)
    if is_zip or str(archive_path).lower().endswith(".zip"):
        with zipfile.ZipFile(archive_path, "r") as zf:
            members = [m for m in zf.infolist() if not m.is_dir()]
            picked = None
            for m in members:
                name = (m.filename or "").replace("\\", "/")
                parts = [p for p in name.split("/") if p and p != "."]
                if name.startswith("/") or ".." in parts:
                    raise RuntimeError("压缩包包含越界路径: %s" % m.filename)
                base = parts[-1].lower() if parts else ""
                if base.endswith(".exe") or base.startswith("mihomo"):
                    picked = m
                    break
            if picked is None and len(members) == 1:
                picked = members[0]
            if picked is None:
                raise RuntimeError("zip 内未找到 mihomo 可执行文件")
            with zf.open(picked, "r") as fin, open(dest_bin_path, "wb") as fout:
                shutil.copyfileobj(fin, fout)
    else:
        with gzip.open(archive_path, "rb") as fin, open(dest_bin_path, "wb") as fout:
            shutil.copyfileobj(fin, fout)
    try:
        os.chmod(dest_bin_path, 0o755)
    except OSError:
        pass
    return dest_bin_path


def minimal_config_yaml(proxy_port, api_port, bind_host="127.0.0.1", allow_lan=False,
                        panel_url="https://github.com/MetaCubeX/metacubexd/releases/latest/download/compressed-dist.tgz"):
    """生成最小可用 mihomo 配置（无订阅时也能拉起 API 与内置 MetaCubeXD 面板）。"""
    allow_lan_str = "true" if allow_lan else "false"
    return (
        "mixed-port: %s\n"
        "allow-lan: %s\n"
        "bind-address: '%s'\n"
        "mode: rule\n"
        "log-level: info\n"
        "external-controller: '%s:%s'\n"
        "external-ui: ui\n"
        "external-ui-url: %s\n"
        "proxies: []\n"
        "proxy-groups:\n"
        "  - name: \"自定义规则\"\n"
        "    type: select\n"
        "    proxies:\n"
        "      - DIRECT\n"
        "      - REJECT\n"
        "rules:\n"
        "  - MATCH,DIRECT\n"
    ) % (proxy_port, allow_lan_str, bind_host, bind_host, api_port, panel_url)


def preseed_geo_files(app_dir, data_dir):
    """若数据包内随带 geoip.metadb / geosite.dat，则预置到 DATA_DIR。"""
    os.makedirs(data_dir, exist_ok=True)
    parent = os.path.dirname(app_dir)
    search_dirs = [app_dir, os.path.join(app_dir, "target"), parent, os.path.join(parent, "target")]
    for fd in _frozen_search_dirs():
        if fd not in search_dirs:
            search_dirs.append(fd)
    copied = []
    for fname in ("geoip.metadb", "geosite.dat"):
        dst = os.path.join(data_dir, fname)
        if os.path.isfile(dst) and os.path.getsize(dst) > 0:
            continue
        for d in search_dirs:
            src = os.path.join(d, fname)
            if os.path.isfile(src) and os.path.getsize(src) > 0:
                try:
                    shutil.copy2(src, dst)
                    copied.append(fname)
                except OSError:
                    pass
                break
    return copied


class CoreManager(object):
    """跨平台 mihomo 内核子进程托管器（用于桌面端 / Docker / Linux 独立服务）。

    fnOS 模式下由 cmd/main 管理内核进程，不启用此类。
    """

    def __init__(self, get_core_bin, data_dir, config_path, log_path, api_url,
                 on_log=None):
        self._get_core_bin = get_core_bin
        self.data_dir = data_dir
        self.config_path = config_path
        self.log_path = log_path
        self.api_url = api_url
        self._on_log = on_log or (lambda _m: None)
        self._lock = threading.RLock()
        self._proc = None
        self._log_fp = None
        self._want_running = False
        self._monitor_thread = None

    @property
    def pid_file(self):
        return os.path.join(self.data_dir, "mihomo.pid")

    def is_running(self):
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def pid(self):
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return self._proc.pid
            return None

    def _api_ready(self):
        try:
            req = urllib.request.Request(self.api_url.rstrip("/") + "/version")
            with urllib.request.urlopen(req, timeout=1.5) as r:
                return r.status == 200 and b'"version"' in r.read(512)
        except Exception:
            return False

    def start(self, wait_seconds=15):
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return (True, "内核已在运行 (pid %d)" % self._proc.pid)
            core_bin = self._get_core_bin()
            if not core_bin or not os.path.isfile(core_bin):
                return (False, "未找到内核二进制")
            if not os.path.isfile(self.config_path):
                return (False, "配置文件不存在: %s" % self.config_path)

            os.makedirs(self.data_dir, exist_ok=True)
            self._close_log()
            try:
                self._log_fp = open(self.log_path, "ab")
            except OSError:
                self._log_fp = None

            kw = {
                "stdout": self._log_fp if self._log_fp else subprocess.DEVNULL,
                "stderr": subprocess.STDOUT,
                "stdin": subprocess.DEVNULL,
                "cwd": self.data_dir,
            }
            if os.name == "nt":
                kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

            try:
                self._proc = subprocess.Popen(
                    [core_bin, "-d", self.data_dir, "-f", self.config_path],
                    **kw
                )
            except Exception as e:
                self._close_log()
                self._proc = None
                return (False, "启动内核失败: %s" % e)

            self._want_running = True
            try:
                with open(self.pid_file, "w", encoding="utf-8") as f:
                    f.write(str(self._proc.pid))
            except OSError:
                pass
            self._on_log("CoreManager: started mihomo pid=%d (%s)" % (self._proc.pid, core_bin))

            if self._monitor_thread is None or not self._monitor_thread.is_alive():
                self._monitor_thread = threading.Thread(target=self._watch_loop, daemon=True)
                self._monitor_thread.start()

        deadline = time.time() + max(1, wait_seconds)
        while time.time() < deadline:
            if not self.is_running():
                return (False, "内核启动后很快退出，请查看日志")
            if self._api_ready():
                return (True, "内核已就绪")
            time.sleep(0.4)
        return (True, "内核已启动（API 尚未就绪）")

    def _close_log(self):
        if self._log_fp is not None:
            try:
                self._log_fp.close()
            except OSError:
                pass
            self._log_fp = None

    def stop(self, timeout=6):
        with self._lock:
            self._want_running = False
            proc = self._proc
            if proc is None:
                self._remove_pid()
                return (True, "内核未在运行")
            if proc.poll() is None:
                self._on_log("CoreManager: stopping mihomo pid=%d" % proc.pid)
                try:
                    proc.terminate()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    try:
                        proc.kill()
                        proc.wait(timeout=3)
                    except Exception:
                        pass
            self._proc = None
            self._close_log()
            self._remove_pid()
            return (True, "内核已停止")

    def restart(self, wait_seconds=15):
        self.stop()
        time.sleep(0.3)
        return self.start(wait_seconds=wait_seconds)

    def _remove_pid(self):
        try:
            if os.path.isfile(self.pid_file):
                os.remove(self.pid_file)
        except OSError:
            pass

    def _watch_loop(self):
        backoff = 2.0
        while True:
            time.sleep(1.5)
            with self._lock:
                if not self._want_running:
                    return
                proc = self._proc
                if proc is None or proc.poll() is None:
                    backoff = 2.0
                    continue
                rc = proc.returncode
                self._proc = None
                self._close_log()
                self._on_log("CoreManager: mihomo exited unexpectedly (rc=%s), restarting in %.1fs" % (rc, backoff))
            time.sleep(backoff)
            backoff = min(backoff * 2.0, 20.0)
            with self._lock:
                if not self._want_running:
                    return
            self.start(wait_seconds=10)


# ─────────────────────────────────────────────────────────────────
# 桌面系统代理控制（Windows WinINET / macOS networksetup）
# 支持接管前自动备份外部代理（如局域网 NAS 代理），关闭或退出时自动恢复。
# ─────────────────────────────────────────────────────────────────
def _sysproxy_backup_path(data_dir=None):
    d = data_dir or resolve_data_dir(__file__)
    return os.path.join(d, "sysproxy_backup.json")


def _load_sysproxy_backup(data_dir=None):
    p = _sysproxy_backup_path(data_dir)
    if not os.path.isfile(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            raw = json.load(f)
        return raw if isinstance(raw, dict) else None
    except Exception:
        return None


def _save_sysproxy_backup(snap, data_dir=None):
    p = _sysproxy_backup_path(data_dir)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = "%s.tmp.%d" % (p, os.getpid())
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(snap, f, ensure_ascii=False, indent=2)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, p)


def _remove_sysproxy_backup(data_dir=None):
    p = _sysproxy_backup_path(data_dir)
    try:
        if os.path.isfile(p):
            os.remove(p)
    except OSError:
        pass


def _is_local_proxy_server(server, expected_port=7890):
    """判断 ProxyServer 字符串是否指向本机监听端口。"""
    s = (server or "").strip().lower()
    if not s:
        return False
    port_str = str(int(expected_port))
    targets = {"127.0.0.1:%s" % port_str, "localhost:%s" % port_str, "[::1]:%s" % port_str}
    # Windows 支持分协议格式如 "http=127.0.0.1:7890;https=127.0.0.1:7890"
    parts = [p.strip() for p in s.split(";") if p.strip()]
    if not parts:
        return False
    vals = [p.split("=", 1)[1].strip() if "=" in p else p for p in parts]
    return all(v in targets for v in vals)


def _classify_sysproxy(enabled, server, expected_port=7890, auto_config_url="", backup=None):
    enabled = bool(enabled)
    server = str(server or "").strip()
    pac = str(auto_config_url or "").strip()
    is_ours = enabled and not pac and _is_local_proxy_server(server, expected_port)
    external = (enabled and not is_ours) or bool(pac)
    out = {
        "enabled": enabled,
        "server": server or (pac if pac else ""),
        "is_ours": is_ours,
        "external": external,
    }
    if pac:
        out["auto_config_url"] = pac
    if isinstance(backup, dict):
        out["has_backup"] = True
        b_srv = backup.get("server") or backup.get("auto_config_url") or ""
        out["backup_enabled"] = bool(backup.get("enabled") or backup.get("auto_config_url"))
        out["backup_server"] = str(b_srv)
    else:
        out["has_backup"] = False
        out["backup_enabled"] = False
        out["backup_server"] = ""
    return out


def _win_read_internet_settings():
    import winreg
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
    out = {"enabled": False, "server": "", "override": "", "auto_config_url": ""}
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ) as k:
        for reg_name, field, default in (
            ("ProxyEnable", "enabled", 0),
            ("ProxyServer", "server", ""),
            ("ProxyOverride", "override", ""),
            ("AutoConfigURL", "auto_config_url", ""),
        ):
            try:
                val, _ = winreg.QueryValueEx(k, reg_name)
                out[field] = bool(val) if field == "enabled" else str(val or "")
            except FileNotFoundError:
                out[field] = bool(default) if field == "enabled" else default
    return out


def _win_refresh_proxy():
    import ctypes
    wininet = ctypes.windll.wininet
    wininet.InternetSetOptionW(0, 39, 0, 0)  # INTERNET_OPTION_SETTINGS_CHANGED
    wininet.InternetSetOptionW(0, 37, 0, 0)  # INTERNET_OPTION_REFRESH


def get_system_proxy_status(expected_port=7890, data_dir=None):
    """查询当前操作系统代理开关状态，区分本机代理与外部既有代理。"""
    backup = _load_sysproxy_backup(data_dir)
    if os.name == "nt":
        try:
            cur = _win_read_internet_settings()
            res = _classify_sysproxy(
                cur["enabled"], cur["server"], expected_port=expected_port,
                auto_config_url=cur["auto_config_url"], backup=backup,
            )
            res.update({"ok": True, "supported": True, "platform": "windows"})
            return res
        except Exception as e:
            return {"ok": False, "supported": True, "platform": "windows", "message": str(e)}

    if sys.platform == "darwin":
        try:
            svcs = _mac_active_services()
            if not svcs:
                res = _classify_sysproxy(False, "", expected_port=expected_port, backup=backup)
                res.update({"ok": True, "supported": True, "platform": "darwin"})
                return res
            out = subprocess.run(["networksetup", "-getwebproxy", svcs[0]],
                                 capture_output=True, text=True, timeout=5).stdout or ""
            enabled = "Enabled: Yes" in out
            host = ""
            port = ""
            for ln in out.splitlines():
                if ln.startswith("Server:"):
                    host = ln.split(":", 1)[1].strip()
                elif ln.startswith("Port:"):
                    port = ln.split(":", 1)[1].strip()
            server = ("%s:%s" % (host, port)) if (host and port and port != "0") else ""
            res = _classify_sysproxy(enabled, server, expected_port=expected_port, backup=backup)
            res.update({"ok": True, "supported": True, "platform": "darwin", "services": svcs})
            return res
        except Exception as e:
            return {"ok": False, "supported": True, "platform": "darwin", "message": str(e)}

    return {"ok": True, "supported": False, "platform": core_os(), "enabled": False,
            "server": "", "is_ours": False, "external": False,
            "has_backup": False, "backup_enabled": False, "backup_server": "",
            "message": "当前平台暂不支持自动切换系统代理"}


def _mac_active_services():
    out = subprocess.run(["networksetup", "-listallnetworkservices"],
                         capture_output=True, text=True, timeout=5).stdout or ""
    svcs = []
    for ln in out.splitlines()[1:]:
        s = ln.strip()
        if not s or s.startswith("*"):
            continue
        svcs.append(s)
    return svcs


def _mac_read_service_snapshot(svc):
    snap = {}
    for kind, cmd in (("web", "-getwebproxy"), ("secure", "-getsecurewebproxy"),
                      ("socks", "-getsocksfirewallproxy")):
        out = subprocess.run(["networksetup", cmd, svc],
                             capture_output=True, text=True, timeout=5).stdout or ""
        en = "Enabled: Yes" in out
        host = ""
        port = ""
        for ln in out.splitlines():
            if ln.startswith("Server:"):
                host = ln.split(":", 1)[1].strip()
            elif ln.startswith("Port:"):
                port = ln.split(":", 1)[1].strip()
        snap[kind] = {"enabled": en, "host": host, "port": port}
    return snap


def set_system_proxy(enable, proxy_port=7890, host="127.0.0.1", data_dir=None, restore=True):
    """开启或关闭桌面系统代理；接管外部代理前自动备份，关闭时自动恢复。"""
    enable = bool(enable)
    port = int(proxy_port)
    if os.name == "nt":
        try:
            import winreg
            key_path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
            if enable:
                cur = _win_read_internet_settings()
                cur_cls = _classify_sysproxy(
                    cur["enabled"], cur["server"], expected_port=port,
                    auto_config_url=cur["auto_config_url"],
                )
                if not cur_cls["is_ours"] and _load_sysproxy_backup(data_dir) is None:
                    if cur["enabled"] or cur["server"] or cur["auto_config_url"] or cur["override"]:
                        _save_sysproxy_backup({
                            "platform": "windows",
                            "enabled": bool(cur["enabled"]),
                            "server": cur["server"],
                            "override": cur["override"],
                            "auto_config_url": cur["auto_config_url"],
                        }, data_dir=data_dir)
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as k:
                    winreg.SetValueEx(k, "ProxyEnable", 0, winreg.REG_DWORD, 1)
                    winreg.SetValueEx(k, "ProxyServer", 0, winreg.REG_SZ, "%s:%d" % (host, port))
                    winreg.SetValueEx(
                        k, "ProxyOverride", 0, winreg.REG_SZ,
                        "localhost;127.*;10.*;172.16.*;172.17.*;172.18.*;172.19.*;172.20.*;172.21.*;"
                        "172.22.*;172.23.*;172.24.*;172.25.*;172.26.*;172.27.*;172.28.*;172.29.*;"
                        "172.30.*;172.31.*;192.168.*;<local>"
                    )
                    try:
                        winreg.DeleteValue(k, "AutoConfigURL")
                    except FileNotFoundError:
                        pass
                _win_refresh_proxy()
                backup = _load_sysproxy_backup(data_dir)
                res = _classify_sysproxy(True, "%s:%d" % (host, port), expected_port=port, backup=backup)
                res.update({"ok": True, "supported": True, "platform": "windows", "restored": False})
                return res

            backup = _load_sysproxy_backup(data_dir) if restore else None
            restored = False
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE) as k:
                if isinstance(backup, dict) and backup.get("platform") == "windows":
                    winreg.SetValueEx(k, "ProxyEnable", 0, winreg.REG_DWORD, 1 if backup.get("enabled") else 0)
                    for reg_name, field in (("ProxyServer", "server"), ("ProxyOverride", "override"),
                                            ("AutoConfigURL", "auto_config_url")):
                        val = backup.get(field) or ""
                        if val:
                            winreg.SetValueEx(k, reg_name, 0, winreg.REG_SZ, str(val))
                        else:
                            try:
                                winreg.DeleteValue(k, reg_name)
                            except FileNotFoundError:
                                pass
                    restored = True
                else:
                    winreg.SetValueEx(k, "ProxyEnable", 0, winreg.REG_DWORD, 0)
            _remove_sysproxy_backup(data_dir)
            _win_refresh_proxy()
            cur = _win_read_internet_settings()
            res = _classify_sysproxy(cur["enabled"], cur["server"], expected_port=port,
                                     auto_config_url=cur["auto_config_url"])
            res.update({"ok": True, "supported": True, "platform": "windows", "restored": restored})
            return res
        except Exception as e:
            return {"ok": False, "message": "设置 Windows 系统代理失败: %s" % e}

    if sys.platform == "darwin":
        try:
            svcs = _mac_active_services()
            if not svcs:
                return {"ok": False, "message": "未检测到可用的 macOS 网络服务"}
            if enable:
                cur_status = get_system_proxy_status(expected_port=port, data_dir=data_dir)
                if not cur_status.get("is_ours") and _load_sysproxy_backup(data_dir) is None:
                    svc_snaps = {s: _mac_read_service_snapshot(s) for s in svcs}
                    if any(v["enabled"] or v["host"] for sn in svc_snaps.values() for v in sn.values()):
                        _save_sysproxy_backup({
                            "platform": "darwin",
                            "enabled": bool(cur_status.get("enabled")),
                            "server": cur_status.get("server") or "",
                            "services": svc_snaps,
                        }, data_dir=data_dir)
                for svc in svcs:
                    for cmd in ("-setwebproxy", "-setsecurewebproxy", "-setsocksfirewallproxy"):
                        subprocess.run(["networksetup", cmd, svc, host, str(port)],
                                       capture_output=True, text=True, timeout=5)
                    for cmd in ("-setwebproxystate", "-setsecurewebproxystate", "-setsocksfirewallproxystate"):
                        subprocess.run(["networksetup", cmd, svc, "on"],
                                       capture_output=True, text=True, timeout=5)
                backup = _load_sysproxy_backup(data_dir)
                res = _classify_sysproxy(True, "%s:%d" % (host, port), expected_port=port, backup=backup)
                res.update({"ok": True, "supported": True, "platform": "darwin", "services": svcs, "restored": False})
                return res

            backup = _load_sysproxy_backup(data_dir) if restore else None
            restored = False
            if isinstance(backup, dict) and backup.get("platform") == "darwin":
                svc_snaps = backup.get("services") or {}
                for svc in svcs:
                    sn = svc_snaps.get(svc) or {}
                    for kind, set_cmd, state_cmd in (
                        ("web", "-setwebproxy", "-setwebproxystate"),
                        ("secure", "-setsecurewebproxy", "-setsecurewebproxystate"),
                        ("socks", "-setsocksfirewallproxy", "-setsocksfirewallproxystate"),
                    ):
                        info = sn.get(kind) or {}
                        if info.get("host") and info.get("port") and str(info.get("port")) != "0":
                            subprocess.run(["networksetup", set_cmd, svc, str(info["host"]), str(info["port"])],
                                           capture_output=True, text=True, timeout=5)
                        subprocess.run(["networksetup", state_cmd, svc, "on" if info.get("enabled") else "off"],
                                       capture_output=True, text=True, timeout=5)
                restored = True
            else:
                for svc in svcs:
                    for cmd in ("-setwebproxystate", "-setsecurewebproxystate", "-setsocksfirewallproxystate"):
                        subprocess.run(["networksetup", cmd, svc, "off"],
                                       capture_output=True, text=True, timeout=5)
            _remove_sysproxy_backup(data_dir)
            cur_status = get_system_proxy_status(expected_port=port, data_dir=data_dir)
            cur_status.update({"ok": True, "restored": restored})
            return cur_status
        except Exception as e:
            return {"ok": False, "message": "设置 macOS 系统代理失败: %s" % e}

    return {"ok": False, "supported": False, "message": "当前平台不支持自动设置系统代理"}
