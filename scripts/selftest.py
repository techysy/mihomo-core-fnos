#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mihomo-core 离线自测（不联网、不依赖 NAS）。

    python3 scripts/selftest.py            # 全部
    python3 scripts/selftest.py --only engine
    python3 scripts/selftest.py -v         # 打印每项说明

覆盖：
  engine   订阅改写与校验闸门、原子写盘、失败回滚、规则注入幂等、规则规范化、
           内核热更新（假 GitHub + 假内核）、下载损坏保留原内核、任务互斥与脏状态回收
  http     状态页无原生弹窗、接口状态码约定、鉴权、请求体健壮性、keep-alive、进度接口
  cli      本地模式与远程模式、退出码、--json、破坏性操作需 --yes

全部用随机空闲端口与临时目录，可重复运行。
"""
import argparse
import gzip
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "app")
WORK = os.path.join(ROOT, ".selftest")

FAKE_TAG = "v9.9.9"
FAKE_NEW_VER = "9.9.9"
FAKE_OLD_VER = "1.0.0"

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


class FakeServer(object):
    """假 GitHub + 假面板 + 假订阅源（一个端口全包）。"""

    def __init__(self, gz_path):
        import http.server
        self.port = free_port()
        self.gz = gz_path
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
                if self.path == "/__version":
                    return self._send(json.dumps({"version": "1.2.3-panel"}).encode())
                if outer.mode == "ratelimit":
                    return self._send(None, code=403)
                if outer.mode == "notjson":
                    return self._send(b"<html>nope</html>", "text/html")
                if self.path.endswith("/latest"):
                    try:
                        size = os.path.getsize(outer.gz)
                    except OSError:
                        size = 0
                    return self._send(json.dumps({
                        "tag_name": FAKE_TAG, "name": FAKE_TAG,
                        "assets": [{"name": "mihomo-linux-%s-%s.gz" % (outer.arch(), FAKE_TAG),
                                   "browser_download_url": "http://127.0.0.1:%d/dl.gz" % outer.port,
                                   "size": size}]}).encode())
                if self.path == "/dl.gz":
                    raw = open(outer.gz, "rb").read()
                    if outer.mode == "truncated":
                        return self._send(raw[:40], "application/octet-stream")
                    if outer.mode == "badbin":
                        return self._send(gzip.compress(b"not a kernel"), "application/octet-stream")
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

        self.httpd = http.server.HTTPServer(("127.0.0.1", self.port), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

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
                with urllib.request.urlopen("http://127.0.0.1:%d/__version" % self.port,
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
    S.CORE_BIN = core_bin
    S.APP_DIR = os.path.dirname(core_bin)
    S.find_core_binary = lambda: core_bin
    S.find_main_script = lambda: None            # 避免真的去 restart
    S.CLASH_API = "http://127.0.0.1:%d" % clash_port
    S.PANEL_API = "http://127.0.0.1:%d" % gh_port
    S.GH_API = "http://127.0.0.1:%d" % gh_port
    S.GH_BASE = "http://127.0.0.1:%d" % gh_port
    S.SKIP_CONFIG_TEST = False
    S._RELEASE_CACHE.update(ts=0.0, rel=None)
    return S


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

    srv = http.server.HTTPServer(("127.0.0.1", port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    holder["srv"] = srv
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

            # 6) 规则规范化 / 增删
            rep.eq("裸域名补类型", S.normalize_rule("example.com")[0], "DOMAIN-SUFFIX,example.com")
            rep.eq("小写类型归一", S.normalize_rule("  ip-cidr,1.2.3.0/24,cf ")[0], "IP-CIDR,1.2.3.0/24,cf")
            rep.check("空规则被拒", S.normalize_rule("")[0] is None)
            rep.check("含换行被拒", S.normalize_rule("a\nb")[0] is None)
            rep.check("超长被拒", S.normalize_rule("d" * 500)[0] is None)
            res, code = S.apply_custom_rules("add", ["example.ai", "example.ai"])
            rep.check("批量添加去重", res.get("ok") and res.get("count") == 2, "count=2", str(res))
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

            # 13) 面板更新
            r = S.do_update_panel()
            rep.check("面板更新成功", r.get("ok") is True, "ok=true", str(r)[:160])
            rep.eq("面板版本回读", S.panel_version(), "1.2.3-panel")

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
               MIHOMO_STATUS_KEY=key, PYTHONIOENCODING="utf-8")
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
        page = c.getresponse().read().decode("utf-8")
        c.close()
        native = re.findall(r"(?<![\w.$])(?:window\.)?(?:confirm|alert|prompt)\s*\(", page)
        rep.eq("页面不含原生 confirm/alert/prompt", native, [])
        rep.check("页面含自定义模态框", "var Modal" in page and 'id="mask"' in page)
        rep.check("模态框带无障碍属性", 'role="dialog"' in page and 'aria-modal="true"' in page)
        rep.eq("无未替换占位符", re.findall(r"@@[A-Z_]+@@", page), [])
        rep.check("任务进行中禁止关闭", "dismissible: false" in page)
        rep.check("Esc / 回车键盘支持", "Escape" in page and "Enter" in page)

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
        with FakeServer(gz) as gh:
            # 本地模式：把引擎指向假 GitHub / 假内核
            local = ["--data-dir", data]

            def local_run(args, stdin=None):
                """本地模式跑不动假内核（Windows），改用带假地址的环境变量。"""
                e = dict(MIHOMO_GITHUB_API="http://127.0.0.1:%d" % gh.port,
                         MIHOMO_GITHUB_BASE="http://127.0.0.1:%d" % gh.port,
                         MIHOMO_PANEL_API="http://127.0.0.1:%d" % gh.port)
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

            rc, out = local_run(["panel", "version"])
            rep.check("panel version 读到版本", "1.2.3-panel" in out, "含 1.2.3-panel", out[:160])
            rc, out = local_run(["panel", "update"])
            rep.eq("panel update 需 --yes", rc, 4)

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


def main():
    ap = argparse.ArgumentParser(description="mihomo-core 离线自测")
    ap.add_argument("--only", choices=["engine", "http", "cli"], action="append")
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
    suites = {"engine": test_engine, "http": test_http, "cli": test_cli}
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
