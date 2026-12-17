#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mihomo-core 离线自测（不联网、不依赖 NAS）。

    python3 scripts/selftest.py            # 全部
    python3 scripts/selftest.py --only engine
    python3 scripts/selftest.py -v         # 打印每项说明

覆盖：
  engine   订阅改写与校验闸门、原子写盘、失败回滚、规则注入幂等、规则规范化、
           内核热更新（假 GitHub + 假内核）、下载损坏保留原内核、任务互斥与脏状态回收、
           内置面板（external-ui 注入、下载/解压/替换、越界包拒绝、版本回读）
  http     状态页无原生弹窗、接口状态码约定、鉴权、请求体健壮性、keep-alive、进度接口
  cli      本地模式与远程模式、退出码、--json、破坏性操作需 --yes

全部用随机空闲端口与临时目录，可重复运行。
"""
import argparse
import gzip
import io
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
WORK = os.path.join(ROOT, ".selftest")

FAKE_TAG = "v9.9.9"
FAKE_NEW_VER = "9.9.9"
FAKE_OLD_VER = "1.0.0"
FAKE_PANEL_TAG = "v2099.1.1"
FAKE_PANEL_VER = "2099.1.1"
FAKE_PANEL_OLD = "2099.1.0"

SUB_OK = (b"mixed-port: 7893\nallow-lan: false\nport: 7894\n"
          b"proxies:\n  - name: n1\n    type: ss\n    server: 1.2.3.4\n    port: 8388\n"
          b"    cipher: aes-256-gcm\n    password: x\n"
          b"  - name: n2\n    type: ss\n    server: 1.2.3.4\n    port: 8388\n"
          b"    cipher: aes-256-gcm\n    password: x\n"
          b"proxy-groups:\n  - name: \"\xf0\x9f\x92\xac Ai\xe5\xb9\xb3\xe5\x8f\xb0\"\n"
          b"    type: select\n    proxies: [n1, n2]\n"
          b"rules:\n  - DOMAIN-SUFFIX,google.com,n1\n  - MATCH\n")
SUB_BAD = b"mixed-port: 7893\nBROKEN: yes\nproxies:\n  - name: n1\n"
SUB_HTML = b"<html><body>login required</body></html>"
SUB_EMPTY = b""
SUB_HUGE = b"x" * 4096


def free_port():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def build_panel_tgz(path, version=FAKE_PANEL_VER, evil=False, extra_dir=False):
    """造一个和上游 compressed-dist.tgz 同结构的面板包（成员带 ./ 前缀）。

    evil=True 时塞入越界路径（../escape），用于验证 zip-slip 防护；
    extra_dir=True 时全部文件放在单个顶层目录 dist/ 下（另一种上游布局）。
    """
    work = path + ".src"
    shutil.rmtree(work, ignore_errors=True)
    payload = os.path.join(work, "dist") if extra_dir else work
    os.makedirs(os.path.join(payload, "_nuxt"), exist_ok=True)
    with open(os.path.join(payload, "index.html"), "w", encoding="utf-8") as f:
        f.write("<!doctype html><html><head><title>MetaCubeXD %s</title></head>"
                "<body>panel</body></html>\n" % version)
    with open(os.path.join(payload, "_nuxt", "entry.js"), "w", encoding="utf-8") as f:
        f.write("console.log('panel %s')\n" % version)
    # 上游包里就有 config.js（运行时配置，index.html 同步加载）：状态页浮钮的注入点
    with open(os.path.join(payload, "config.js"), "w", encoding="utf-8") as f:
        f.write("window.__METACUBEXD_CONFIG__ = {\n"
                "  defaultBackendURL: '',\n  githubToken: '',\n}\n")
    if evil:
        with open(os.path.join(work, "escape.txt"), "w", encoding="utf-8") as f:
            f.write("should never be written\n")
    with tarfile.open(path, "w:gz") as tar:
        if evil:
            tar.add(os.path.join(work, "escape.txt"), arcname="../escape.txt")
        # 上游 compressed-dist.tgz 由 GNU tar 打出，成员名带 ./ 前缀，并且
        # 含「归档根自身」这一条目录项（"./"）—— 越界判定必须放过它，
        # 否则真实包一个文件都装不上（v1.2.0 实测踩到）
        ti = tarfile.TarInfo("./")
        ti.type = tarfile.DIRTYPE
        tar.addfile(ti)
        for base, dirs, files in os.walk(payload):
            rel_dir = os.path.relpath(base, work).replace(os.sep, "/")
            if rel_dir != ".":
                ti = tarfile.TarInfo("./" + rel_dir + "/")
                ti.type = tarfile.DIRTYPE
                tar.addfile(ti)
            for name in sorted(files):
                full = os.path.join(base, name)
                rel = os.path.relpath(full, work).replace(os.sep, "/")
                tar.add(full, arcname="./" + rel)
    shutil.rmtree(work, ignore_errors=True)
    return path


class FakeServer(object):
    """假 GitHub + 假面板 + 假订阅源（一个端口全包）。"""

    def __init__(self, gz_path, panel_tgz=None, panel_tag=FAKE_PANEL_TAG):
        import http.server
        self.port = free_port()
        self.gz = gz_path
        self.panel = panel_tgz
        self.panel_tag = panel_tag
        self.panel_asset_name = "compressed-dist.tgz"
        self.mode = "ok"
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _send(self, body, ctype="application/json", code=200):
                self.send_response(code)
                if body is not None:
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if body is not None:
                    self.wfile.write(body)

            def do_GET(self):
                if self.path.startswith("/sub"):
                    return self._send(SUB_OK, "text/plain")
                if self.path.startswith("/broken"):
                    return self._send(SUB_BAD, "text/plain")
                if self.path.startswith("/html"):
                    return self._send(SUB_HTML, "text/html")
                if self.path.startswith("/empty"):
                    return self._send(SUB_EMPTY, "text/plain")
                if self.path.startswith("/huge"):
                    return self._send(SUB_HUGE, "text/plain")
                if outer.mode == "ratelimit":
                    return self._send(None, code=403)
                if outer.mode == "notjson":
                    return self._send(b"<html>nope</html>", "text/html")
                if self.path.endswith("/latest") and "/repos/" in self.path:
                    if "metacubexd" in self.path:
                        if outer.panel is None:
                            return self._send(None, code=404)
                        try:
                            size = os.path.getsize(outer.panel)
                        except OSError:
                            size = 0
                        return self._send(json.dumps({
                            "tag_name": outer.panel_tag, "name": outer.panel_tag,
                            "assets": [{"name": outer.panel_asset_name,
                                       "browser_download_url":
                                           "http://127.0.0.1:%d/panel-dl" % outer.port,
                                       "size": size}]}).encode())
                    try:
                        size = os.path.getsize(outer.gz)
                    except OSError:
                        size = 0
                    arch = outer.arch()
                    zip_bytes = outer._make_zip_bytes()
                    return self._send(json.dumps({
                        "tag_name": FAKE_TAG, "name": FAKE_TAG,
                        "assets": [
                            {"name": "mihomo-linux-%s-%s.gz" % (arch, FAKE_TAG),
                             "browser_download_url": "http://127.0.0.1:%d/dl.gz" % outer.port,
                             "size": size},
                            {"name": "mihomo-darwin-%s-%s.gz" % (arch, FAKE_TAG),
                             "browser_download_url": "http://127.0.0.1:%d/dl.gz" % outer.port,
                             "size": size},
                            {"name": "mihomo-windows-%s-%s.zip" % (arch, FAKE_TAG),
                             "browser_download_url": "http://127.0.0.1:%d/dl.zip" % outer.port,
                             "size": len(zip_bytes)},
                        ]}).encode())
                if self.path == "/panel-dl":
                    if outer.panel is None or not os.path.isfile(outer.panel):
                        return self._send(None, code=404)
                    return self._send(open(outer.panel, "rb").read(),
                                      "application/octet-stream")
                if self.path == "/dl.gz":
                    raw = open(outer.gz, "rb").read()
                    if outer.mode == "truncated":
                        return self._send(raw[:40], "application/octet-stream")
                    if outer.mode == "badbin":
                        return self._send(gzip.compress(b"not a kernel"), "application/octet-stream")
                    return self._send(raw, "application/octet-stream")
                if self.path == "/dl.zip":
                    raw = outer._make_zip_bytes()
                    if outer.mode == "truncated":
                        return self._send(raw[:40], "application/octet-stream")
                    if outer.mode == "badbin":
                        buf = io.BytesIO()
                        with zipfile.ZipFile(buf, "w") as zf:
                            zf.writestr("mihomo-windows-amd64.exe", b"not a kernel")
                        return self._send(buf.getvalue(), "application/octet-stream")
                    return self._send(raw, "application/octet-stream")
                self._send(None, code=404)

            def do_POST(self):
                if self.path == "/upgrade":
                    self.rfile.read(int(self.headers.get("Content-Length", 0) or 0))
                    return self._send(json.dumps({"ok": True, "message": "面板已更新到最新版"}).encode())
                if self.path == "/upgrade-fail":
                    return self._send(json.dumps({"ok": False, "message": "面板写入失败"}).encode())
                self.do_GET()

            def log_message(self, *a):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def _make_zip_bytes(self):
        try:
            with gzip.open(self.gz, "rb") as f:
                payload = f.read()
        except Exception:
            payload = (FAKE_KERNEL % FAKE_NEW_VER).encode()
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("mihomo-windows-%s.exe" % self.arch(), payload)
        return buf.getvalue()

    @staticmethod
    def arch():
        m = (platform.machine() or "").lower()
        return {"x86_64": "amd64", "aarch64": "arm64", "arm64": "arm64",
                "i686": "386", "i386": "386", "armv7l": "armv7",
                "armv6l": "armv6", "riscv64": "riscv64", "ppc64le": "ppc64le",
                "mips64": "mips64", "s390x": "s390x",
                "loongarch64": "loong64-abi1"}.get(m, m or "amd64")

    def __enter__(self):
        self.thread.start()
        # 确认真的在应答，否则后面全是「连接被拒」的假失败
        for _ in range(30):
            try:
                # /sub 与 mode 无关，始终返回订阅内容：用它确认真的在应答
                with urllib.request.urlopen("http://127.0.0.1:%d/sub" % self.port,
                                            timeout=2) as r:
                    r.read()
                return self
            except Exception:
                time.sleep(0.1)
        raise RuntimeError("假服务未能启动（端口 %d）" % self.port)

    def __exit__(self, *a):
        try:
            self.httpd.shutdown()
            self.httpd.server_close()
        except Exception:
            pass


FAKE_KERNEL = "MIHOMO-FAKE-KERNEL version %s\n"


def write_fake_kernel(path, ver):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(FAKE_KERNEL % ver)
    os.chmod(path, 0o755)


class Reporter(object):
    def __init__(self, verbose=False):
        self.passed, self.failed, self.verbose = 0, [], verbose
        # 无终端（CI 日志、管道）时不写 ANSI 码，避免脏输出
        self.c = sys.stdout.isatty()

    def _g(self, t):
        return "\033[32m✓\033[0m " + t if self.c else "OK  " + t

    def _r(self, t):
        return "\033[31m✗\033[0m " + t if self.c else "FAIL " + t

    def ok(self, name, detail=""):
        self.passed += 1
        if self.verbose:
            print("  %s%s" % (self._g(name), (" — " + detail) if detail else ""))

    def fail(self, name, expected, got):
        self.failed.append((name, expected, got))
        print("  %s\n      期望: %s\n      实际: %s" % (self._r(name), expected, got))

    def check(self, name, cond, expected="真", got="", detail=""):
        if cond:
            self.ok(name, detail)
        else:
            self.fail(name, expected, got or "假")
        return bool(cond)

    def eq(self, name, got, want):
        return self.check(name, got == want, repr(want), repr(got))

    def summary(self):
        print("\n%s 通过 %d 项，失败 %d 项" % ("=" * 46, self.passed, len(self.failed)))
        for n, e, g in self.failed:
            print("  ✗ %s（期望 %s / 实际 %s）" % (n, e, g))
        return 1 if self.failed else 0


def load_engine(data_dir, core_bin, gh_port, clash_port):
    """import status_server 并把路径 / 外部地址指到测试环境。"""
    if ROOT not in sys.path:
        sys.path.insert(0, APP)
    os.environ["MIHOMO_DATA_DIR"] = data_dir
    for m in list(sys.modules):
        if m == "status_server":
            del sys.modules[m]
    import status_server as S
    S.DATA_DIR = data_dir
    S.CONFIG_PATH = os.path.join(data_dir, "config.yaml")
    S.CUSTOM_RULES_PATH = os.path.join(data_dir, "custom-rules.txt")
    S.SUBSCRIPTION_PATH = os.path.join(data_dir, "subscription_url")
    S.LOG_PATH = os.path.join(data_dir, "mihomo.log")
    S.UI_DIR = os.path.join(data_dir, "ui")
    S.UI_VERSION_PATH = os.path.join(data_dir, "ui.version")
    S.CORE_BIN = core_bin
    S.APP_DIR = os.path.dirname(core_bin)
    S.find_core_binary = lambda: core_bin
    S.find_main_script = lambda: None            # 避免真的去 restart
    S.CLASH_API = "http://127.0.0.1:%d" % clash_port
    S.GH_API = "http://127.0.0.1:%d" % gh_port
    S.GH_BASE = "http://127.0.0.1:%d" % gh_port
    S.SKIP_CONFIG_TEST = False
    S._RELEASE_CACHE.update(ts=0.0, rel=None)
    S._PANEL_RELEASE_CACHE.update(ts=0.0, rel=None)
    S._PANEL_SERVED_CACHE.update(ts=0.0, val=False)
    return S


def reset_panel_cache(S):
    S._PANEL_RELEASE_CACHE.update(ts=0.0, rel=None)
    S._PANEL_SERVED_CACHE.update(ts=0.0, val=False)


# ── 假内核的 subprocess 替身（Windows 无法直接执行无后缀脚本）──
# 只替换 status_server 模块内的 subprocess 引用，不污染全局模块。
def install_fake_subprocess(S):
    class Shims(object):
        def __init__(self, orig):
            self.orig = orig

        def run(self, argv, *a, **kw):
            argv = list(argv)
            exe = str(argv[0])
            if not os.path.isfile(exe):
                raise FileNotFoundError(exe)
            body = open(exe, encoding="utf-8", errors="replace").read()
            ver = ""
            for ln in body.splitlines():
                if ln.startswith(FAKE_KERNEL.split(" version")[0].rstrip()):
                    ver = ln.split(" version ")[-1].strip()
            if "-v" in argv:
                return self.Fake(0, "Mihomo Meta Kernel version %s\n" % ver)
            if "-t" in argv:
                cfg = argv[argv.index("-f") + 1] if "-f" in argv else ""
                text = open(cfg, encoding="utf-8", errors="replace").read() \
                    if cfg and os.path.isfile(cfg) else ""
                if "BROKEN" in text:
                    return self.Fake(1, 'time="error" msg="configuration file is broken: bad proxy"')
                return self.Fake(0, 'time="info" msg="configuration test successful"')
            return self.Fake(0, "")

        def Popen(self, *a, **kw):
            return self.orig.Popen(*a, **kw)

        def __getattr__(self, name):
            # TimeoutExpired 等其余属性透传给真 subprocess
            return getattr(self.orig, name)

        class Fake(object):
            def __init__(self, rc, out="", err=""):
                self.returncode, self.stdout, self.stderr = rc, out, err

    shim = Shims(S.subprocess)
    S.subprocess = shim
    return shim


def panel_tests(rep, S, gh, data):
    """内置面板（external-ui 统一网关）：注入、下载、解压、替换、版本回读、失败保护。"""
    ui_dir = S.UI_DIR
    clash = FakeClash(ui_dir)
    clash.thread.start()          # 不用 with：漏了 start 会让所有 API 调用超时
    orig_clash = S.CLASH_API
    orig_proxy = os.environ.get("MIHOMO_PANEL_PROXY")
    S.CLASH_API = "http://127.0.0.1:%d" % clash.port
    # 让 _core_alive() 为真（代理兜底分支要求内核在跑）
    S.atomic_write(os.path.join(data, "mihomo.pid"), str(os.getpid()))

    def set_panel(version, **kw):
        """造面板包并让假 release 的 tag 与之匹配。"""
        path = build_panel_tgz(os.path.join(data, "panel-%s.tgz" % version), version=version, **kw)
        gh.panel, gh.panel_tag = path, "v" + version
        reset_panel_cache(S)
        return path

    try:
        # A) external-ui 注入：缺失时补上，已对时不动
        S.atomic_write(S.CONFIG_PATH, "mixed-port: 7890\nproxies:\n  - name: a\n")
        changed, new = S.external_ui_needed()
        rep.check("缺 external-ui 时判定要改", changed is True)
        rep.check("注入 external-ui: ui", "external-ui: ui" in new, "含 external-ui: ui", new[:200])
        rep.check("同时写 external-ui-url", "external-ui-url:" in new and "compressed-dist.tgz" in new,
                  "含面板下载地址", new[:220])
        changed2, new2 = S.external_ui_needed(new)
        rep.eq("已配置时幂等（不再改动）", (changed2, new2), (False, new))
        # 已有 external-ui 但缺 url：只补 url，不该改动目录键
        only_dir = "external-ui: ui\nproxies:\n  - name: a\n"
        c3, n3 = S.external_ui_needed(only_dir)
        rep.check("只缺 url 时补 url", c3 is True and n3.count("external-ui:") == 1,
                  "external-ui 只有一行", n3[:200])

        # B) 未安装时的检查
        set_panel(FAKE_PANEL_VER)
        chk = S.do_panel_check()
        rep.check("panel_check 报告未安装",
                  chk.get("ok") and not chk.get("installed") and chk.get("latest") == FAKE_PANEL_VER,
                  "latest=%s installed=false" % FAKE_PANEL_VER, str(chk)[:200])

        # C) 首次安装：下载 → 解压 → 替换 → 注入 → 重启内核挂载 /ui
        r = S.do_update_panel()
        rep.check("面板安装成功", r.get("ok") is True, "ok=true", json.dumps(r, ensure_ascii=False)[:220])
        rep.check("index.html 已落盘", os.path.isfile(os.path.join(ui_dir, "index.html")))
        rep.check("子目录一并解出", os.path.isfile(os.path.join(ui_dir, "_nuxt", "entry.js")))
        rep.eq("版本标记写入 ui.version", S.panel_version(), FAKE_PANEL_VER)
        rep.eq("版本标记不在 ui 目录内", os.path.isfile(os.path.join(ui_dir, ".version")), False)
        cfg = open(S.CONFIG_PATH, encoding="utf-8").read()
        rep.check("配置已写入 external-ui", "external-ui: ui" in cfg, "含 external-ui: ui", cfg[:200])
        rep.eq("内核被重启一次以挂载 /ui", clash.restart_calls, 1)
        rep.check("安装后 /ui 已挂载", S.panel_served(force=True) is True)
        rep.check("结果报告 served", r.get("served") is True, "served=true", str(r)[:160])
        junk = [x for x in os.listdir(data)
                if x.startswith("panel.new") or x.endswith(".part") or x.endswith(".old")]
        rep.eq("无面板临时/备份残留", junk, [])

        # D) 已是最新：不再下载、不再重启
        reset_panel_cache(S)
        r = S.do_update_panel()
        rep.check("已最新时不重复安装", r.get("ok") and r.get("uptodate") is True,
                  "uptodate=true", str(r)[:200])
        rep.eq("已最新时不重启内核", clash.restart_calls, 1)

        # E) 更新：上游换包后重新下载并替换，且不重启（/ui 已挂载）
        set_panel("2099.2.0")
        r = S.do_update_panel()
        rep.check("面板更新成功", r.get("ok") is True, "ok=true", str(r)[:200])
        rep.eq("版本已推进", S.panel_version(), "2099.2.0")
        body = open(os.path.join(ui_dir, "index.html"), encoding="utf-8").read()
        rep.check("文件内容已替换", "2099.2.0" in body, "含新版本号", body[:120])
        rep.eq("更新不重启内核（/ui 已挂载）", clash.restart_calls, 1)

        # F) 越界压缩包被拒，原面板保持不变
        keep = open(os.path.join(ui_dir, "index.html"), encoding="utf-8").read()
        evil = build_panel_tgz(os.path.join(data, "evil.tgz"), evil=True)
        gh.panel, gh.panel_tag = evil, "v9999.0.0"
        reset_panel_cache(S)
        r = S.do_update_panel()
        rep.check("越界路径的包被拒", not r.get("ok") and ("越界" in (r.get("message") or "")
                  or "解压" in (r.get("message") or "")), "拒绝并说明原因", str(r)[:200])
        rep.eq("原面板未被破坏", open(os.path.join(ui_dir, "index.html"), encoding="utf-8").read(), keep)
        rep.eq("逃逸文件没被写出", os.path.isfile(os.path.join(data, "escape.txt")), False)
        rep.eq("失败后不重启内核", clash.restart_calls, 1)

        # G) 单一顶层目录的上游布局（dist/）也能剥对
        set_panel("2099.3.0", extra_dir=True)
        r = S.do_update_panel()
        rep.check("单顶层目录包安装成功", r.get("ok") is True, "ok=true", str(r)[:200])
        rep.check("index.html 落在 ui 根下", os.path.isfile(os.path.join(ui_dir, "index.html")))
        rep.check("没有多余的 dist 层", not os.path.isdir(os.path.join(ui_dir, "dist")),
                  "无 ui/dist", str(os.listdir(ui_dir))[:160])
        rep.eq("顶层目录包版本回读", S.panel_version(), "2099.3.0")
        # 单顶层目录布局：内层搬走后外层 tmp 会空着留下，doctor 会报成残留临时文件
        rep.eq("单顶层目录布局无 panel.new 残留",
               [x for x in os.listdir(data) if x.startswith("panel.new")], [])

        # H) 上游没有面板资产：报错且面板保持不变
        gh.panel, gh.panel_tag = None, FAKE_PANEL_TAG
        reset_panel_cache(S)
        r = S.do_update_panel()
        rep.check("release 无面板资产时报错", not r.get("ok"), "ok=false", str(r)[:200])
        rep.eq("失败后面板版本不变", S.panel_version(), "2099.3.0")

        # I) 直连失败 → 走本机代理兜底
        payload = build_panel_tgz(os.path.join(data, "via-proxy.tgz"), version="2099.4.0")
        pport, psrv = start_fake_proxy(payload)
        orig_base = S.GH_BASE
        try:
            gh.panel, gh.panel_tag = payload, "v2099.4.0"
            reset_panel_cache(S)
            # 下载地址换成不可直连的外部域名（.invalid 不解析，也不在 no_proxy 里）：
            # release 查询仍走假服务，只有下载这一步直连失败、由代理兜底拿到包。
            # 用 127.0.0.1:1 会被 urllib 按「本地地址不走代理」静默绕过，测不到这条路。
            S.GH_BASE = "http://mihomo-selftest.invalid:1"
            os.environ["MIHOMO_PANEL_PROXY"] = "http://127.0.0.1:%d" % pport
            r = S.do_update_panel()
            rep.check("直连失败后经代理装上", r.get("ok") is True, "ok=true", str(r)[:220])
            rep.check("消息说明走代理", "代理" in (r.get("message") or ""), "含「代理」",
                      r.get("message", "")[:160])
            rep.eq("代理下载的版本正确", S.panel_version(), "2099.4.0")
        finally:
            S.GH_BASE = orig_base
            os.environ.pop("MIHOMO_PANEL_PROXY", None)
            if orig_proxy:
                os.environ["MIHOMO_PANEL_PROXY"] = orig_proxy
            psrv.shutdown()
            psrv.server_close()

        # J) 体积上限，且失败原因不被兜底通道覆盖
        # 旧实现的坑（1.2.2 CI 实测）：HttpError（上限拒绝）被通用 except 接住后
        # 继续走兜底代理通道，兜底的连接错误覆盖真实原因——用户看到
        # 「下载失败: Connection refused」而不是「超过大小上限」。
        # 开发机上这条路径会被 no_proxy=localhost,127.0.0.1 掩盖（循环地址的下载
        # 目标静默绕过代理，两通道报同样的上限错），所以直接替身兜底 opener、
        # 让它必然「拒连」，在任何平台都真实执行覆盖路径；不碰 no_proxy /
        # http_proxy（清 no_proxy 会让其他请求被系统代理劫走，反而测不准）。
        old_max = S.MAX_PANEL_BYTES
        old_opener = S._proxy_opener
        S.MAX_PANEL_BYTES = 200
        class RefusingOpener(object):
            def open(self, req, timeout=None):
                raise ConnectionRefusedError(111, "Connection refused")
        S._proxy_opener = lambda proxy_url: RefusingOpener()
        try:
            set_panel("2099.5.0")
            r = S.do_update_panel()
            rep.check("超上限的包被拦下且原因不被兜底错误覆盖",
                      not r.get("ok") and "上限" in (r.get("message") or ""),
                      "含「上限」", str(r)[:200])
            rep.eq("超上限后面板版本不变", S.panel_version(), "2099.4.0")
        finally:
            S.MAX_PANEL_BYTES = old_max
            S._proxy_opener = old_opener

        # K) 随包面板：安装即用，不必联网
        seed = os.path.join(S.APP_DIR, "panel-dist")
        os.makedirs(seed, exist_ok=True)
        with open(os.path.join(seed, "index.html"), "w", encoding="utf-8") as f:
            f.write('<!doctype html><script src="config.js" onerror=""></script><title>seeded</title>')
        with open(os.path.join(seed, "sw.js"), "w", encoding="utf-8") as f:
            f.write('t([{url:`./`,revision:`00000000000000000000000000000000`}])')
        with open(os.path.join(seed, "config.js"), "w", encoding="utf-8") as f:
            f.write("window.__METACUBEXD_CONFIG__ = { defaultBackendURL: '', }\n")
        with open(os.path.join(seed, ".panel-version"), "w", encoding="utf-8") as f:
            f.write("2099.9.9\n")
        shutil.rmtree(ui_dir, ignore_errors=True)
        if os.path.isfile(S.UI_VERSION_PATH):
            os.remove(S.UI_VERSION_PATH)
        copied, msg = S.seed_panel_files()
        rep.check("随包面板已装入", copied is True, "copied=true", msg)
        rep.eq("随包版本写入标记", S.panel_version(), "2099.9.9")
        rep.check("装入后面板判定为已安装", S.panel_installed() is True)
        rep.check("随包装入也带上状态页浮钮",
                  S.PANEL_HOME_BEGIN in open(os.path.join(ui_dir, "config.js"),
                                             encoding="utf-8").read(),
                  "config.js 含浮钮段", "")
        idx_html = open(os.path.join(ui_dir, "index.html"), encoding="utf-8").read()
        sw_js = open(os.path.join(ui_dir, "sw.js"), encoding="utf-8").read()
        rep.check("index.html 给 config.js 加版本查询串破缓存",
                  ("config.js?v=" + S._panel_home_tag()) in idx_html,
                  "含 config.js?v=<tag>", idx_html)
        rep.check("sw.js 的 ./ revision 随 index.html 同步更新",
                  "00000000000000000000000000000000" not in sw_js,
                  "revision 已刷新", sw_js)
        shutil.rmtree(seed, ignore_errors=True)

        # L) 订阅刷新必须保留 external-ui（否则面板随更新丢失）
        sub_out = S.transform_subscription("mixed-port: 1\nproxies:\n  - name: z\n")
        rep.check("订阅改写会带上 external-ui", "external-ui: ui" in sub_out,
                  "含 external-ui: ui", sub_out[:200])

        # M) status_payload 暴露面板三态
        d = S.status_payload()
        rep.check("status 含面板三态",
                  all(k in d for k in ("panel_version", "panel_installed", "panel_served", "panel_path")),
                  "含 4 个字段", str(sorted(d))[:200])
        rep.eq("panel_path 为 /ui/", d.get("panel_path"), "/ui/")

        # N) 状态页浮钮注入：幂等 / 端口变更重写不叠加 / 无 config.js 安全跳过
        cfgjs = os.path.join(ui_dir, "config.js")
        c2, m2 = S.ensure_panel_home_button()
        rep.check("浮钮重复注入幂等（不再改动）", c2 is False, "changed=false", m2)
        # 模拟改了状态页端口后重启：旧段端口失效，必须切除重写而不是叠加
        stale = ("window.__METACUBEXD_CONFIG__ = { defaultBackendURL: '', }\n"
                 + S.PANEL_HOME_BEGIN + "\n(function(){var x='http://h:9999/';})();\n"
                 + S.PANEL_HOME_END + "\n")
        with open(cfgjs, "w", encoding="utf-8") as f:
            f.write(stale)
        c3, m3 = S.ensure_panel_home_button()
        body = open(cfgjs, encoding="utf-8").read()
        rep.check("端口变更时重写浮钮段", c3 is True, "changed=true", m3)
        rep.eq("旧端口段被切除（不叠加）", body.count(S.PANEL_HOME_BEGIN), 1)
        rep.check("重写后不含失效端口", "h:9999" not in body, "无旧端口", body[-140:])
        rep.check("重写后保留原配置对象", "__METACUBEXD_CONFIG__" in body,
                  "config 仍在", body[:80])
        # 浮钮外观命门（装机反馈「太复古」后重做）：必须跟随面板 DaisyUI 主题变量，
        # 不得退回写死的半透明灰；有返回图标与 hover 过渡才算现代。
        rep.check("浮钮跟随面板主题变量（非写死灰）",
                  "--color-base-100" in S.PANEL_HOME_JS
                  and "--color-base-200" in S.PANEL_HOME_JS
                  and "--color-base-content" in S.PANEL_HOME_JS
                  and "--color-primary" in S.PANEL_HOME_JS
                  and "rgba(127,127,127" not in S.PANEL_HOME_JS
                  and "color:inherit" not in S.PANEL_HOME_JS,
                  "用 DaisyUI 变量、无写死灰/inherit", "")
        rep.check("浮钮窄屏停靠顶栏且桌面端避开滚动条/边线",
                  'data-place="header"' in S.PANEL_HOME_JS
                  and ".drawer-content > header" in S.PANEL_HOME_JS
                  and "28px" in S.PANEL_HOME_JS
                  and "padding-bottom:68px" in S.PANEL_HOME_JS,
                  "含顶栏停靠与桌面端边距/滚动留白", "")
        rep.check("浮钮带返回图标与 hover 过渡",
                  "<svg" in S.PANEL_HOME_JS and ":hover" in S.PANEL_HOME_JS
                  and "transition:" in S.PANEL_HOME_JS
                  and "←" not in S.PANEL_HOME_JS
                  and "z-index:55" in S.PANEL_HOME_JS,
                  "svg + :hover + transition + 无字符箭头", "")
        rep.check("浮钮支持拖拽移动与右键复位",
                  "bindDrag" in S.PANEL_HOME_JS and "pointerdown" in S.PANEL_HOME_JS
                  and "mh-grip" in S.PANEL_HOME_JS
                  and "dragstart" in S.PANEL_HOME_JS
                  and "mihomo-core-home-pos" in S.PANEL_HOME_JS
                  and "contextmenu" in S.PANEL_HOME_JS,
                  "含拖拽、抓手图标与位置持久化", "")
        # 面板还没装（无 config.js）：安全跳过、不抛异常
        os.remove(cfgjs)
        c4, m4 = S.ensure_panel_home_button()
        rep.check("无 config.js 时安全跳过", c4 is False and "跳过" in m4,
                  "changed=false 且说明", m4)
    finally:
        S.CLASH_API = orig_clash
        reset_panel_cache(S)
        try:
            clash.httpd.shutdown()
            clash.httpd.server_close()
        except Exception:
            pass
        try:
            os.remove(os.path.join(data, "mihomo.pid"))
        except OSError:
            pass


def start_unreachable_api():
    """占住一个端口但不说 mihomo 协议：验证「端口在响 ≠ 内核在线」。"""
    import http.server

    port = free_port()
    holder = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = b"{}"
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_PUT(self):
            self.send_response(501)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    holder["srv"] = srv
    return port, srv


class FakeClash(object):
    """假 mihomo 状态 API：/version、/configs、POST /restart、/ui/。

    /ui/ 只在 mounted 为真时返回页面 —— 模拟内核的 external-ui 路由只在启动时注册、
    PUT /configs 热重载不会补上（这是本方案最关键的一条真实行为）。
    """

    def __init__(self, ui_dir, version="1.19.34"):
        import http.server
        self.port = free_port()
        self.ui_dir = ui_dir
        self.version = version
        self.mounted = False
        self.restart_calls = 0
        self.reload_calls = 0
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def _send(self, body, ctype="application/json", code=200):
                self.send_response(code)
                if body is not None:
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if body is not None and self.command != "HEAD":
                    self.wfile.write(body)

            def _read_body(self):
                try:
                    n = int(self.headers.get("Content-Length", 0) or 0)
                except ValueError:
                    n = 0
                return self.rfile.read(n) if n > 0 else b""

            def _handle_ws(self):
                auth = self.headers.get("Authorization", "")
                resp = (
                    "HTTP/1.1 101 Switching Protocols\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    "Sec-WebSocket-Accept: fake-accept\r\n"
                    "X-WS-Path: %s\r\n"
                    "X-WS-Auth: %s\r\n"
                    "\r\n" % (self.path, auth)
                ).encode("latin-1")
                self.connection.sendall(resp)
                self.close_connection = True
                try:
                    data = self.connection.recv(4096)
                    if data:
                        self.connection.sendall(b"pong-ws:" + data)
                except Exception:
                    pass

            def do_GET(self):
                if (self.headers.get("Upgrade") or "").lower() == "websocket":
                    return self._handle_ws()
                path = self.path.split("?", 1)[0]
                if path.startswith("/version"):
                    return self._send(json.dumps({"version": "v" + outer.version}).encode())
                if path.startswith("/configs"):
                    return self._send(json.dumps({"mode": "rule"}).encode())
                if path.startswith("/proxies"):
                    return self._send(json.dumps({"proxies": {"n1": {}}}).encode())
                if path.startswith("/rules"):
                    return self._send(json.dumps({"rules": [{}, {}]}).encode())
                if path.startswith("/providers/proxies"):
                    return self._send(json.dumps({"providers": {}}).encode())
                if path == "/headers-echo":
                    payload = {
                        "auth": self.headers.get("Authorization", ""),
                        "accept_encoding": self.headers.get("Accept-Encoding", ""),
                        "path": self.path,
                    }
                    return self._send(json.dumps(payload).encode())
                if path == "/ui" or path.startswith("/ui/"):
                    if not outer.mounted:
                        return self._send(b"404 page not found", "text/plain", 404)
                    sub = path[len("/ui"):].lstrip("/")
                    if not sub:
                        sub = "index.html"
                    fp = os.path.abspath(os.path.join(outer.ui_dir, sub))
                    root = os.path.abspath(outer.ui_dir)
                    if not (fp == root or fp.startswith(root + os.sep)) or not os.path.isfile(fp):
                        return self._send(b"404 page not found", "text/plain", 404)
                    ctype = "text/html"
                    if fp.endswith(".js"):
                        ctype = "application/javascript"
                    elif fp.endswith(".css"):
                        ctype = "text/css"
                    return self._send(open(fp, "rb").read(), ctype)
                return self._send(None, code=404)

            def do_HEAD(self):
                self.do_GET()

            def do_POST(self):
                body = self._read_body()
                if self.path.startswith("/restart"):
                    outer.restart_calls += 1
                    outer.mounted = True      # 重启后 external-ui 生效
                    return self._send(json.dumps({"status": "ok"}).encode())
                if self.path == "/configs?force=true":
                    return self._send(json.dumps({"ok": True, "len": len(body)}).encode())
                return self._send(None, code=404)

            def do_PUT(self):
                body = self._read_body()
                path = self.path.split("?", 1)[0]
                if path == "/proxies/GLOBAL":
                    try:
                        d = json.loads(body.decode("utf-8"))
                        if d.get("name") == "HK":
                            return self._send(None, code=204)
                    except Exception:
                        pass
                    return self._send(b"bad proxy body", "text/plain", 400)
                outer.reload_calls += 1
                return self._send(None, code=204)

            def do_PATCH(self):
                _ = self._read_body()
                if self.path.split("?", 1)[0] == "/configs":
                    return self._send(None, code=204)
                return self._send(None, code=404)

            def do_DELETE(self):
                _ = self._read_body()
                if self.path.split("?", 1)[0] == "/connections":
                    return self._send(None, code=204)
                return self._send(None, code=404)

            def log_message(self, *a):
                pass

        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", self.port), H)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *a):
        try:
            self.httpd.shutdown()
            self.httpd.server_close()
        except Exception:
            pass


def start_fake_proxy(payload_path):
    """假 HTTP 代理：任何经它转发的请求都返回 payload_path 的内容。

    用来验证「直连失败 → 走本机代理兜底」这条下载路径。
    """
    import http.server

    port = free_port()

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            raw = open(payload_path, "rb").read()
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return port, srv



# ══════════════════════════════════════════════════════════
def test_engine(rep, tmp):
    print("\n[engine] 订阅 / 规则 / 内核更新 / 任务互斥")
    data = os.path.join(tmp, "engine")
    appdir = os.path.join(tmp, "app")
    os.makedirs(data, exist_ok=True)
    os.makedirs(appdir, exist_ok=True)
    core = os.path.join(appdir, "mihomo")
    write_fake_kernel(core, FAKE_OLD_VER)

    gz = os.path.join(tmp, "fake.gz")
    with gzip.open(gz, "wb") as f:
        f.write((FAKE_KERNEL % FAKE_NEW_VER).encode())

    api_port, api_srv = start_unreachable_api()
    try:
        with FakeServer(gz) as gh:
            S = load_engine(data, core, gh.port, api_port)
            install_fake_subprocess(S)
            sub = "http://127.0.0.1:%d/sub" % gh.port

            def set_sub(url, name="测试机场"):
                S.atomic_write(S.SUBSCRIPTION_PATH, "%s|%s" % (name, url))

            # 1) 端口与 allow-lan 强制（含订阅缺行的情况）
            S.atomic_write(S.CONFIG_PATH, "mixed-port: 7890\n# ORIGINAL\n")
            original = open(S.CONFIG_PATH, encoding="utf-8").read()
            set_sub(sub)
            r = S.do_update_subscription()
            cfg = open(S.CONFIG_PATH, encoding="utf-8").read()
            rep.check("订阅更新成功", r.get("ok"), "ok=true", json.dumps(r, ensure_ascii=False)[:160],
                      r.get("message", ""))
            rep.check("mixed-port 强制到位", "mixed-port: %s" % S.PROXY_PORT in cfg)
            rep.check("allow-lan 强制为 true", "allow-lan: true" in cfg)
            rep.check("external-controller 强制到位",
                      "external-controller: '0.0.0.0:%s'" % S.API_PORT in cfg)
            rep.check("订阅里的 7893 被改写", "mixed-port: 7893" not in cfg)
            rep.check("节点数统计", r.get("nodes") == 2, "2", str(r.get("nodes")))
            rep.eq("无 .new 残留", [x for x in os.listdir(data) if x.endswith(".new")], [])

            # 2) 订阅缺关键行时也要补上（v1.1.5 及以前只改写已存在的行）
            bare = "proxies:\n  - name: z\n    type: ss\n    server: 1.2.3.4\n    port: 1\n" \
                   "    cipher: x\n    password: y\nproxy-groups:\n  - name: g\n    type: select\n"
            out = S.transform_subscription(bare)
            rep.check("缺 allow-lan 时补上", "allow-lan: true" in out)
            rep.check("缺 mixed-port 时补上", ("mixed-port: %s" % S.PROXY_PORT) in out)
            rep.check("缺 external-controller 时补上", "external-controller" in out)

            # 3) 校验闸门：坏配置不得覆盖现有配置
            set_sub("http://127.0.0.1:%d/broken" % gh.port)
            good = open(S.CONFIG_PATH, encoding="utf-8").read()
            r = S.do_update_subscription()
            rep.check("坏配置被校验拦下", not r.get("ok"), "ok=false", json.dumps(r, ensure_ascii=False)[:160])
            rep.check("拦截原因提到校验", "校验" in (r.get("message") or ""), "含「校验」", r.get("message", ""))
            rep.eq("原配置完好无损", open(S.CONFIG_PATH, encoding="utf-8").read(), good)
            rep.eq("无 .new 残留", [x for x in os.listdir(data) if x.endswith(".new")], [])

            # 4) 内容判定
            set_sub("http://127.0.0.1:%d/html" % gh.port)
            r = S.do_update_subscription()
            rep.check("HTML 订阅被拒", not r.get("ok") and "HTML" in (r.get("message") or ""),
                      "拒绝并说明 HTML", r.get("message", ""))
            set_sub("http://127.0.0.1:%d/empty" % gh.port)
            rep.check("空订阅被拒", not S.do_update_subscription().get("ok"))
            set_sub("")
            os.remove(S.SUBSCRIPTION_PATH)
            rep.check("未配置订阅时明确提示",
                      "未配置" in (S.do_update_subscription().get("message") or ""))

            # 5) 自定义规则注入幂等
            set_sub(sub)
            S.atomic_write(S.CUSTOM_RULES_PATH, "DOMAIN-SUFFIX,ai\n")
            S.do_update_subscription()
            c1 = open(S.CONFIG_PATH, encoding="utf-8").read()
            rep.eq("RULE-SET,custom 只有一条", c1.count("RULE-SET,custom"), 1)
            rep.eq("custom provider 只有一份", len(re.findall(r"(?m)^  custom:", c1)), 1)
            S._ensure_provider_in_config()
            S._ensure_provider_in_config()
            c2 = open(S.CONFIG_PATH, encoding="utf-8").read()
            rep.eq("重复注入后配置不变（幂等）", c2, c1)

            # 5b) 注入必须落在合法 YAML 结构里（回归：无 rules: 段时曾产生悬空列表项）
            nocode = ("mixed-port: 7890\nproxies:\n  - name: a\n    type: ss\n"
                      "    server: 1.2.3.4\n    port: 1\n    cipher: x\n    password: y\n")
            out = S.inject_custom_rules(nocode)
            rep.check("无 rules: 段时会新建 rules: 键", "\nrules:\n" in out or out.startswith("rules:"),
                      "含独立 rules: 行", out[out.find("rules:") - 1:][:120] if "rules:" in out else out[:120])
            lines = out.split("\n")
            idx = next((i for i, l in enumerate(lines) if "RULE-SET,custom" in l), None)
            rep.check("列表项有 rules: 作为父键",
                      idx is not None and any(re.match(r"^rules\s*:", l) for l in lines[:idx]),
                      "父键在前", str(lines[max(0, (idx or 1) - 2):idx + 1]))
            # 悬空列表项：缩进列表行的上方最近的顶格行必须是某个列表型顶层键
            LIST_KEYS = ("rules", "proxies", "proxy-groups", "rule-providers", "proxy-providers")
            dangling = []
            owner = None
            for l in lines:
                m = re.match(r"^([A-Za-z_][\w-]*)\s*:", l)
                if m:
                    owner = m.group(1)
                elif l.startswith("  - ") and owner not in LIST_KEYS:
                    dangling.append((owner, l))
            rep.eq("没有悬空的缩进列表项", dangling, [])

            # 5c) provider 路径不能被反斜杠转义破坏（Windows 路径 / 回归）
            prov = out[out.find("rule-providers:"):] if "rule-providers:" in out else ""
            rep.check("path 用单引号标量（反斜杠不转义）",
                      "path: '" in prov and 'path: "' not in prov,
                      "path: '<…>'", prov[:200] if prov else "未找到 rule-providers")
            rep.check("路径原样保留在配置里",
                      S.CUSTOM_RULES_PATH.replace("'", "''") in prov,
                      "含转义后的真实路径", prov[:200])

            # 5d) 已有 rules: 段时插在 MATCH 之前
            withmatch = "rules:\n  - DOMAIN,x.com,n1\n  - MATCH\n"
            out2 = S.inject_custom_rules(withmatch)
            pos_c = out2.find("RULE-SET,custom")
            pos_m = out2.find("- MATCH")
            rep.check("自定义规则排在 MATCH 之前", 0 <= pos_c < pos_m,
                      "custom 在 MATCH 前", "%s / %s" % (pos_c, pos_m))

            # 5e) 顶格 rules 序列（Miaogic 布局）：注入必须跟随兄弟项缩进，
            #     否则同一序列混用缩进 → YAML「did not find expected key」
            flat = ("proxies:\n  - name: a\n    type: ss\n    server: 1.2.3.4\n"
                    "    port: 1\n    cipher: x\n    password: y\n"
                    "rules:\n- RULE-SET,LocalAreaNetwork,直连\n- PROCESS-NAME,WeChat,直连\n"
                    "- DOMAIN-SUFFIX,google.com,a\n")
            out3 = S.inject_custom_rules(flat)
            inj = [l for l in out3.split("\n") if "RULE-SET,custom" in l]
            rep.eq("顶格 rules 只注入一条", len(inj), 1)
            rep.check("注入行与兄弟项同为顶格（不缩进）",
                      bool(inj) and inj[0].startswith("- RULE-SET,custom"),
                      "顶格 - RULE-SET,custom", repr(inj[0]) if inj else "无")
            # 注入后 rules: 块仍完整：原有三条 + custom 一条，且都顶格
            rblock = out3.split("rules:\n", 1)[1].split("\n")
            rlines = [l for l in rblock if l.startswith("- ")]
            rep.eq("顶格 rules 条目数（含注入）", len(rlines), 4)
            rep.check("rules 块没有被打断（custom 在原条目之间）",
                      all(re.match(r"^-(\s|$)", l) for l in rlines), "全部顶格 - 开头",
                      str(rlines)[:120])
            # 缩进式 rules 仍走两空格（回归：不能把老布局改坏）
            rep.check("缩进式 rules 仍用两空格注入",
                      "\n  - RULE-SET,custom" in out2, "含两空格注入行",
                      repr([l for l in out2.split("\n") if "custom" in l][:1]))

            # 5f) 已有 block 式 rule-providers: 时必须把 custom provider 注进块内
            #     （1.2.1 装机实测回归：注入正则漏行尾冒号 → provider 从未落进
            #     真实订阅 → 「rule set [custom] not found」校验失败）
            withrp = ("proxies:\n  - name: a\n    type: ss\n    server: 1.2.3.4\n"
                      "    port: 1\n    cipher: x\n    password: y\n"
                      "rules:\n  - MATCH\n"
                      "rule-providers:\n  Lan:\n    type: http\n    url: 'https://x/l.txt'\n"
                      "    path: ./l.list\n    interval: 86400\n"
                      "proxy-groups:\n  - name: 🐟 漏网之鱼\n    type: select\n    proxies: [a]\n")
            out4 = S.inject_custom_rules(withrp)
            prov4 = out4[out4.find("rule-providers:"):]
            rep.check("已有 rule-providers 块内注入 custom:",
                      re.search(r"(?m)^  custom:\n    type: file", prov4) is not None,
                      "两空格 custom + file 类型", prov4[:160])
            rep.check("自动注入独立自定义规则策略组并引用既有组",
                      ("RULE-SET,custom," + S.CUSTOM_RULE_GROUP) in out4
                      and ("- name: '" + S.CUSTOM_RULE_GROUP + "'") in out4
                      and "🐟 漏网之鱼" in out4.split("proxy-groups:", 1)[1],
                      "含独立策略组与既有组引用", out4[out4.find("proxy-groups:"):][:240])
            # 兼容旧版：历史 RULE-SET,custom,💬 Ai平台 自动迁移到独立组
            legacy_cfg = ("proxies:\n  - name: a\nproxy-groups:\n  - name: 💬 Ai平台\n    type: select\n    proxies: [a]\n"
                          "rules:\n  - RULE-SET,custom,💬 Ai平台\n  - MATCH,DIRECT\n")
            legacy_out = S.inject_custom_rules(legacy_cfg)
            rep.check("旧版 💬 Ai平台 规则自动迁移至独立自定义规则组",
                      ("RULE-SET,custom," + S.CUSTOM_RULE_GROUP) in legacy_out
                      and "RULE-SET,custom,💬 Ai平台" not in legacy_out
                      and ("- name: '" + S.CUSTOM_RULE_GROUP + "'") in legacy_out)
            # 流式 YAML 节点计数（- { name: ... }）不能误报 0 个节点
            flow_yaml = ("proxies:\n"
                         "  - { name: 节点A, type: ss, server: 1.1.1.1, port: 443 }\n"
                         "  - {name: '节点B', type: vmess, server: 2.2.2.2, port: 443}\n"
                         "proxy-groups:\n  - name: Proxy\n    type: select\n    proxies: [节点A, 节点B]\n")
            rep.eq("流式 proxies 节点计数正确", S.count_nodes(flow_yaml), 2)
            rep.check("custom 块带 path 单引号标量",
                      "path: '" in prov4[:400], "含 path: '<…>'", prov4[:200])
            rep.check("既有成员 Lan 未被挤掉", "  Lan:" in prov4, "Lan 仍在", prov4[:120])
            out4b = S.inject_custom_rules(out4)
            rep.eq("重复注入幂等（provider+RULE-SET 都不叠加）", out4b.count("RULE-SET,custom"), 1)
            rep.eq("provider 也不重复", out4b.count("\n  custom:"), 1)
            # 顶格映射式 rule-providers（文本上与「块为空」无法区分）：保守放弃，
            # 绝不留下指向不存在 rule-set 的悬空 RULE-SET
            flatrp = ("rules:\n- MATCH\nrule-providers:\nLan:\n  type: http\n"
                      "  url: 'https://x/l.txt'\n  path: ./l.list\n")
            out5 = S.inject_custom_rules(flatrp)
            rep.eq("顶格映射 rule-providers 时整体跳过注入", out5, flatrp)
            # 无 rule-providers: 段 → 末尾新建整段（老路径回归）
            out6 = S.inject_custom_rules("rules:\n  - MATCH\n")
            rep.check("无 rule-providers 时整段新建",
                      re.search(r"(?m)^rule-providers:\n  custom:\n    type: file", out6) is not None,
                      "末尾新键+custom", out6[out6.find("rule-providers:"):][:100])

            # 6) 规则规范化 / 增删
            rep.eq("裸域名补类型", S.normalize_rule("example.com")[0], "DOMAIN-SUFFIX,example.com")
            rep.eq("小写类型归一", S.normalize_rule("  ip-cidr,1.2.3.0/24,cf ")[0], "IP-CIDR,1.2.3.0/24,cf")
            rep.eq("逗号多余空格归一", S.normalize_rule("DOMAIN-SUFFIX,  a.com ")[0], "DOMAIN-SUFFIX,a.com")
            rep.check("空规则被拒", S.normalize_rule("")[0] is None)
            rep.check("缺少规则体被拒", S.normalize_rule("DOMAIN-SUFFIX,")[0] is None)
            rep.check("非法 CIDR 被拒", S.normalize_rule("IP-CIDR,999.999.1.1/24")[0] is None)
            rep.check("非法正则被拒", S.normalize_rule("DOMAIN-REGEX,[bad")[0] is None)
            rep.check("含换行被拒", S.normalize_rule("a\nb")[0] is None)
            rep.check("超长被拒", S.normalize_rule("d" * 500)[0] is None)
            res, code = S.apply_custom_rules("add", ["example.ai", "example.ai"])
            rep.check("批量添加去重", res.get("ok") and res.get("count") == 2, "count=2", str(res))
            res_set, _ = S.apply_custom_rules("set", ["example.com", "example.com", "example.ai"])
            rep.check("set 覆盖同步去重", res_set.get("ok") and res_set.get("count") == 2 and len(res_set.get("applied") or []) == 2,
                      "count=2", str(res_set))
            res, code = S.apply_custom_rules("remove", ["example.ai"])
            rep.check("删除规则", res.get("ok") and res.get("count") == 1, "count=1", str(res))
            res, code = S.apply_custom_rules("frobnicate", ["x"])
            rep.eq("未知 action 返回 400", code, 400)
            rep.eq("规则文件原子写入无临时残留",
                   [x for x in os.listdir(data) if x.startswith(".")], [])

            # 7) 内核热更新
            S._RELEASE_CACHE.update(ts=0.0, rel=None)
            chk = S.do_core_check()
            rep.check("core_check 发现新版", chk.get("ok") and not chk.get("uptodate")
                      and chk.get("latest") == FAKE_NEW_VER, "latest=%s" % FAKE_NEW_VER, str(chk)[:160])
            r = S.do_update_core()
            rep.check("内核热更新成功", r.get("ok"), "ok=true", json.dumps(r, ensure_ascii=False)[:200])
            rep.eq("二进制已换成新版", S.core_version(), FAKE_NEW_VER)
            rep.eq("无 .bak / .gz 残留",
                   [x for x in os.listdir(data) + os.listdir(appdir)
                    if x.endswith((".bak", ".gz", ".new", ".part"))], [])

            # 8) 已是最新时不重复下载
            S._RELEASE_CACHE.update(ts=0.0, rel=None)
            chk = S.do_core_check()
            rep.check("已是最新", chk.get("uptodate") is True, "uptodate=true", str(chk)[:160])

            # 8b) 本地版本高于上游：不误报、热更新不降级
            write_fake_kernel(core, "10.0.0")
            S._RELEASE_CACHE.update(ts=0.0, rel=None)
            chk = S.do_core_check()
            rep.check("本地高于上游无需更新",
                      chk.get("uptodate") is True and chk.get("ahead") is True
                      and "高于上游" in (chk.get("message") or ""),
                      "uptodate=true ahead=true", str(chk)[:160])
            r = S.do_update_core()
            rep.check("高于上游时热更新跳过下载",
                      r.get("ok") and r.get("uptodate") is True, "ok=true", str(r)[:160])
            rep.eq("内核未被降级", S.core_version(), "10.0.0")

            # 9) 下载被截断 → 保留原内核
            write_fake_kernel(core, FAKE_OLD_VER)
            gh.mode = "truncated"
            S._RELEASE_CACHE.update(ts=0.0, rel=None)
            r = S.do_update_core()
            rep.check("截断下载被拒", not r.get("ok"), "ok=false", str(r)[:160])
            rep.eq("原内核保持不变", S.core_version(), FAKE_OLD_VER)
            gh.mode = "ok"

            # 10) 下载内容不是内核 → 保留原内核
            gh.mode = "badbin"
            S._RELEASE_CACHE.update(ts=0.0, rel=None)
            r = S.do_update_core()
            rep.check("非内核内容被拒", not r.get("ok"), "ok=false", str(r)[:160])
            rep.eq("原内核仍然可用", S.core_version(), FAKE_OLD_VER)
            gh.mode = "ok"

            # 11) GitHub 异常
            for mode, want in (("ratelimit", "限流"), ("notjson", "JSON")):
                gh.mode = mode
                S._RELEASE_CACHE.update(ts=0.0, rel=None)
                r = S.do_core_check()
                rep.check("GitHub %s 时给出可读原因" % mode,
                          not r.get("ok") and want in (r.get("message") or ""),
                          "含「%s」" % want, r.get("message", ""))
            gh.mode = "ok"
            S._RELEASE_CACHE.update(ts=0.0, rel=None)

            # 12) 体积上限
            old = S.MAX_SUB_BYTES
            S.MAX_SUB_BYTES = 200
            set_sub("http://127.0.0.1:%d/huge" % gh.port)
            r = S.do_update_subscription()
            rep.check("超大订阅被上限拦住", not r.get("ok") and "上限" in (r.get("message") or ""),
                      "含「上限」", r.get("message", ""))
            S.MAX_SUB_BYTES = old

            # 13) 内置面板：external-ui 注入 + 下载/解压/替换 + 版本回读
            panel_tests(rep, S, gh, data)

            # 14) 任务互斥 + 脏状态回收
            t = S.TASKS["panel"]
            rep.check("首次占用任务", t.try_start() is True)
            rep.check("重复占用被拒", t.try_start() is False)
            t.finish(True, "x", {})
            t._running = True
            t.started_at = 0
            rep.check("超时脏状态自动回收", t.try_start() is True)
            t.finish(True, "x", {})

            # 15) status_payload 字段完整
            d = S.status_payload()
            need = ["ok", "app_version", "version", "mode", "proxies", "rules", "subscriptions",
                    "subscription_configured", "subscription_name", "sub_proxies", "panel_version",
                    "custom_rules", "core_binary", "arch", "data_dir", "proxy_port", "api_port",
                    "status_port", "tasks", "auth"]
            rep.eq("status 字段齐全", [k for k in need if k not in d], [])
            rep.check("端口来自环境变量而非硬编码",
                      d["api_port"] == int(S.API_PORT) and d["proxy_port"] == int(S.PROXY_PORT))
            rep.check("内核二进制被识别", d["core_binary"] == core, core, str(d["core_binary"]))

            # 16) 架构映射
            orig = platform.machine
            cases = {"x86_64": ["amd64"], "aarch64": ["arm64"], "armv7l": ["armv7", "armv6"],
                     "armv6l": ["armv6", "armv5"], "i686": ["386"], "riscv64": ["riscv64"]}
            bad = {}
            for m, want in cases.items():
                platform.machine = lambda m=m: m
                got = S.core_arch_candidates()
                if got != want:
                    bad[m] = got
            platform.machine = orig
            rep.eq("架构候选正确", bad, {})
    finally:
        api_srv.shutdown()
        api_srv.server_close()


def test_http(rep, tmp):
    print("\n[http] 状态页与接口")
    data = os.path.join(tmp, "http")
    appdir = os.path.join(tmp, "app2")
    os.makedirs(data, exist_ok=True)
    os.makedirs(appdir, exist_ok=True)
    core = os.path.join(appdir, "mihomo")
    write_fake_kernel(core, FAKE_OLD_VER)
    gz = os.path.join(tmp, "fake2.gz")
    with gzip.open(gz, "wb") as f:
        f.write((FAKE_KERNEL % FAKE_NEW_VER).encode())

    api_port, api_srv = start_unreachable_api()
    port = free_port()
    key = "test-secret"
    env = dict(os.environ, MIHOMO_DATA_DIR=data, MIHOMO_STATUS_PORT=str(port),
               MIHOMO_CLASH_API="http://127.0.0.1:%d" % api_port,
               MIHOMO_STATUS_KEY=key, MIHOMO_LAN_IP="198.51.100.7",
               PYTHONIOENCODING="utf-8")
    srv = subprocess.Popen([sys.executable, "-I", os.path.join(APP, "status_server.py")], env=env)
    time.sleep(1.5)

    def req(path, method="GET", payload=None, key_hdr=None, raw=None):
        body = raw if raw is not None else (json.dumps(payload).encode() if payload is not None else None)
        hdr = {"Content-Type": "application/json"} if body else {}
        if key_hdr:
            hdr["X-Api-Key"] = key_hdr
        r = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), data=body,
                                   headers=hdr, method=method)
        try:
            with urllib.request.urlopen(r, timeout=60) as resp:
                txt = resp.read().decode("utf-8", "replace")
                code = resp.status
        except urllib.error.HTTPError as e:
            code, txt = e.code, e.read().decode("utf-8", "replace")
        try:
            return code, json.loads(txt)
        except Exception:
            return code, {"__raw__": txt}

    try:
        # 页面无原生弹窗
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
        c.request("GET", "/")
        r = c.getresponse()
        page = r.read().decode("utf-8")
        root_status = r.status
        c.close()
        # 桌面图标进面板后，面板浮钮指回 :9092/ —— 所以「/」必须就是状态页本身。
        # 若哪天把「/」改成 302 进面板，浮钮就会形成 面板→/→面板 的死循环
        # （v1.2.3 定为「面板即主页」时的命门，钉成断言）。
        rep.eq("根路径「/」直接给状态页（不跳面板，浮钮才不死循环）", root_status, 200)
        src = open(os.path.join(APP, "status_server.py"), encoding="utf-8").read()
        home_line = [l for l in src.splitlines() if "var HOME = 'http://" in l]
        # 端口后面必须紧跟根路径：写成 /ui/ 就会 面板→/ui/→面板 死循环
        rep.check("浮钮目标是状态页根路径「/」（端口后不带 /ui）",
                  len(home_line) == 1
                  and re.search(r"var HOME = .*:%d/';\s*$", home_line[0]) is not None
                  and "/ui" not in home_line[0],
                  "…':%d/';", home_line[0].strip() if home_line else "未找到")
        rep.check("浮钮同源反代分支指向当前源根路径",
                  "__MIHOMO_STATUS_PROXY__" in src
                  and "location.origin" in src
                  and "hp.indexOf('/ui')" in src,
                  "含 __MIHOMO_STATUS_PROXY__ 与 location.origin 根路径跳转", "")
        native = re.findall(r"(?<![\w.$])(?:window\.)?(?:confirm|alert|prompt)\s*\(", page)
        rep.eq("页面不含原生 confirm/alert/prompt", native, [])
        rep.check("页面含自定义模态框", "var Modal" in page and 'id="mask"' in page)
        rep.check("模态框带无障碍属性", 'role="dialog"' in page and 'aria-modal="true"' in page)
        rep.eq("无未替换占位符", re.findall(r"@@[A-Z_]+@@", page), [])
        rep.check("任务进行中禁止关闭", "dismissible: false" in page)
        rep.check("Esc / 回车键盘支持", "Escape" in page and "Enter" in page)

        # 面板统一网关：入口是打开 /ui，红字直接给面板名（装机反馈：不要「打开控制面板」泛指）
        rep.check("页面有 MetaCubeXD 文字链接（高亮，非大按钮）",
                  "openPanel(event)" in page and ">MetaCubeXD</a>" in page
                  and 'id="openPanel"' not in page and "打开控制面板" not in page)
        rep.check("面板入口在当前窗口打开（fnOS 容器里不多开一份）",
                  "function openPanel(){" in page
                  and "location.href = PANEL_URL;" in page
                  and "window.open" not in page,
                  "location.href=PANEL_URL，无 window.open", "")
        rep.check("面板地址指向同源 /ui/（不跨端口硬编码 http://...:9090）",
                  "/ui/" in page and "ORIGIN + BASE_PATH + PANEL_PATH" in page
                  and "'http://' + PANEL_HOST" not in page,
                  "含 ORIGIN + BASE_PATH + PANEL_PATH 且无 http://9090 跳转", "")
        rep.eq("页面不再引用独立面板应用",
               re.findall(r"metacubexd-fnos|9091", page), [])
        rep.check("页面不再要求手填 API 地址", "填 API 地址" not in page and "copyApi" not in page)
        code, d = req("/api/status")
        rep.check("status 暴露面板三态",
                  all(k in d for k in ("panel_version", "panel_installed", "panel_served")),
                  "含 3 个字段", str(sorted(d))[:200])
        rep.eq("panel_path 为 /ui/", d.get("panel_path"), "/ui/")
        code, d = req("/api/panel_check")
        rep.check("panel_check 可访问", code == 200 and "latest" in d, "200 + latest", str(d)[:160])
        code, d = req("/api/panel_version")
        rep.check("panel_version 未安装时说明清楚",
                  code == 200 and d.get("ok") is False and "未安装" in (d.get("message") or ""),
                  "ok=false + 未安装", str(d)[:160])

        # 鉴权
        rep.eq("无密钥的写操作 401", req("/api/update_subscription", "POST")[0], 401)
        rep.eq("错密钥 401", req("/api/update_subscription", "POST", key_hdr="nope")[0], 401)
        rep.eq("对密钥放行 200", req("/api/update_subscription", "POST", key_hdr=key)[0], 200)
        rep.eq("读接口免密钥", req("/api/status")[0], 200)
        rep.eq("DELETE 也需密钥", req("/api/custom_rules?rule=x.ai", "DELETE")[0], 401)

        # 请求体健壮性
        rep.eq("坏 JSON 400", req("/api/custom_rules", "POST", raw=b"{oops", key_hdr=key)[0], 400)
        rep.eq("数组 body 400", req("/api/custom_rules", "POST", raw=b"[1,2]", key_hdr=key)[0], 400)
        rep.eq("超大 body 400", req("/api/custom_rules", "POST", raw=b'{"rule":"' + b"d" * 70000 + b'"}',
                                   key_hdr=key)[0], 400)
        rep.eq("未知路径 404", req("/api/nope", "POST", key_hdr=key)[0], 404)
        rep.eq("未知任务 404", req("/api/task_status?name=bogus")[0], 404)
        rep.eq("非法 tail 容错", req("/api/logs?tail=abc")[0], 200)

        # 业务失败仍是 200 + ok:false（便于 curl -f 区分「请求是否被受理」）
        code, d = req("/api/update_subscription", "POST", key_hdr=key)
        rep.check("业务失败仍返回 200 且 ok=false", code == 200 and d.get("ok") is False,
                  "200 + ok=false", "%s %s" % (code, str(d)[:120]))

        # GET 兼容 + 弃用提示
        code, d = req("/api/update_subscription", key_hdr=key)
        rep.check("旧 GET 仍可用", code == 200, "200", str(code))
        rep.check("GET 带 deprecated 提示", "deprecated" in d, "含 deprecated", str(d)[:120])

        # 桌面图标入口 :9092/ui/ —— 内核已挂载时同源反代面板与 /_api，未挂载时回状态页并提示
        code, d = req("/ui/")
        raw = d.get("__raw__", "") if isinstance(d, dict) else ""
        rep.check("/ui/ 未挂载时回落到状态页并给提示",
                  code == 200 and "panel_not_ready" not in raw and "面板还没挂载" in raw,
                  "200 + 含「面板还没挂载」", str(raw)[:120])
        rep.check("提示里给出修复路径", "面板版本" in raw, "含「面板版本」", str(raw)[:120])
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
        c.request("GET", "/ui")          # 不带斜杠也要能进
        r = c.getresponse(); r.read()
        rep.eq("/ui（无斜杠）未挂载时同样返回页面", r.status, 200)
        c.close()

        # 内核已挂载面板时，/ui/* 与 /_api/* 走状态页同源反代（兼容外网 HTTPS / FN Connect）
        served_ui = os.path.join(data, "ui-served")
        os.makedirs(os.path.join(served_ui, "_nuxt"), exist_ok=True)
        with open(os.path.join(served_ui, "index.html"), "w", encoding="utf-8") as f:
            f.write('<!doctype html><script src="config.js"></script><title>panel</title>')
        with open(os.path.join(served_ui, "config.js"), "w", encoding="utf-8") as f:
            f.write("window.__METACUBEXD_CONFIG__ = {\n  defaultBackendURL: '',\n}\n")
        with open(os.path.join(served_ui, "_nuxt", "entry.js"), "w", encoding="utf-8") as f:
            f.write("console.log('panel-entry');")
        served_clash = FakeClash(served_ui)
        served_clash.thread.start()
        served_clash.mounted = True
        port2 = free_port()
        env2 = dict(env, MIHOMO_STATUS_PORT=str(port2),
                    MIHOMO_CLASH_API="http://127.0.0.1:%d" % served_clash.port)
        srv2 = subprocess.Popen([sys.executable, "-I", os.path.join(APP, "status_server.py")],
                                env=env2, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(40):
                try:
                    urllib.request.urlopen("http://127.0.0.1:%d/api/health" % port2,
                                           timeout=2).read()
                    break
                except Exception:
                    time.sleep(0.3)

            def req2(method, p, body=None, headers=None):
                r = urllib.request.Request("http://127.0.0.1:%d%s" % (port2, p),
                                           data=body, headers=headers or {}, method=method)
                try:
                    with urllib.request.urlopen(r, timeout=10) as resp:
                        return resp.status, resp.read(), dict(resp.getheaders())
                except urllib.error.HTTPError as e:
                    return e.code, e.read(), dict(e.headers)

            # /ui（无斜杠）→ 302 到相对 ui/（保留 query）
            c = http.client.HTTPConnection("127.0.0.1", port2, timeout=15)
            c.request("GET", "/ui?utm_v=abcd1234", headers={"Host": "proxy.example.com"})
            r = c.getresponse(); r.read()
            rep.eq("已挂载时 /ui 返回 302", r.status, 302)
            rep.eq("/ui 跳转到相对 ui/（保留 query）", r.getheader("Location") or "", "ui/?utm_v=abcd1234")
            c.close()

            # /ui/ 同源反代面板首页（不再 302 到 :9090）
            code, body, hdrs = req2("GET", "/ui/?utm_v=abcd1234",
                                    headers={"Host": "proxy.example.com"})
            rep.eq("已挂载时 /ui/ 返回 200", code, 200)
            rep.check("/ui/ 返回内核面板 HTML", b"<title>panel</title>" in body,
                      "含 panel 标题", body[:120])
            rep.check("/ui/ 禁止缓存", "no-store" in (hdrs.get("Cache-Control") or "").lower(),
                      "Cache-Control: no-store", str(hdrs.get("Cache-Control")))

            # /ui/config.js 动态注入同源 /_api 并保留状态页浮钮
            code, body, hdrs = req2("GET", "/ui/config.js")
            cfg_txt = body.decode("utf-8", "replace")
            rep.eq("GET /ui/config.js 200", code, 200)
            rep.check("/ui/config.js 带代理标记与浮钮",
                      "window.__MIHOMO_STATUS_PROXY__ = true;" in cfg_txt
                      and "__METACUBEXD_CONFIG__" in cfg_txt
                      and "mihomo-core:home-link begin" in cfg_txt,
                      "含代理标记 + config + 浮钮", cfg_txt[:200])
            rep.check("/ui/config.js 注入同源 /_api 与 HTTPS 回退",
                      "'/_api'" in cfg_txt and "protocol === 'https:'" in cfg_txt,
                      "含 '/_api' 与 HTTPS 判断", cfg_txt[-260:])

            # /ui/_nuxt/entry.js 静态资源与 SPA 回落 / 404
            code, body, hdrs = req2("GET", "/ui/_nuxt/entry.js")
            rep.eq("GET /ui/_nuxt/entry.js 200", code, 200)
            rep.check("透传 JS content-type",
                      "javascript" in (hdrs.get("Content-Type") or "").lower(),
                      "javascript", str(hdrs.get("Content-Type")))
            code, body, _ = req2("GET", "/ui/proxies")
            rep.eq("SPA 无扩展名路由回落 200", code, 200)
            rep.check("SPA 回落返回 index.html", b"<title>panel</title>" in body,
                      "含 panel 标题", body[:80])
            code, _b, _ = req2("GET", "/ui/missing.js")
            rep.eq("带扩展名缺失资源返回 404", code, 404)

            # 越界路径拒绝（/ui 与 /_api）
            for bad_p in ("/ui/../secret", "/ui/%2e%2e/secret",
                          "/_api/../secret", "/_api/%2e%2e/secret", "/_api/a\\b"):
                code, _b, _ = req2("GET", bad_p)
                rep.eq("拒绝越界路径 %s" % bad_p, code, 400)

            # /_api/* 同源 HTTP 反代（GET/PUT/PATCH/DELETE/POST、204、头与 query 透传）
            code, body, _ = req2("GET", "/_api/version")
            rep.eq("GET /_api/version 200", code, 200)
            rep.check("返回 Mihomo 版本 JSON", b"1.19.34" in body, "含 1.19.34", body[:80])

            code, body, _ = req2("GET", "/_api/headers-echo?foo=bar",
                                 headers={"Authorization": "Bearer secret-1",
                                          "Accept-Encoding": "gzip"})
            rep.eq("GET /_api/headers-echo 200", code, 200)
            echo = json.loads(body.decode("utf-8"))
            rep.eq("透传 Authorization 头", echo.get("auth"), "Bearer secret-1")
            rep.eq("透传 query 参数", echo.get("path"), "/headers-echo?foo=bar")
            rep.eq("强制 identity 防 gzip 错配", echo.get("accept_encoding"), "identity")

            code, body, _ = req2("PUT", "/_api/proxies/GLOBAL",
                                 body=json.dumps({"name": "HK"}).encode(),
                                 headers={"Content-Type": "application/json"})
            rep.eq("PUT /_api/proxies/GLOBAL 返回 204", code, 204)
            rep.eq("204 响应体为空", body, b"")

            code, _b, _ = req2("PATCH", "/_api/configs", body=b'{"mode":"rule"}',
                               headers={"Content-Type": "application/json"})
            rep.eq("PATCH /_api/configs 返回 204", code, 204)

            code, _b, _ = req2("DELETE", "/_api/connections")
            rep.eq("DELETE /_api/connections 返回 204", code, 204)

            code, body, _ = req2("POST", "/_api/configs?force=true", body=b'{"x":1}')
            rep.eq("POST /_api/configs?force=true 返回 200", code, 200)
            rep.check("POST 请求体与 query 透传", json.loads(body.decode()).get("len") == 7,
                      "len=7", body[:80])

            code, _b, _ = req2("PUT", "/other", body=b"x")
            rep.eq("非 /_api/ PUT 返回 405", code, 405)

            # /_api/* WebSocket Upgrade 101 + 双向数据透传
            ws_sock = socket.create_connection(("127.0.0.1", port2), timeout=5)
            try:
                ws_req = (
                    "GET /_api/traffic?token=abc HTTP/1.1\r\n"
                    "Host: 127.0.0.1:%d\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n"
                    "Sec-WebSocket-Version: 13\r\n"
                    "Authorization: Bearer ws-sec\r\n"
                    "\r\n" % port2
                ).encode("latin-1")
                ws_sock.sendall(ws_req)
                hs = b""
                while b"\r\n\r\n" not in hs:
                    chunk = ws_sock.recv(4096)
                    if not chunk:
                        break
                    hs += chunk
                rep.check("WebSocket 握手透传返回 101", hs.startswith(b"HTTP/1.1 101"),
                          "HTTP/1.1 101", hs[:80])
                rep.check("WS 路径与鉴权头透传",
                          b"X-WS-Path: /traffic?token=abc" in hs
                          and b"X-WS-Auth: Bearer ws-sec" in hs,
                          "含 /traffic?token=abc 与 ws-sec", hs[:200])
                ws_sock.sendall(b"hello-ws")
                ws_echo = ws_sock.recv(4096)
                rep.eq("WebSocket 双向数据透传", ws_echo, b"pong-ws:hello-ws")
            finally:
                ws_sock.close()

            # 上游停掉后：/_api/* 返回 502 JSON，/ui/ 友好回落状态页，自身仍存活
            served_clash.httpd.shutdown()
            served_clash.httpd.server_close()
            code_api_down, body_api_down, _ = req2("GET", "/_api/version")
            rep.eq("API 上游不可达返回 502", code_api_down, 502)
            rep.check("API 502 返回 JSON ok=false",
                      b'"ok": false' in body_api_down.lower(),
                      "ok=false", body_api_down[:120])
            code_ui_down, body_ui_down, _ = req2("GET", "/ui/")
            rep.eq("上游不可达时 /ui/ 友好回落 200 状态页", code_ui_down, 200)
            rep.check("/ui/ 回落页含提示", "面板还没挂载" in body_ui_down.decode("utf-8", "replace"),
                      "含「面板还没挂载」", body_ui_down[:120])
            code_ping, _b, _ = req2("GET", "/api/health")
            rep.eq("上游挂了状态页仍存活", code_ping, 200)
        finally:
            srv2.terminate()
            try:
                srv2.wait(timeout=8)
            except Exception:
                srv2.kill()
            try:
                served_clash.httpd.shutdown()
                served_clash.httpd.server_close()
            except Exception:
                pass

        # keep-alive：请求体必须读完
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
        c.request("POST", "/api/custom_rules", body=json.dumps({"rule": "ka.ai"}).encode(),
                  headers={"Content-Type": "application/json", "X-Api-Key": key})
        r1 = c.getresponse(); r1.read()
        c.request("GET", "/api/health")
        r2 = c.getresponse(); r2.read()
        c.request("GET", "/")
        r3 = c.getresponse(); r3.read()
        c.close()
        rep.eq("keep-alive 连续三个请求", (r1.status, r2.status, r3.status), (200, 200, 200))

        # 进度接口
        code, d = req("/api/task_status?name=subscription", key_hdr=key)
        rep.check("task_status 结构完整",
                  all(k in d for k in ("name", "state", "steps", "step", "detail", "ok", "message")),
                  "含 7 个字段", str(d)[:160])

        # 规则接口批量
        code, d = req("/api/custom_rules", "POST", {"action": "set", "rules": ["a.ai", "b.ai"]}, key_hdr=key)
        rep.check("set 批量覆盖", code == 200 and d.get("count") == 2, "count=2", str(d)[:160])
        code, d = req("/api/custom_rules", "POST", {"action": "add", "rules": ["a.ai"]}, key_hdr=key)
        rep.check("重复添加不增加条数", d.get("count") == 2 and not d.get("applied"), "count=2 applied=[]", str(d)[:160])
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=8)
        except Exception:
            srv.kill()
        api_srv.shutdown()
        api_srv.server_close()


def test_cli(rep, tmp):
    print("\n[cli] mihomoctl")
    data = os.path.join(tmp, "cli")
    appdir = os.path.join(tmp, "app3")
    os.makedirs(data, exist_ok=True)
    os.makedirs(appdir, exist_ok=True)
    core = os.path.join(appdir, "mihomo")
    write_fake_kernel(core, FAKE_OLD_VER)
    gz = os.path.join(tmp, "fake3.gz")
    with gzip.open(gz, "wb") as f:
        f.write((FAKE_KERNEL % FAKE_NEW_VER).encode())

    api_port, api_srv = start_unreachable_api()
    port = free_port()
    env = dict(os.environ, MIHOMO_DATA_DIR=data, MIHOMO_STATUS_PORT=str(port),
               MIHOMO_CLASH_API="http://127.0.0.1:%d" % api_port,
               MIHOMO_PROXY_PORT="7890", MIHOMO_API_PORT="9090",
               PYTHONIOENCODING="utf-8")
    CLI = os.path.join(APP, "mihomoctl")

    def run(args, extra_env=None, stdin=None):
        e = dict(env, **(extra_env or {}))
        e.pop("MIHOMO_STATUS_KEY", None)
        cp = subprocess.run([sys.executable, "-I", CLI] + args, capture_output=True,
                            input=stdin, env=e, timeout=300)
        out = ((cp.stdout or b"") + (cp.stderr or b"")).decode("utf-8", "replace")
        return cp.returncode, out

    srv = subprocess.Popen([sys.executable, "-I", os.path.join(APP, "status_server.py")], env=env)
    time.sleep(1.5)
    try:
        panel_gz = build_panel_tgz(os.path.join(tmp, "panel-cli.tgz"))
        with FakeServer(gz, panel_gz) as gh:
            # 本地模式：把引擎指向假 GitHub / 假内核
            local = ["--data-dir", data]

            def local_run(args, stdin=None):
                """本地模式跑不动假内核（Windows），改用带假地址的环境变量。"""
                e = dict(MIHOMO_GITHUB_API="http://127.0.0.1:%d" % gh.port,
                         MIHOMO_GITHUB_BASE="http://127.0.0.1:%d" % gh.port,
                         MIHOMO_PANEL_DIST=os.path.join(appdir, "panel-dist"))
                return run(local + args, e, stdin=stdin)

            rc, out = local_run(["version", "--json"])
            rep.eq("version 退出码 0", rc, 0)
            try:
                d = json.loads(out)
                rep.check("version 报告本地模式", d.get("engine") == "local", "engine=local", str(d)[:120])
            except Exception:
                rep.fail("version --json 可解析", "合法 JSON", out[:160])

            rc, out = local_run(["sub", "set", "http://127.0.0.1:%d/sub" % gh.port, "CLI 机场"])
            rep.eq("sub set 成功", rc, 0)
            rep.check("订阅文件已写入", os.path.isfile(os.path.join(data, "subscription_url")))
            rc, out = local_run(["sub", "show"])
            rep.check("sub show 显示名称", "CLI 机场" in out, "含名称", out[:160])
            rc, out = local_run(["sub", "set", "ftp://bad"])
            rep.eq("非法链接被拒（用法错误 2）", rc, 2)

            rc, out = local_run(["sub", "update"])
            rep.check("本地 sub update 成功", rc == 0, "exit 0", out[:220])
            cfg = open(os.path.join(data, "config.yaml"), encoding="utf-8").read()
            rep.check("配置已落盘并改写端口", "mixed-port: 7890" in cfg and "allow-lan: true" in cfg,
                      "含强制端口", cfg[:160])

            rc, out = local_run(["config", "test"])
            rep.eq("config test 通过", rc, 0)
            rc, out = local_run(["config", "show"])
            rep.eq("config show 正常", rc, 0)
            rep.check("config show 列出端口", "mixed-port" in out, "含 mixed-port", out[:160])

            rc, out = local_run(["rules", "add", "cli-a.ai", "cli-b.ai"])
            rep.eq("rules add 成功", rc, 0)
            rc, out = local_run(["rules", "list", "--json"])
            try:
                d = json.loads(out)
                rep.eq("rules list 两条", len(d.get("rules") or []), 2)
            except Exception:
                rep.fail("rules list --json 可解析", "合法 JSON", out[:160])
            rc, out = local_run(["rules", "del", "cli-a.ai"])
            rep.eq("rules del 成功", rc, 0)
            rc, out = local_run(["rules", "file", "-"], stdin=b"from-stdin.ai\n# c\n")
            rep.eq("rules file 从 stdin 覆盖", rc, 0)
            rep.check("stdin 规则已生效",
                      "from-stdin.ai" in open(os.path.join(data, "custom-rules.txt"), encoding="utf-8").read())

            rc, out = local_run(["core", "check"])
            rep.eq("core check 成功", rc, 0)
            rep.check("core check 显示上游版本", FAKE_NEW_VER in out, "含 %s" % FAKE_NEW_VER, out[:200])
            rc, out = local_run(["core", "update"])
            rep.eq("core update 无 --yes 时退出码 4", rc, 4)
            rep.check("提示需要 --yes", "--yes" in out, "含 --yes", out[:160])

            # 面板：内置在数据目录 ui/，版本读 ui.version
            os.makedirs(os.path.join(data, "ui"), exist_ok=True)
            with open(os.path.join(data, "ui", "index.html"), "w", encoding="utf-8") as f:
                f.write("<!doctype html><title>panel</title>")
            with open(os.path.join(data, "ui.version"), "w", encoding="utf-8") as f:
                f.write("2099.1.1\n")
            rc, out = local_run(["panel", "version", "--json"])
            try:
                d = json.loads(out)
                rep.check("panel version 报告已安装与版本",
                          d.get("installed") is True and d.get("version") == "2099.1.1",
                          "installed=true version=2099.1.1", out[:160])
            except Exception:
                rep.fail("panel version --json 可解析", "合法 JSON", out[:160])
            rc, out = local_run(["panel", "check"])
            rep.check("panel check 显示上游版本", rc == 0 and FAKE_PANEL_VER in out,
                      "含 %s" % FAKE_PANEL_VER, out[:200])
            rc, out = local_run(["panel", "update"])
            rep.eq("panel update 需 --yes", rc, 4)

            # panel prepare：cmd/main 在内核启动前调用它装配面板
            seed_dir = os.path.join(appdir, "panel-dist")
            os.makedirs(os.path.join(seed_dir, "_nuxt"), exist_ok=True)
            with open(os.path.join(seed_dir, "index.html"), "w", encoding="utf-8") as f:
                f.write("<!doctype html><title>seed</title>")
            with open(os.path.join(seed_dir, ".panel-version"), "w", encoding="utf-8") as f:
                f.write("2099.7.7\n")
            shutil.rmtree(os.path.join(data, "ui"), ignore_errors=True)
            for junk in (os.path.join(data, "ui.version"),):
                if os.path.isfile(junk):
                    os.remove(junk)
            rc, out = local_run(["panel", "prepare"])
            rep.check("panel prepare 成功", rc == 0, "exit 0", out[:220])
            rep.check("prepare 装入随包面板",
                      os.path.isfile(os.path.join(data, "ui", "index.html")),
                      "ui/index.html 存在", str(os.listdir(data))[:200])
            rep.eq("prepare 写入版本标记",
                   open(os.path.join(data, "ui.version"), encoding="utf-8").read().strip(), "2099.7.7")
            cfg_text = open(os.path.join(data, "config.yaml"), encoding="utf-8").read() \
                if os.path.isfile(os.path.join(data, "config.yaml")) else ""
            rep.check("prepare 给配置补上 external-ui",
                      not cfg_text or "external-ui: ui" in cfg_text,
                      "含 external-ui: ui", cfg_text[:200])
            rc, out = local_run(["panel", "prepare", "--json"])
            rep.eq("prepare 幂等（重复执行仍 0）", rc, 0)

            rc, out = local_run(["logs", "10"])
            rep.eq("logs 正常", rc, 0)
            rc, out = local_run(["logs", "10", "--grep", "zzz-nothing-matches"])
            rep.eq("logs --grep 无匹配仍为 0", rc, 0)

            rc, out = local_run(["doctor", "--json"])
            try:
                d = json.loads(out)
                rep.check("doctor --json 结构完整",
                          "findings" in d and all(k in d["findings"][0] for k in ("level", "item", "detail")),
                          "findings[].level/item/detail", str(d)[:200])
            except Exception:
                rep.fail("doctor --json 可解析", "合法 JSON", out[:200])

            rc, out = local_run(["status", "--json"])
            try:
                d = json.loads(out)
                rep.check("status --json 含端口与任务", "api_port" in d and "tasks" in d,
                          "含 api_port/tasks", str(d)[:160])
            except Exception:
                rep.fail("status --json 可解析", "合法 JSON", out[:160])

            rc, out = local_run(["sub", "clear"])
            rep.eq("sub clear 成功", rc, 0)
            rep.check("订阅文件已删除", not os.path.isfile(os.path.join(data, "subscription_url")))

            # 远程模式
            remote = ["--remote", "http://127.0.0.1:%d" % port]
            rc, out = run(remote + ["status"])
            rep.check("远程 status 可达", rc in (0, 3), "0 或 3", "%s %s" % (rc, out[:160]))
            rc, out = run(remote + ["rules", "add", "remote.ai"])
            rep.eq("远程 rules add 成功", rc, 0)
            rc, out = run(remote + ["sub", "set", "http://x/y"])
            rep.eq("远程模式拒绝写订阅（用法错误 2）", rc, 2)

            # 连不上的地址 → 退出码 3 且给出下一步
            rc, out = run(["--remote", "http://127.0.0.1:1", "status"])
            rep.eq("不可达时退出码 3", rc, 3)
            rep.check("不可达时给出建议", "下一步" in out or "本地模式" in out, "含建议", out[:200])

            # 公共选项可写在子命令之后
            rc, out = run(["status", "--json"] + remote)
            rep.check("选项写在子命令后也生效（--json）", rc in (0, 3) and out.lstrip().startswith("{"),
                      "输出 JSON", out[:160])

            # 帮助与无参数
            rc, out = run(["--help"])
            rep.eq("--help 退出码 0", rc, 0)
            for cmd in ("doctor", "sub", "rules", "core", "panel", "config", "logs", "api"):
                rep.check("help 提到 %s" % cmd, cmd in out, "含 %s" % cmd, "")
            rc, out = run([])
            rep.eq("无参数时打印用法（2）", rc, 2)
            rc, out = run(["bogus-command"])
            rep.eq("未知命令退出码 2", rc, 2)
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=8)
        except Exception:
            srv.kill()
        api_srv.shutdown()
        api_srv.server_close()


def test_packaging(rep, work):
    """随包静态文件与版本号一致性（不启服务，纯读仓库文件）。"""
    print("\n[packaging] 桌面入口与版本号一致性")
    cfg_path = os.path.join(ROOT, "app", "ui", "config")
    with open(cfg_path, encoding="utf-8") as f:
        cfg = json.load(f)
    app = cfg.get(".url", {}).get("mihomo-core.Application") or {}
    # 桌面图标 → :9092/ui/：内核已挂面板时状态页 302 进面板（面板即主页），
    # 未挂载时回落状态页并给一键安装提示 —— 装机反馈定为「图标直接进面板」。
    # 这个文件出过「图标开错页」的回归，且 CI 的 url/iframe 双变体会改写
    # type 字段，所以只钉住 url/port/type 的合法取值。
    rep.eq("桌面入口 url 指向 /ui/", app.get("url"), "/ui/")
    rep.eq("桌面入口 port 是状态页 9092", app.get("port"), "9092")
    rep.check("桌面入口 type 合法（iframe 或 url）",
              app.get("type") in ("iframe", "url"), "iframe/url", str(app.get("type")))
    rep.check("图标图形用 MetaCubeXD logo", str(app.get("icon")).startswith("images/panel_"),
              "images/panel_{0}.png", str(app.get("icon")))
    for size in (64, 128, 256):
        rep.check("logo 图形随包存在 %d" % size,
                  os.path.isfile(os.path.join(ROOT, "app", "ui", "images",
                                              "panel_%d.png" % size)))

    # 版本号三处一致（README 里写明「发版前需手动同步」，一直靠人记 —— 钉成断言）
    def grab(path, pattern):
        with open(os.path.join(ROOT, path), encoding="utf-8") as f:
            m = re.search(pattern, f.read(), re.M)
        return m.group(1) if m else None
    ver_manifest = grab("manifest", r"^version\s*=\s*([0-9.]+)")
    ver_server = grab("app/status_server.py", r'MIHOMO_APP_VERSION", "([0-9.]+)"')
    ver_main = grab("cmd/main", r"\$\{MIHOMO_APP_VERSION:-([0-9.]+)\}")
    ver_pyproject = grab("pyproject.toml", r'^version\s*=\s*"([0-9.]+)"')
    ver_pkg = grab("mihomo_core/__init__.py", r'^__version__\s*=\s*"([0-9.]+)"')
    ver_docker = grab("Dockerfile", r'^ARG APP_VERSION=([0-9.]+)')
    ver_iss = grab("desktop/installer.iss", r'#define AppVersion "([0-9.]+)"')
    rep.check("manifest 版本可读", bool(ver_manifest), "x.y.z", str(ver_manifest))
    rep.eq("状态页默认版本与 manifest 一致", ver_server, ver_manifest)
    rep.eq("cmd/main 默认版本与 manifest 一致", ver_main, ver_manifest)
    rep.eq("pyproject.toml 版本与 manifest 一致", ver_pyproject, ver_manifest)
    rep.eq("mihomo_core 版本与 manifest 一致", ver_pkg, ver_manifest)
    rep.eq("Dockerfile 默认版本与 manifest 一致", ver_docker, ver_manifest)
    rep.eq("installer.iss 默认版本与 manifest 一致", ver_iss, ver_manifest)

    # 全平台基础设施文件存在性检查
    for rel in (
        "Dockerfile", "docker-compose.yml", ".dockerignore",
        "app/core_manager.py", "server/start.sh", "server/mihomo-core.service",
        "desktop/tray_app.py", "desktop/tray_core.py", "desktop/ctl_entry.py",
        "desktop/requirements.txt", "desktop/gen_desktop_icons.py",
        "desktop/installer.iss", "desktop/build.ps1", "desktop/build.sh",
        "desktop/icon.png", "desktop/icon.ico", "desktop/icon-tray-on.png",
        "desktop/icon-tray-off.png", "desktop/icon-template.png",
        "docs/architecture-light.svg", "docs/architecture.svg",
        "scripts/gen_arch_svg.py",
        "pyproject.toml", "mihomo_core/__init__.py", "mihomo_core/cli.py",
        "scripts/build-pypi.py", "scripts/render-pkg-manifests.py",
        "packaging/homebrew/mihomo-core.rb.tmpl",
        "packaging/winget/techysy.MihomoCore.yaml.tmpl",
        "packaging/winget/techysy.MihomoCore.installer.yaml.tmpl",
        "packaging/winget/techysy.MihomoCore.locale.en-US.yaml.tmpl",
        "packaging/winget/techysy.MihomoCore.locale.zh-CN.yaml.tmpl",
        ".github/workflows/docker-publish.yml", ".github/workflows/build-server.yml",
        ".github/workflows/build-desktop-win.yml", ".github/workflows/build-desktop-mac.yml",
        ".github/workflows/publish-pypi.yml", ".github/workflows/update-pkg-manifests.yml",
    ):
        rep.check("全平台产物文件存在: %s" % rel, os.path.isfile(os.path.join(ROOT, rel)))


def test_crossplatform(rep, tmp):
    """跨平台抽象：OS/架构/数据目录隔离/只读目录回退/.zip 热更新/托管进程/订阅 API。"""
    print("\n[crossplatform] 跨平台路径 / .zip 热更新 / 托管与订阅 API")
    if APP not in sys.path:
        sys.path.insert(0, APP)
    import core_manager as CM

    # 1) OS 与资产候选名
    rep.eq("Linux 资产名", CM.core_asset_candidates("linux", "amd64", "v1.0.0"),
           ["mihomo-linux-amd64-v1.0.0.gz"])
    rep.eq("macOS 资产名", CM.core_asset_candidates("darwin", "arm64", "v1.0.0")[0],
           "mihomo-darwin-arm64-v1.0.0.gz")
    rep.eq("Windows 资产名", CM.core_asset_candidates("windows", "amd64", "v1.0.0")[0],
           "mihomo-windows-amd64-v1.0.0.zip")
    rep.eq("Windows 二进制名", CM.core_bin_name("windows"), "mihomo.exe")
    rep.eq("Linux 二进制名", CM.core_bin_name("linux"), "mihomo")

    # 2) 数据目录解析隔离
    orig_env = os.environ.get("MIHOMO_DATA_DIR")
    try:
        os.environ["MIHOMO_DATA_DIR"] = "/custom/data"
        rep.eq("MIHOMO_DATA_DIR 优先", CM.resolve_data_dir("/x/status_server.py"), "/custom/data")
        os.environ.pop("MIHOMO_DATA_DIR", None)
        fnos_script = os.path.abspath(os.sep.join(["", "vol4", "@appcenter", "mihomo-core", "status_server.py"]))
        rep.eq("fnOS @appcenter 推导 @appdata",
               CM.resolve_data_dir(fnos_script),
               os.path.abspath(os.sep.join(["", "vol4", "@appdata", "mihomo-core"])))
    finally:
        if orig_env is not None:
            os.environ["MIHOMO_DATA_DIR"] = orig_env
        else:
            os.environ.pop("MIHOMO_DATA_DIR", None)

    # 3) zip 解压与 zip-slip 越界拦截
    zwork = os.path.join(tmp, "cp_zip")
    os.makedirs(zwork, exist_ok=True)
    good_zip = os.path.join(zwork, "good.zip")
    with zipfile.ZipFile(good_zip, "w") as zf:
        zf.writestr("mihomo-windows-amd64.exe", b"hello-win")
    out_exe = os.path.join(zwork, "out", "mihomo.exe")
    CM.extract_core_archive(good_zip, out_exe, is_zip=True)
    rep.check("zip 安全解压成功", os.path.isfile(out_exe) and open(out_exe, "rb").read() == b"hello-win")

    evil_zip = os.path.join(zwork, "evil.zip")
    with zipfile.ZipFile(evil_zip, "w") as zf:
        zf.writestr("../escape.exe", b"bad")
    evil_blocked = False
    try:
        CM.extract_core_archive(evil_zip, os.path.join(zwork, "out2", "mihomo.exe"), is_zip=True)
    except RuntimeError as e:
        evil_blocked = "越界" in str(e)
    rep.check("zip 越界路径被拦截", evil_blocked)

    # 4) 只读目录模式 (MIHOMO_CORE_STORE=data) 下 .zip 热更新落盘 DATA_DIR/bin
    data = os.path.join(tmp, "cp_data")
    appdir = os.path.join(tmp, "cp_app")
    os.makedirs(data, exist_ok=True)
    os.makedirs(appdir, exist_ok=True)
    bundled = os.path.join(appdir, "mihomo")
    write_fake_kernel(bundled, FAKE_OLD_VER)
    gz = os.path.join(tmp, "cp_fake.gz")
    with gzip.open(gz, "wb") as f:
        f.write((FAKE_KERNEL % FAKE_NEW_VER).encode())

    api_port, api_srv = start_unreachable_api()
    orig_os_env = os.environ.get("MIHOMO_CORE_OS")
    orig_store_env = os.environ.get("MIHOMO_CORE_STORE")
    try:
        with FakeServer(gz) as gh:
            os.environ["MIHOMO_CORE_OS"] = "windows"
            os.environ["MIHOMO_CORE_STORE"] = "data"
            S = load_engine(data, bundled, gh.port, api_port)
            install_fake_subprocess(S)
            r = S.do_update_core()
            data_exe = os.path.join(data, "bin", "mihomo.exe")
            rep.check("Windows .zip + DATA_DIR/bin 热更新成功",
                      r.get("ok") is True and os.path.isfile(data_exe),
                      "ok=true & DATA_DIR/bin/mihomo.exe exists", str(r)[:200])
            rep.eq("随包旧二进制未被改动", S.core_version(bin_path=bundled), FAKE_OLD_VER)
            rep.eq("DATA_DIR/bin 更新为新版", S.core_version(bin_path=data_exe), FAKE_NEW_VER)
            rep.eq("find_core_binary 优先选用更新后的 DATA_DIR/bin",
                   CM.find_core_binary(appdir, data), data_exe)
    finally:
        if orig_os_env is not None:
            os.environ["MIHOMO_CORE_OS"] = orig_os_env
        else:
            os.environ.pop("MIHOMO_CORE_OS", None)
        if orig_store_env is not None:
            os.environ["MIHOMO_CORE_STORE"] = orig_store_env
        else:
            os.environ.pop("MIHOMO_CORE_STORE", None)
        api_srv.shutdown()
        api_srv.server_close()

    # 5) 最小配置生成与 HTTP /api/subscription + 页面状态检查
    min_cfg = CM.minimal_config_yaml("7890", "9090", bind_host="127.0.0.1", allow_lan=False)
    rep.check("最小配置含 external-ui 与自定义规则策略组",
              "external-ui: ui" in min_cfg and "自定义规则" in min_cfg and "127.0.0.1:9090" in min_cfg)

    # 5b) 系统代理外部代理区分与备份快照读写
    ext_cls = CM._classify_sysproxy(True, "192.168.31.101:7890", expected_port=7890)
    rep.check("外部 NAS 代理识别为 external 且非 is_ours",
              ext_cls["enabled"] is True and ext_cls["external"] is True and ext_cls["is_ours"] is False)
    our_cls = CM._classify_sysproxy(True, "127.0.0.1:7890", expected_port=7890,
                                    backup={"enabled": True, "server": "192.168.31.101:7890"})
    rep.check("本机代理识别为 is_ours 并携带备份来源",
              our_cls["is_ours"] is True and our_cls["external"] is False
              and our_cls["has_backup"] is True and our_cls["backup_server"] == "192.168.31.101:7890")
    sp_dir = os.path.join(tmp, "sp_bak")
    CM._save_sysproxy_backup({"platform": "windows", "enabled": True, "server": "192.168.31.101:7890"}, data_dir=sp_dir)
    rep.eq("系统代理备份读写一致", (CM._load_sysproxy_backup(sp_dir) or {}).get("server"), "192.168.31.101:7890")
    CM._remove_sysproxy_backup(sp_dir)
    rep.check("清理系统代理备份成功", CM._load_sysproxy_backup(sp_dir) is None)

    hdata = os.path.join(tmp, "cp_http")
    os.makedirs(hdata, exist_ok=True)
    port = free_port()
    key = "cp-secret"
    api_port2, api_srv2 = start_unreachable_api()
    env = dict(os.environ, MIHOMO_DATA_DIR=hdata, MIHOMO_STATUS_PORT=str(port),
               MIHOMO_CLASH_API="http://127.0.0.1:%d" % api_port2,
               MIHOMO_STATUS_KEY=key, PYTHONIOENCODING="utf-8")
    srv = subprocess.Popen([sys.executable, "-I", os.path.join(APP, "status_server.py")], env=env)
    time.sleep(1.5)
    try:
        def hreq(path, method="GET", payload=None, key_hdr=None):
            body = json.dumps(payload).encode() if payload is not None else None
            hdr = {"Content-Type": "application/json"} if body else {}
            if key_hdr:
                hdr["X-Api-Key"] = key_hdr
            r = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), data=body,
                                       headers=hdr, method=method)
            try:
                with urllib.request.urlopen(r, timeout=15) as resp:
                    return resp.status, json.loads(resp.read().decode("utf-8", "replace"))
            except urllib.error.HTTPError as e:
                return e.code, json.loads(e.read().decode("utf-8", "replace"))

        code, _ = hreq("/api/subscription", "POST", {"action": "set", "url": "https://a.example/sub?token=secret123"})
        rep.eq("未带密钥写订阅返回 401", code, 401)
        code, d = hreq("/api/subscription", "POST",
                       {"action": "set", "name": "测试", "url": "https://a.example/sub?token=secret123"},
                       key_hdr=key)
        rep.check("带密钥保存订阅成功", code == 200 and d.get("ok") is True)
        code, d = hreq("/api/subscription")
        rep.check("未鉴权 GET /api/subscription 遮蔽 token",
                  code == 200 and d.get("configured") is True and d.get("masked") is True and "secret123" not in (d.get("url") or ""))
        code, d = hreq("/api/subscription", key_hdr=key)
        rep.check("带密钥 GET /api/subscription 返回完整 URL",
                  code == 200 and d.get("masked") is False and "secret123" in (d.get("url") or ""))
        with urllib.request.urlopen("http://127.0.0.1:%d/" % port, timeout=10) as rhome:
            home_html = rhome.read().decode("utf-8", "replace")
            rep.check("主页对齐 CreditDaddy 家族语言、自适应布局、弹窗提示且保留底部入口",
                      rhome.status == 200
                      and 'id="platformCard"' not in home_html
                      and "showPlatformHintsModal()" in home_html
                      and "flex-direction:column" in home_html
                      and "margin:auto 0" in home_html
                      and "transform:translateY(-5%)" not in home_html
                      and "transform:translateY(-13%)" not in home_html
                      and "grid-template-columns:repeat(2" in home_html
                      and 'data-theme="dark"' in home_html
                      and 'data-theme="brutal"' in home_html
                      and "mihomo-core-theme" in home_html
                      and 'class="toolbar"' in home_html
                      and 'class="sched-chip"' in home_html
                      and 'id="hmenuPop"' in home_html
                      and "https://github.com/techysy/mihomo-core" in home_html
                      and "ruleTypeSel" in home_html
                      and "RULE_PRESETS" in home_html
                      and "rulesBulkTa" in home_html
                      and ".btn:not(.primary):not(.danger)" in home_html
                      and 'id="mihomo-core-panel"' not in home_html
                      and "打开 MetaCubeXD" in home_html
                      and "meta-tip" in home_html)
        with urllib.request.urlopen("http://127.0.0.1:%d/setup" % port, timeout=10) as rsetup:
            setup_html = rsetup.read().decode("utf-8", "replace")
            rep.check("/setup 页面含订阅初始化与全平台提示弹窗入口",
                      rsetup.status == 200 and "initBanner" in setup_html
                      and "showPlatformHintsModal" in setup_html
                      and 'id="platformCard"' not in setup_html
                      and "var SETUP_MODE = '1' === '1'" in setup_html)
        code, d = hreq("/api/subscription", "POST", {"action": "clear"}, key_hdr=key)
        rep.check("清除订阅成功", code == 200 and d.get("ok") is True)
        code, d = hreq("/api/status")
        rep.check("status 包含跨平台字段",
                  all(k in d for k in ("os", "host", "managed_core", "install_channel", "allow_lan", "system_proxy_supported")))
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=8)
        except Exception:
            srv.kill()
        api_srv2.shutdown()
        api_srv2.server_close()

    # 6) 桌面托盘纯逻辑（默认本机 127.0.0.1 / 配置持久化 / 发布检查 / headless 启动 / 包管理清单渲染）
    desk_dir = os.path.join(ROOT, "desktop")
    if desk_dir not in sys.path:
        sys.path.insert(0, desk_dir)
    import tray_core as TC

    d_cfg_dir = os.path.join(tmp, "desk_cfg")
    cfg0 = TC.load_desktop_config(d_cfg_dir)
    rep.eq("桌面默认不开启局域网暴露", cfg0.get("allow_lan"), False)
    env_desk = TC.desktop_env_from_config(cfg0, d_cfg_dir)
    rep.eq("桌面默认监听 127.0.0.1", env_desk.get("MIHOMO_BIND_HOST"), "127.0.0.1")
    rep.eq("桌面默认关闭 allow-lan", env_desk.get("MIHOMO_ALLOW_LAN"), "0")
    TC.save_desktop_config(d_cfg_dir, {"allow_lan": True, "auto_sys_proxy": True})
    cfg1 = TC.load_desktop_config(d_cfg_dir)
    rep.eq("桌面配置持久化 allow_lan=True", cfg1.get("allow_lan"), True)
    env_desk1 = TC.desktop_env_from_config(cfg1, d_cfg_dir)
    rep.eq("开启局域网后绑定 0.0.0.0", env_desk1.get("MIHOMO_BIND_HOST"), "0.0.0.0")
    rep.check("桌面托盘双语词条可用", "MetaCubeXD" in TC.tr("menu.openPanel", loc="zh-CN"))

    # 假 Release 检查桌面更新
    import http.server
    class RelH(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps({
                "tag_name": "v9.9.9",
                "html_url": "https://github.com/techysy/mihomo-core/releases/tag/v9.9.9",
                "assets": [
                    {"name": "MihomoCore-Win-Setup-9.9.9-x64.exe", "browser_download_url": "https://x/win.exe"},
                    {"name": "MihomoCore-Mac-Setup-9.9.9-arm64.dmg", "browser_download_url": "https://x/mac.dmg"},
                ],
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        def log_message(self, *a):
            pass
    rel_port = free_port()
    rel_srv = http.server.ThreadingHTTPServer(("127.0.0.1", rel_port), RelH)
    threading.Thread(target=rel_srv.serve_forever, daemon=True).start()
    try:
        r_win = TC.check_desktop_release("1.2.6", gh_api="http://127.0.0.1:%d" % rel_port, platform_name="win32")
        rep.check("桌面更新识别 Windows Setup 新版", r_win.get("has_update") and r_win.get("asset") == "MihomoCore-Win-Setup-9.9.9-x64.exe")
        r_mac = TC.check_desktop_release("1.2.6", gh_api="http://127.0.0.1:%d" % rel_port, platform_name="darwin", machine="arm64")
        rep.check("桌面更新识别 macOS arm64 dmg 新版", r_mac.get("has_update") and r_mac.get("asset") == "MihomoCore-Mac-Setup-9.9.9-arm64.dmg")
    finally:
        rel_srv.shutdown()
        rel_srv.server_close()

    cp_hc = subprocess.run([sys.executable, os.path.join(desk_dir, "tray_app.py"), "--headless-check"],
                           capture_output=True, text=True, timeout=15)
    rep.check("桌面托盘 headless-check 正常", cp_hc.returncode == 0 and "OK version=" in (cp_hc.stdout or ""))

    cp_py = subprocess.run([sys.executable, "-m", "mihomo_core.cli", "version"],
                           cwd=ROOT, capture_output=True, text=True, timeout=15)
    rep.check("mihomo-core CLI version 正常", cp_py.returncode == 0 and "mihomo-core v" in (cp_py.stdout or ""))

    cp_ctl_entry = subprocess.run([sys.executable, os.path.join(desk_dir, "ctl_entry.py"), "sysproxy", "status", "--json"],
                                  capture_output=True, text=True, timeout=15)
    rep.check("Desktop ctl_entry sysproxy --json 正常",
              cp_ctl_entry.returncode == 0 and '"supported"' in (cp_ctl_entry.stdout or ""))
    cp_py_ctl = subprocess.run([sys.executable, "-m", "mihomo_core.cli", "ctl", "sub", "show", "--json", "--data-dir", hdata],
                               cwd=ROOT, capture_output=True, text=True, timeout=15)
    rep.check("mihomo-core ctl sub show --json 正常",
              cp_py_ctl.returncode == 0 and '"configured"' in (cp_py_ctl.stdout or ""))

    out_pkg = os.path.join(tmp, "pkg_out")
    cp_rm = subprocess.run([
        sys.executable, os.path.join(ROOT, "scripts", "render-pkg-manifests.py"),
        "--version", "1.2.6", "--win-sha256", "a" * 64, "--src-sha256", "b" * 64, "--out-dir", out_pkg,
    ], capture_output=True, text=True, timeout=15)
    rb_file = os.path.join(out_pkg, "homebrew", "mihomo-core.rb")
    wg_inst = os.path.join(out_pkg, "winget", "manifests", "t", "techysy", "MihomoCore", "1.2.6",
                           "techysy.MihomoCore.installer.yaml")
    rep.check("Homebrew & winget 清单渲染成功",
              cp_rm.returncode == 0 and os.path.isfile(rb_file) and os.path.isfile(wg_inst))
    rep.check("Homebrew Formula 含正确 sha256 与仓库 URL",
              ("b" * 64) in open(rb_file, encoding="utf-8").read()
              and "https://github.com/techysy/mihomo-core" in open(rb_file, encoding="utf-8").read())
    rep.check("winget installer 含大写 SHA256", ("A" * 64) in open(wg_inst, encoding="utf-8").read())


def main():
    ap = argparse.ArgumentParser(description="mihomo-core 离线自测")
    ap.add_argument("--only", choices=["engine", "http", "cli", "packaging", "crossplatform"], action="append")
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--keep", action="store_true", help="保留 .selftest 目录")
    args = ap.parse_args()

    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    shutil.rmtree(WORK, ignore_errors=True)
    os.makedirs(WORK, exist_ok=True)
    rep = Reporter(verbose=args.verbose)
    suites = {"engine": test_engine, "http": test_http, "cli": test_cli,
              "packaging": test_packaging, "crossplatform": test_crossplatform}
    which = args.only or list(suites)
    try:
        for name in which:
            try:
                suites[name](rep, WORK)
            except Exception as e:
                import traceback
                rep.fail("%s 套件整体异常" % name, "无异常", "%s: %s" % (type(e).__name__, e))
                traceback.print_exc()
    finally:
        if not args.keep:
            shutil.rmtree(WORK, ignore_errors=True)
    sys.exit(rep.summary())


if __name__ == "__main__":
    main()
