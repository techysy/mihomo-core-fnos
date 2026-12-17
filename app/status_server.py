#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mihomo-core 状态页 — 零依赖（仅 Python 标准库），监听 9092。

提供三块能力：
  1. 状态页：内核 / 面板 / 订阅状态，所有交互使用页面内嵌的自定义模态对话框
     （确认 → 分步进度 → 结果），不再使用浏览器原生 confirm / alert。
  2. 局域网 JSON API：状态、订阅更新、内核热更新、面板安装与更新、自定义规则、
     配置校验、日志尾部、任务进度。
  3. 稳健性：原子写盘、写入前 `mihomo -t` 校验、失败回滚、超时 + 重试 + 体积上限、
     任务互斥（同一时刻只允许一个更新）、可选 API 密钥。

面板（MetaCubeXD）由内核自带的 external-ui 托管，与 Clash API 同一个端口
（http://<NAS>:9090/ui/），不需要单独安装面板应用：
  - config.yaml 缺 external-ui 时由本模块补齐（订阅刷新后同样补），内核据此挂载 /ui；
  - 面板静态文件装到 <数据目录>/ui，版本记在 <数据目录>/ui.version（放在 ui 之外：
    内核判断「目录为空才自动下载」，标记文件混进去会让它误判已有面板）；
  - 安装/更新走内核 release 的 compressed-dist.tgz，安全解压后整目录原子替换。
注意：`PUT /configs` 走 executor.ApplyConfig，只重建监听与规则，**不会**重新注册 /ui
路由（只有启动时的 hub.ApplyConfig → applyRoute 才会 SetUIPath）。所以首次挂上面板
需要重启内核，之后换文件不用 —— /ui 是 FileServer，每次请求都读盘。
"""
import gzip
import hashlib
import html
import http.client
import http.server
import io
import ipaddress
import json
import os
import platform
import posixpath
import re
import select
import shutil
import socket
import socketserver
import subprocess
import sys
import tarfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import core_manager  # noqa: E402

# ─────────────────────────────────────────────────────────────────
# 配置（全部可用环境变量覆盖）
# ─────────────────────────────────────────────────────────────────
def _port_env(name, default):
    """读端口环境变量；非法值退回默认，避免一个错值让状态页整个起不来。"""
    try:
        v = int((os.environ.get(name) or "").strip())
    except ValueError:
        return default
    return v if 1 <= v <= 65535 else default


PORT = _port_env("MIHOMO_STATUS_PORT", 9092)
PROXY_PORT = str(_port_env("MIHOMO_PROXY_PORT", 7890))
API_PORT = str(_port_env("MIHOMO_API_PORT", 9090))
BIND_HOST = (os.environ.get("MIHOMO_BIND_HOST") or "0.0.0.0").strip() or "0.0.0.0"
ALLOW_LAN = (os.environ.get("MIHOMO_ALLOW_LAN", "1").strip().lower() not in ("0", "false", "no"))
MANAGE_CORE = os.environ.get("MIHOMO_MANAGE_CORE", "").strip().lower() in ("1", "true", "yes")
INSTALL_CHANNEL = (os.environ.get("MIHOMO_INSTALL_CHANNEL") or "").strip() or (
    "fnos" if "@appcenter" in os.path.abspath(__file__) else "standalone"
)
CLASH_API = os.environ.get("MIHOMO_CLASH_API", "http://127.0.0.1:%s" % API_PORT)
APP_VERSION = os.environ.get("MIHOMO_APP_VERSION", "2.1.0")
# 可选：设置后所有「会改状态」的接口需要 X-Api-Key 请求头或 ?key= 查询参数
API_KEY = os.environ.get("MIHOMO_STATUS_KEY", "").strip()
# 跳过 `mihomo -t` 配置校验（校验本身不可用时逃生用，默认不跳过）
SKIP_CONFIG_TEST = os.environ.get("MIHOMO_SKIP_CONFIG_TEST", "") == "1"
CORE_ASSET_ARCH = os.environ.get("MIHOMO_CORE_ARCH", "").strip()
ALLOW_SYS_PROXY = (os.environ.get("MIHOMO_ALLOW_SYS_PROXY") or (
    "1" if core_manager.core_os() in ("windows", "darwin") else "0"
)).strip().lower() in ("1", "true", "yes")

MIHOMO_REPO = os.environ.get("MIHOMO_REPO", "MetaCubeX/mihomo")
# 面板上游：MetaCubeXD 官方前端，release 资产 compressed-dist.tgz 就是可直接托管的静态站
PANEL_REPO = os.environ.get("MIHOMO_PANEL_REPO", "MetaCubeX/metacubexd")
PANEL_ASSET = os.environ.get("MIHOMO_PANEL_ASSET", "compressed-dist.tgz")
# GitHub 地址可覆盖：内网 / 直连困难时可指向镜像（与自测离线模式使用同一入口）
GH_API = os.environ.get("MIHOMO_GITHUB_API", "https://api.github.com").rstrip("/")
GH_BASE = os.environ.get("MIHOMO_GITHUB_BASE", "https://github.com").rstrip("/")
UA = "mihomo-core/" + APP_VERSION

# 体积上限：订阅 8MB，内核 64MB，面板 32MB（防止超大响应打爆内存）
MAX_SUB_BYTES = 8 * 1024 * 1024
MAX_CORE_BYTES = 64 * 1024 * 1024
MAX_PANEL_BYTES = 32 * 1024 * 1024
MAX_BODY_BYTES = 64 * 1024
MAX_PROXY_BYTES = 20 * 1024 * 1024
API_PROXY_TIMEOUT = 30

PROXY_HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailer", "transfer-encoding", "upgrade",
    "content-encoding", "content-length",
}
REQ_HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
    "te", "trailer", "transfer-encoding", "upgrade",
    "host", "content-length", "accept-encoding",
}


class HttpTooBig(Exception):
    pass


def _clash_api_parts():
    """按当前 CLASH_API 解析 (base_url, scheme, host, port, base_path)。"""
    base = (CLASH_API or "http://127.0.0.1:%s" % API_PORT).rstrip("/")
    sp = urllib.parse.urlsplit(base)
    scheme = (sp.scheme or "http").lower()
    host = sp.hostname or "127.0.0.1"
    port = sp.port or (443 if scheme == "https" else 80)
    return base, scheme, host, port, sp.path.rstrip("/")


def _default_data_dir():
    """解析默认数据目录：fnOS @appcenter 走 @appdata，其余平台走用户数据目录。"""
    return core_manager.resolve_data_dir(__file__)


DATA_DIR = os.environ.get("MIHOMO_DATA_DIR") or _default_data_dir()
CONFIG_PATH = os.path.join(DATA_DIR, "config.yaml")
CUSTOM_RULES_PATH = os.path.join(DATA_DIR, "custom-rules.txt")
SUBSCRIPTION_PATH = os.path.join(DATA_DIR, "subscription_url")
LOG_PATH = os.path.join(DATA_DIR, "mihomo.log")
# 面板静态文件目录 = 内核 external-ui 指向的目录（相对 -d 数据目录，故写 "ui"）
UI_DIRNAME = "ui"
UI_DIR = os.path.join(DATA_DIR, UI_DIRNAME)
# 版本标记放在 ui 之外：内核按「目录是否为空」决定要不要自动下载
UI_VERSION_PATH = os.path.join(DATA_DIR, "ui.version")
# 内核挂载面板的路径（external-ui 固定为 /ui，与 API 同端口同源）
PANEL_PATH = "/ui/"

BRAND = "#ff6a00"  # 橙色主题


def find_core_binary():
    """定位内核二进制（兼容 fnOS target/、Windows .exe 及可写 DATA_DIR/bin）。"""
    app_dir = os.path.dirname(os.path.abspath(__file__))
    return core_manager.find_core_binary(app_dir, DATA_DIR)


CORE_BIN = find_core_binary()
APP_DIR = os.path.dirname(CORE_BIN) if CORE_BIN else os.path.dirname(os.path.abspath(__file__))
CORE_MANAGER = None
_HTTPD_REF = None


def find_main_script():
    """定位生命周期脚本 cmd/main（fnOS 与本地布局都可能）。"""
    here = os.path.dirname(os.path.abspath(__file__))
    cands = [
        os.path.join(here, "cmd", "main"),
        os.path.join(here, "target", "cmd", "main"),
        os.path.join(here, "main"),
        os.path.join(os.path.dirname(here), "cmd", "main"),
        "/var/apps/mihomo-core/cmd/main",
    ]
    for c in cands:
        if os.path.isfile(c):
            return c
    return None


def get_lan_ip():
    """获取本机局域网 IP（非 loopback），用于提示面板连接地址。

    MIHOMO_LAN_IP 可显式指定（多网卡 NAS 想固定对外那个地址时用）。
    """
    forced = (os.environ.get("MIHOMO_LAN_IP") or "").strip()
    if forced:
        return forced
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("223.5.5.5", 80))
            return s.getsockname()[0]
        finally:
            s.close()
    except Exception:
        try:
            return socket.gethostbyname(socket.gethostname())
        except Exception:
            return "127.0.0.1"


LAN_IP = get_lan_ip()


# ─────────────────────────────────────────────────────────────────
# 通用工具：HTTP 取回（超时 / 重试 / 体积上限）、原子写盘、配置校验
# ─────────────────────────────────────────────────────────────────
class HttpError(RuntimeError):
    def __init__(self, msg, code=None):
        RuntimeError.__init__(self, msg)
        self.code = code


def http_get(url, timeout=15, retries=2, max_bytes=None, headers=None):
    """GET 一段响应体；4xx（除 429）不重试，5xx / 网络错误退避重试。"""
    last = None
    attempt = 0
    while attempt <= retries:
        attempt += 1
        try:
            hdr = {"User-Agent": UA, "Accept": "*/*"}
            if headers:
                hdr.update(headers)
            req = urllib.request.Request(url, headers=hdr)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                if max_bytes:
                    data = r.read(max_bytes + 1)
                    if len(data) > max_bytes:
                        raise HttpError("响应超过大小上限 %d 字节" % max_bytes)
                else:
                    data = r.read()
            return data
        except urllib.error.HTTPError as e:
            last = HttpError("HTTP %s %s" % (e.code, e.reason or ""), e.code)
            if e.code >= 500 or e.code == 429:
                time.sleep(min(2.0 * attempt, 6.0))
                continue
            raise last
        except Exception as e:
            last = HttpError("%s: %s" % (type(e).__name__, e))
            time.sleep(min(1.5 * attempt, 5.0))
    raise (last or HttpError("请求失败"))


def http_get_json(url, timeout=15, retries=2):
    try:
        return json.loads(http_get(url, timeout=timeout, retries=retries).decode("utf-8", "replace"))
    except json.JSONDecodeError:
        raise HttpError("响应不是合法 JSON: %s" % url)


def http_download(url, dest, timeout=300, max_bytes=MAX_CORE_BYTES):
    """流式下载到 dest（.part → 原子改名），带体积上限与重试。"""
    part = dest + ".part"
    last = None
    for attempt in (1, 2):
        got = 0
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as r, open(part, "wb") as f:
                while True:
                    chunk = r.read(65536)
                    if not chunk:
                        break
                    got += len(chunk)
                    if got > max_bytes:
                        raise HttpError("下载超过大小上限 %d 字节" % max_bytes)
                    f.write(chunk)
                f.flush()
                os.fsync(f.fileno())
            os.replace(part, dest)
            return got
        except Exception as e:
            last = e
            cleanup_tmp(part)
            if attempt < 2:
                time.sleep(3)
    raise (last if isinstance(last, HttpError) else HttpError("下载失败: %s" % last))


def atomic_write(path, text):
    """同目录临时文件 + fsync + os.replace，避免写坏配置。"""
    d = os.path.dirname(path) or "."
    tmp = os.path.join(d, "." + os.path.basename(path) + ".tmp%d" % os.getpid())
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    return True


def cleanup_tmp(*paths):
    for p in paths:
        try:
            if p and os.path.isfile(p):
                os.remove(p)
        except OSError:
            pass


def run_config_test(cfg_path):
    """用 `mihomo -t` 校验配置文件。返回 (ok, 摘要)。

    内核二进制不存在时返回 (True, 'skipped')，避免本地开发环境卡死。
    """
    core = CORE_BIN
    if SKIP_CONFIG_TEST:
        return (True, "已跳过校验 (MIHOMO_SKIP_CONFIG_TEST=1)")
    if not core:
        return (True, "skipped: 未找到内核二进制")
    if not os.path.isfile(cfg_path):
        return (False, "配置文件不存在")
    try:
        p = subprocess.run([core, "-t", "-d", DATA_DIR, "-f", cfg_path],
                           capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        return (False, "配置校验超时（60s）")
    except Exception as e:
        return (True, "skipped: %s" % e)
    out = ((p.stdout or "") + "\n" + (p.stderr or "")).strip()
    msgs = re.findall(r'msg="([^"]+)"', out) or [out]
    summary = " / ".join(m for m in msgs if m)[:300] or "无输出"
    if p.returncode == 0:
        return (True, summary)
    return (False, summary)


ARCH_MAP = core_manager.ARCH_MAP


def core_os():
    return core_manager.core_os()


def core_arch_candidates():
    """当前平台可尝试的资产架构名（按优先级）。"""
    return core_manager.core_arch_candidates(CORE_ASSET_ARCH)


def core_arch():
    return core_arch_candidates()[0]


def clash_secret():
    """读 config.yaml 的顶层 secret（内核开了鉴权时所有 API 调用都要带）。"""
    try:
        with open(CONFIG_PATH, encoding="utf-8", errors="replace") as f:
            for ln in f:
                m = re.match(r"^secret[ \t]*:[ \t]*(.*)$", ln)
                if m:
                    return m.group(1).strip().strip("'\"")
    except Exception:
        pass
    return ""


def _clash_headers(payload):
    hdr = {"User-Agent": UA, "Accept": "application/json"}
    if payload is not None:
        hdr["Content-Type"] = "application/json"
    sec = clash_secret()
    if sec:
        hdr["Authorization"] = "Bearer " + sec
    return hdr


def clash_api(path, method="GET", payload=None, timeout=4, retries=0):
    """调 Clash API；失败返回 None（读接口用）。"""
    body = json.dumps(payload).encode() if payload is not None else None
    hdr = _clash_headers(payload)
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(CLASH_API + path, data=body, headers=hdr, method=method)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read()
                if not raw:
                    return {}
                return json.loads(raw.decode("utf-8", "replace"))
        except Exception:
            if attempt < retries:
                time.sleep(1)
    return None


def clash_api_strict(path, method="GET", payload=None, timeout=10):
    """调 Clash API 并返回 (ok, message)。"""
    body = json.dumps(payload).encode() if payload is not None else None
    hdr = _clash_headers(payload)
    try:
        req = urllib.request.Request(CLASH_API + path, data=body, headers=hdr, method=method)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status in (200, 201, 204):
                return (True, "ok")
            return (False, "HTTP %s" % resp.status)
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", "replace")[:200].strip()
            if "<html" in detail.lower() or "<!doctype" in detail.lower():
                detail = ""
        except Exception:
            pass
        return (False, "HTTP %s %s" % (e.code, detail or e.reason or ""))
    except Exception as e:
        return (False, "%s: %s" % (type(e).__name__, e))


def core_version(timeout=10, bin_path=None):
    """读内核二进制自身版本（不依赖 API）。"""
    target = bin_path or CORE_BIN
    if not target:
        return ""
    try:
        out = subprocess.run([target, "-v"], capture_output=True, text=True, timeout=timeout).stdout
    except Exception:
        return ""
    m = re.search(r"v?(\d+\.\d+\.\d+)", out or "")
    return m.group(1) if m else ""


def normalize_version(v):
    """去掉版本号自带的 v/V 前缀（mihomo /version 返回 'v1.19.34'）。

    全项目约定：版本字段一律存不带前缀的数字串，显示时才由前端拼 'v'。
    """
    return (v or "").strip().lstrip("vV")

def api_version():
    """读 Clash API 报告的运行版本（不带 v 前缀）。"""
    v = clash_api("/version", timeout=4) or {}
    return normalize_version(v.get("version", ""))


# ─────────────────────────────────────────────────────────────────
# 任务状态机：互斥 + 分步进度（供前端模态框轮询）
# ─────────────────────────────────────────────────────────────────
class TaskState(object):
    """一个可互斥执行的长任务，记录当前步骤，前端轮询 /api/task_status。"""

    STALE_SECONDS = 600  # running 超过这个时间视为上次崩溃留下的脏状态

    def __init__(self, name, steps):
        self.name = name
        self.steps = list(steps)
        self._lock = threading.Lock()
        self._running = False
        self.step = -1
        self.detail = ""
        self.state = "idle"
        self.ok = None
        self.message = ""
        self.result = None
        self.started_at = 0.0
        self.finished_at = 0.0

    def try_start(self):
        """占用任务；已被占用返回 False。超过 STALE_SECONDS 的脏状态自动回收。"""
        with self._lock:
            if self._running:
                age = time.time() - self.started_at if self.started_at else self.STALE_SECONDS + 1
                if age > self.STALE_SECONDS:
                    self._reset("error", "上一次任务超时未结束，已自动回收")
                else:
                    return False
            self._reset("running", "")
            self.step = 0
            self.started_at = time.time()
            self._running = True
            return True

    def _reset(self, state, message):
        self.state = state
        self.step = -1
        self.detail = ""
        self.ok = None
        self.message = message
        self.result = None

    def goto(self, idx, detail=""):
        self.step = idx
        self.detail = detail
        self.state = "running"

    def advance(self, detail=""):
        self.step += 1
        self.detail = detail

    def finish(self, ok, message, result=None):
        self.ok = bool(ok)
        self.message = message
        self.result = result
        self.state = "done" if ok else "error"
        if ok:
            self.step = len(self.steps)
        self.finished_at = time.time()
        self._running = False

    def snapshot(self):
        return {
            "name": self.name,
            "state": self.state,
            "steps": self.steps,
            "step": self.step,
            "detail": self.detail,
            "ok": self.ok,
            "message": self.message,
            "result": self.result,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "running": self._running,
        }


TASKS = {
    "core": TaskState("core", ["检查最新版本", "下载内核", "解压与校验", "替换二进制", "重启内核"]),
    "subscription": TaskState("subscription", ["拉取订阅", "改写端口与局域网设置", "注入自定义规则", "校验配置", "写入并热重载"]),
    "panel": TaskState("panel", ["检查最新面板版本", "下载面板", "解压并校验", "替换面板文件", "挂载 /ui 并回读版本"]),
}


# ─────────────────────────────────────────────────────────────────
# 订阅 / 规则 处理逻辑（不依赖 HTTP 层，CLI 与状态页共用）
# ─────────────────────────────────────────────────────────────────
SUB_PORT_KEYS = {
    "mixed-port": "mixed-port: %s" % PROXY_PORT,
    "port": "port: %s" % PROXY_PORT,
    "socks-port": "socks-port: %s" % PROXY_PORT,
    "external-controller": "external-controller: '%s:%s'" % (
        "0.0.0.0" if ALLOW_LAN else "127.0.0.1", API_PORT),
    "allow-lan": "allow-lan: %s" % ("true" if ALLOW_LAN else "false"),
}

RULE_TYPES = ("DOMAIN", "DOMAIN-SUFFIX", "DOMAIN-KEYWORD", "DOMAIN-REGEX", "IP-CIDR",
              "IP-CIDR6", "IP-SUFFIX", "GEOIP", "GEOSITE", "RULE-SET", "PROCESS",
              "PROCESS-PATH", "PROCESS-NAME", "MATCH", "SRC-IP-CIDR", "DST-PORT",
              "SRC-PORT", "NETWORK", "RULE-PROVIDER")
RULE_MAX_LEN = 400


def normalize_rule(raw):
    """规范化一条自定义规则；非法返回 (None, 原因)。"""
    rule = (raw or "").strip()
    if not rule:
        return (None, "规则不能为空")
    if len(rule) > RULE_MAX_LEN:
        return (None, "规则过长（>%d 字符）" % RULE_MAX_LEN)
    if any(ch in rule for ch in ("\n", "\r", "\x00")):
        return (None, "规则不能包含换行")
    rule = rule.lstrip("-").strip()
    parts = rule.split(",", 1)
    first = parts[0].strip().upper()
    if first not in RULE_TYPES:
        return ("DOMAIN-SUFFIX," + rule, None)
    if first == "MATCH":
        return ("MATCH" if len(parts) == 1 or not parts[1].strip()
                else "MATCH," + ",".join(p.strip() for p in parts[1].split(",") if p.strip()), None)
    if len(parts) < 2 or not parts[1].strip():
        return (None, "规则缺少匹配内容（示例：%s,example.com）" % first)
    segs = [p.strip() for p in parts[1].split(",") if p.strip()]
    if not segs:
        return (None, "规则缺少匹配内容")
    val = segs[0]
    if first in ("IP-CIDR", "IP-CIDR6", "SRC-IP-CIDR"):
        try:
            ipaddress.ip_network(val, strict=False)
        except ValueError:
            return (None, "IP 网段格式有误：%s（示例：1.2.3.0/24）" % val)
    elif first == "DOMAIN-REGEX":
        try:
            re.compile(val)
        except re.error as e:
            return (None, "正则表达式有误：%s" % e)
    elif first in ("DST-PORT", "SRC-PORT"):
        if not re.match(r"^\d+(?:[-/]\d+)*$", val):
            return (None, "端口格式有误：%s（示例：443 或 8000-9000）" % val)
    return (first + "," + ",".join(segs), None)


def read_rules():
    if not os.path.isfile(CUSTOM_RULES_PATH):
        return []
    try:
        with open(CUSTOM_RULES_PATH, encoding="utf-8", errors="replace") as f:
            return [l.strip() for l in f if l.strip() and not l.strip().startswith("#")]
    except Exception:
        return []


def write_rules(rules):
    lines = []
    seen = set()
    for r in rules:
        r = (r or "").strip()
        if r and r.lower() not in seen:
            seen.add(r.lower())
            lines.append(r)
    atomic_write(CUSTOM_RULES_PATH, "\n".join(lines) + ("\n" if lines else ""))
    return lines


def read_subscription_url():
    """返回 (名称, URL)；未配置返回 ("", "")。"""
    try:
        with open(SUBSCRIPTION_PATH, encoding="utf-8") as f:
            data = f.read().strip()
    except Exception:
        return ("", "")
    if not data:
        return ("", "")
    first = data.splitlines()[0].strip()
    if "|" in first:
        name, url = first.split("|", 1)
        return (name.strip(), url.strip())
    return ("", first)


def _force_top_key(data, key, line):
    """顶层键：存在就整行替换成 line，缺失就插到文档开头（YAML 映射顺序无关）。"""
    if re.search(r"(?m)^%s:" % re.escape(key), data):
        return re.sub(r"(?m)^%s:.*$" % re.escape(key), line.replace("\\", "\\\\"), data)
    lines = data.split("\n")
    idx = 1 if lines and lines[0].strip() == "---" else 0
    lines.insert(idx, line)
    return "\n".join(lines)


def transform_subscription(data):
    """强制本应用端口 + allow-lan（缺失即补），挂上内置面板，并注入 custom rule-provider。

    订阅返回的是整份新配置，external-ui 不强制就会随每次更新丢失（面板打不开）。
    """
    for key, line in SUB_PORT_KEYS.items():
        data = _force_top_key(data, key, line)
    data = external_ui_needed(data)[1]
    return inject_custom_rules(data)


# 注入的自定义规则条目文本；缩进由 _block_item_indent 按块内既有项现算，
# 不能写死两空格（订阅顶格写 rules 序列时会让 YAML 混用缩进报错）。
CUSTOM_RULE_GROUP = (os.environ.get("MIHOMO_CUSTOM_RULE_GROUP") or "自定义规则").strip() or "自定义规则"
RULE_SET_CUSTOM = "RULE-SET,custom," + CUSTOM_RULE_GROUP
LEGACY_CUSTOM_RULE_GROUPS = ("💬 Ai平台",)
CUSTOM_RULE_INDENT = "  "


def _yaml_path(value):
    """YAML 单引号标量：内部单引号翻倍，反斜杠按字面处理（不像双引号那样转义）。"""
    return "'" + str(value).replace("'", "''") + "'"


def _log(msg):
    """追加一行到应用日志（失败静默：日志不可写不该让注入流程抛异常）。"""
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (time.strftime("%F %T"), msg))
    except Exception:
        pass


def _host_from_header(value):
    """从 Host 头取主机名：去掉端口，IPv6 字面量保留方括号。

    按 `:` 切分会把 `[::1]:9092` 切成 `[`（v1.2.3 排查时发现的既有 bug），
    所以必须先处理方括号形式。
    """
    v = (value or "").strip()
    if not v:
        return ""
    if v.startswith("["):                       # [::1]:9092 / [::1]
        end = v.find("]")
        if end != -1:
            return v[:end + 1]                  # 带方括号返回，拼 URL 时可直接用
        return v
    if v.count(":") == 1:                       # host:port
        return v.split(":")[0]
    return v                                    # 裸主机名 / 裸 IPv6（无端口）


def _is_loopback_host(host):
    h = (host or "").strip().lower().strip("[]")
    return h in ("localhost", "::1") or h.startswith("127.") or h.startswith("0.")


def _url_host(host):
    """放进 URL 的主机部分：IPv6 必须带方括号。"""
    h = (host or "").strip()
    if h.startswith("[") or h.count(":") == 0:
        return h
    return "[%s]" % h


def _top_block_range(lines, key_name):
    """定位顶层序列块 `key_name:` 的 [start, end) 行号；找不到返回 (None, None)。"""
    pat = re.compile(r"^%s\s*:" % re.escape(key_name))
    start = None
    for i, ln in enumerate(lines):
        if pat.match(ln):
            start = i + 1
            break
    if start is None:
        return (None, None)
    end = len(lines)
    for j in range(start, len(lines)):
        ln = lines[j]
        if ln.strip() == "" or ln.lstrip().startswith("#"):
            continue
        if ln[0] not in (" ", "\t"):      # 顶格行
            if re.match(r"-(\s|$)", ln):  # 顶格序列项：仍属于本块
                continue
            end = j
            break
    return (start, end)


def _rules_block_range(lines):
    """定位顶层 rules: 块的 [start, end) 行号；找不到返回 (None, None)。"""
    return _top_block_range(lines, "rules")


def _block_item_indent(lines, start, end):
    """块内既有序列项的缩进前缀（取第一个能看到的项）；没有项默认两空格。

    插入行必须与兄弟项同缩进：订阅顶格写 `- 规则` 时插一行 `  - 规则`
    会让 YAML 在同一序列里混用缩进，直接报 did not find expected key
    （1.2.1 装机实测：Miaogic 顶格 rules 被注入撑坏，校验闸门拦下）。
    """
    for j in range(start, end):
        m = re.match(r"^(\s*)-(\s|$)", lines[j])
        if m:
            return m.group(1)
    return "  "


def _unquote_yaml_scalar(val):
    s = (val or "").strip()
    if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
        return s[1:-1].replace("''", "'")
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        return s[1:-1]
    if " #" in s:
        s = s.split(" #", 1)[0].strip()
    return s


def _custom_proxy_group_block(indent, targets):
    lines = [
        indent + "- name: " + _yaml_path(CUSTOM_RULE_GROUP),
        indent + "  type: select",
        indent + "  proxies:",
    ]
    for t in targets:
        item = t if t in ("DIRECT", "REJECT") else _yaml_path(t)
        lines.append(indent + "    - " + item)
    return lines


def _ensure_custom_proxy_group(data):
    """确保 proxy-groups 中存在独立的「自定义规则」select 策略组（幂等）。"""
    lines = data.split("\n")
    # 兼容 proxy-groups: [] 空流式写法
    for i, ln in enumerate(lines):
        if re.match(r"^proxy-groups\s*:\s*\[\s*\]\s*(#.*)?$", ln):
            lines[i] = "proxy-groups:"
            break

    start, end = _top_block_range(lines, "proxy-groups")
    if start is None:
        block = ["proxy-groups:"] + _custom_proxy_group_block("  ", ["DIRECT", "REJECT"])
        insert_at = len(lines)
        for anchor in ("rules", "rule-providers"):
            a_start, _ = _top_block_range(lines, anchor)
            if a_start is not None:
                insert_at = a_start - 1
                break
        lines = lines[:insert_at] + block + lines[insert_at:]
        return "\n".join(lines)

    existing = []
    for ln in lines[start:end]:
        m = re.match(r"^\s*-\s*name\s*:\s*(.+)$", ln)
        if not m:
            m = re.match(r"^\s*-\s*\{[^}]*\bname\s*:\s*([^,}]+)", ln)
        if m:
            nm = _unquote_yaml_scalar(m.group(1))
            if nm and nm not in existing:
                existing.append(nm)

    if CUSTOM_RULE_GROUP in existing:
        return "\n".join(lines)

    targets = [nm for nm in existing if nm != CUSTOM_RULE_GROUP]
    for fallback in ("DIRECT", "REJECT"):
        if fallback not in targets:
            targets.append(fallback)
    indent = _block_item_indent(lines, start, end)
    block = _custom_proxy_group_block(indent, targets)
    lines = lines[:start] + block + lines[start:]
    return "\n".join(lines)


def inject_custom_rules(data):
    """把 custom-rules.txt 作为 type: file 的 rule-provider 注入配置文本，并确保独立「自定义规则」策略组（幂等）。

    只在 YAML 结构允许的位置插入列表项，并且**跟随块内既有项的缩进**：
      - 有 rules: 块 → 插到块内 MATCH 兜底之前（没有 MATCH 就插到块尾）
      - 没有 rules: 块 → 新建一个 rules: 块
    否则会产生「没有父键的列表项」，配置直接加载失败。

    顺序与不变式：先确保 `custom:` rule-provider 与 `CUSTOM_RULE_GROUP` 策略组就位，再插 RULE-SET 行——
    内核按名字找 rule-set 与策略组，provider 无法安全注入时，宁可整体不改，也绝不留悬空 RULE-SET。
    """
    if not os.path.isfile(CUSTOM_RULES_PATH) or os.path.getsize(CUSTOM_RULES_PATH) == 0:
        return data
    try:
        provider_ok = _ensure_custom_provider(data)
        if provider_ok is None:
            _log("inject_custom_rules: 无法安全注入 custom rule-provider，跳过本次注入（原配置不变）")
            return data
        data = _ensure_custom_proxy_group(provider_ok)
        lines = data.split("\n")
        # 兼容旧版：把历史写死的 `RULE-SET,custom,💬 Ai平台` 升级到独立「自定义规则」组
        upgraded = False
        for i, ln in enumerate(lines):
            for old_g in LEGACY_CUSTOM_RULE_GROUPS:
                old_entry = "RULE-SET,custom," + old_g
                if old_entry in ln and old_g != CUSTOM_RULE_GROUP:
                    lines[i] = ln.replace(old_entry, RULE_SET_CUSTOM)
                    upgraded = True
        if upgraded:
            data = "\n".join(lines)
        if "RULE-SET,custom" not in data:
            start, end = _rules_block_range(lines)
            if start is None:
                # 没有 rules: 段：连键一起建，避免悬空列表项
                while lines and lines[-1].strip() == "":
                    lines.pop()
                lines.append("rules:")
                lines.append(CUSTOM_RULE_INDENT + RULE_SET_CUSTOM)
            else:
                indent = _block_item_indent(lines, start, end)
                line = indent + "- " + RULE_SET_CUSTOM
                pos = end
                for j in range(start, end):
                    if lines[j].strip().startswith("- ") and "MATCH" in lines[j]:
                        pos = j
                        break
                lines.insert(pos, line)
            data = "\n".join(lines)
        return data if data.endswith("\n") else data + "\n"
    except Exception:
        return data


def _ensure_custom_provider(data):
    """确保 rule-providers 下存在 `custom:`（type: file）条目，幂等。

    返回新文本；已有 custom 时原样返回。识别不了块结构（顶格映射、
    流式写法等罕见形态）时返回 None——调用方据此整体跳过注入，
    宁可自定义规则这次不生效，也不留下指向不存在 rule-set 的 RULE-SET 行。
    """
    lines = data.split("\n")
    rp = None
    for i, ln in enumerate(lines):
        if re.match(r"^rule-providers\s*:", ln):
            rp = i
            break
    if rp is None:
        # 没有 rule-providers: 段：末尾整段新建（缩进用默认两空格）
        body = data.rstrip("\n") + "\nrule-providers:\n" + _custom_provider_block("  ")
        return body if body.endswith("\n") else body + "\n"

    # 扫描块成员：与首个缩进成员同缩进的「key:」才算一级成员
    members = []                     # [(indent, key), ...]
    for j in range(rp + 1, len(lines)):
        ln = lines[j]
        if ln.strip() == "" or ln.lstrip().startswith("#"):
            continue
        if not ln[0].isspace():
            if not members:
                # 键后第一个内容行就顶格：块为空或顶格映射（与「下一个顶层键」
                # 文本上无法区分）。顶格映射嵌两空格成员会被解析进上一个成员
                # 的值里——保守起见放弃注入。
                return None
            break                    # 正常块尾：遇到下一个顶层键
        m = re.match(r"^([ \t]+)([A-Za-z_][\w-]*)\s*:", ln)
        if not m:
            if not members:
                return None          # 首个内容行不是映射键（如 `- ` 序列）：不安全
            continue
        if not members or m.group(1) == members[0][0]:
            members.append((m.group(1), m.group(2)))
    item_indent = members[0][0] if members else "  "
    if any(k == "custom" for _i, k in members):
        return data                  # 已注入过（幂等）
    # 紧跟键行插入：rule-providers 是映射，成员顺序无关紧要
    block_lines = _custom_provider_block(item_indent).rstrip("\n").split("\n")
    out = "\n".join(lines[:rp + 1] + block_lines + lines[rp + 1:])
    return out if out.endswith("\n") else out + "\n"


def _custom_provider_block(indent):
    """custom rule-provider 的 YAML 文本块（成员缩进跟随 indent）。"""
    return (indent + "custom:\n" +
            indent + "  type: file\n" +
            indent + "  behavior: classical\n" +
            indent + "  format: text\n" +
            indent + "  path: " + _yaml_path(CUSTOM_RULES_PATH) + "\n")


def looks_like_clash_config(data):
    """粗校验订阅内容确实是 Clash/mihomo YAML（有顶层键且有节点来源）。"""
    if not re.search(r"(?m)^[A-Za-z_][\w-]*:", data):
        return False
    return bool(re.search(r"(?m)^(proxies|proxy-providers|proxy-groups):", data))


_GROUP_OR_BUILTIN_TYPES = frozenset({
    "Selector", "URLTest", "Fallback", "LoadBalance", "Relay",
    "Direct", "Reject", "RejectDrop", "Compatible", "Pass",
})


def count_nodes(data):
    """统计顶层 proxies: 段里的节点数（兼容块式、流式 `{name: ...}` 与顶格项）。"""
    in_block = False
    n = 0
    for ln in (data or "").splitlines():
        s = ln.strip()
        if not in_block:
            m_top = re.match(r"^proxies\s*:(.*)$", ln)
            if m_top:
                rest = m_top.group(1).strip()
                if rest.startswith("[") and not rest.startswith("[]"):
                    n += len(re.findall(r"\{\s*[^}]*?\bname\s*:", rest))
                in_block = True
            continue
        if ln and not ln[0].isspace() and not s.startswith("#"):
            if not re.match(r"^-\s*", ln):
                break
        if re.match(r"^\s*-\s*(?:\{\s*[^}]*?\b)?['\"]?name['\"]?\s*:", ln):
            n += 1
    return n


def _count_loaded_nodes_from_api(proxies_obj=None, providers_obj=None):
    """当节点来自 proxy-providers 或难以静态计数的 YAML 写法时，回读 Clash API 实际节点数。"""
    provs = providers_obj if providers_obj is not None else (clash_api("/providers/proxies") or {})
    prov_total = 0
    for prov in (provs.get("providers") or {}).values():
        vt = prov.get("vehicleType", prov.get("vehicle-type", ""))
        if vt in ("Compatible", "Direct"):
            continue
        prov_total += len(prov.get("proxies", []) or [])
    if prov_total > 0:
        return prov_total
    prx = proxies_obj if proxies_obj is not None else (clash_api("/proxies") or {})
    leaf = 0
    for info in (prx.get("proxies") or {}).values():
        if isinstance(info, dict) and info.get("type") not in _GROUP_OR_BUILTIN_TYPES:
            leaf += 1
    return leaf


def do_update_subscription(task=None):
    """拉取订阅 → 改写 → 校验 → 原子写入 → 热重载；失败保留原配置。"""
    def step(i, detail=""):
        if task:
            task.goto(i, detail)

    name, url = read_subscription_url()
    if not url:
        return {"ok": False, "message": "未配置订阅链接（subscription_url 不存在或为空）"}

    step(0, "拉取订阅…")
    try:
        raw = http_get(url, timeout=40, retries=1, max_bytes=MAX_SUB_BYTES,
                       headers={"User-Agent": "clash.meta", "Accept": "application/yaml"})
    except HttpError as e:
        return {"ok": False, "message": "拉取失败 %s" % e}
    except Exception as e:
        return {"ok": False, "message": "拉取失败: %s" % e}
    data = raw.decode("utf-8", errors="replace")
    if not data.strip():
        return {"ok": False, "message": "订阅返回为空"}
    if not looks_like_clash_config(data):
        head = data.lstrip()[:1]
        why = {"<": "返回的是 HTML（可能需要登录或被运营商拦截）",
               "{": "返回的是 JSON，不是 Clash YAML",
               "[": "返回的是 JSON 数组，不是 Clash YAML"}.get(head)
        if not why:
            why = ("缺少 proxies / proxy-providers / proxy-groups 顶层键"
                   "（Base64 节点列表不支持，需 Clash YAML）")
        return {"ok": False, "message": "订阅内容不是可用的 Clash/mihomo 配置：%s" % why}

    step(1, "强制 7890 / 9090 / allow-lan…")
    try:
        data = transform_subscription(data)
    except Exception as e:
        return {"ok": False, "message": "改写配置失败: %s" % e}

    step(2, "注入自定义规则…" if os.path.isfile(CUSTOM_RULES_PATH) else "无自定义规则")

    # 先落到 .new，校验通过才替换正式配置
    new_path = CONFIG_PATH + ".new"
    try:
        atomic_write(new_path, data)
    except Exception as e:
        cleanup_tmp(new_path)
        return {"ok": False, "message": "写入临时配置失败: %s" % e}

    step(3, "mihomo -t 校验…")
    ok_test, why = run_config_test(new_path)
    if not ok_test:
        cleanup_tmp(new_path)
        return {"ok": False, "message": "新配置校验未通过，已保留原配置：%s" % why,
                "nodes": count_nodes(data)}

    step(4, "写入并热重载…")
    backup = None
    if os.path.isfile(CONFIG_PATH):
        try:
            backup = CONFIG_PATH + ".prev"
            shutil.copy2(CONFIG_PATH, backup)
        except Exception:
            backup = None
    try:
        os.replace(new_path, CONFIG_PATH)
    except Exception as e:
        cleanup_tmp(new_path)
        return {"ok": False, "message": "替换配置失败: %s" % e}

    rok, rmsg = clash_api_strict("/configs?force=true", "PUT", {"path": CONFIG_PATH}, timeout=15)
    if not rok:
        if api_version() == "" and not _core_alive():
            # 内核本来就没在跑：配置已校验并落盘，下次启动自然生效
            cleanup_tmp(backup)
            nodes = count_nodes(data)
            return {"ok": True, "message": "配置已更新（%d 个节点），内核未运行，启动后生效" % nodes,
                    "nodes": nodes, "reloaded": False, "note": rmsg}
        if backup and os.path.isfile(backup):
            # 回滚：恢复旧配置并再次热重载
            try:
                os.replace(backup, CONFIG_PATH)
                clash_api_strict("/configs?force=true", "PUT", {"path": CONFIG_PATH}, timeout=15)
                rmsg = "%s（已回滚到原配置）" % rmsg
            except Exception as e:
                rmsg = "%s（回滚失败: %s）" % (rmsg, e)
        else:
            rmsg = "%s（新配置已保留在磁盘）" % rmsg
        return {"ok": False, "message": "配置已写入但热重载失败: %s" % rmsg,
                "nodes": count_nodes(data)}

    cleanup_tmp(backup)
    nodes = count_nodes(data)
    if nodes == 0:
        nodes = _count_loaded_nodes_from_api()
    msg = "订阅更新成功（%d 个节点）" % nodes
    if name:
        msg = "%s：%s" % (name, msg)
    return {"ok": True, "message": msg, "nodes": nodes, "reloaded": True}


def _core_alive():
    """托管内核或 PID 文件里的内核进程是否存活。"""
    if CORE_MANAGER is not None and CORE_MANAGER.is_running():
        return True
    try:
        with open(os.path.join(DATA_DIR, "mihomo.pid")) as f:
            pid = int(f.read().strip())
        if pid <= 0:
            return False
        if os.name == "nt":
            # Windows 下 os.kill(pid, 0) 会发送 CTRL_C_EVENT 到共享控制台，
            # 改用 OpenProcess + GetExitCodeProcess 只读查询存活状态。
            import ctypes
            k32 = ctypes.windll.kernel32
            h = k32.OpenProcess(0x1000, False, pid)
            if not h:
                return False
            try:
                code = ctypes.c_ulong(0)
                if not k32.GetExitCodeProcess(h, ctypes.byref(code)):
                    return False
                return code.value == 259  # STILL_ACTIVE
            finally:
                k32.CloseHandle(h)
        os.kill(pid, 0)
        return True
    except Exception:
        return False


def latest_release():
    """查询 mihomo 最新 release（失败抛 HttpError）。

    按平台 OS + 候选架构依次匹配 release 资产；全部落空时给出明确原因，
    而不是拿着一个不存在的 URL 去下载然后报「下载失败」。
    """
    info = http_get_json("%s/repos/%s/releases/latest" % (GH_API, MIHOMO_REPO),
                         timeout=15, retries=2)
    tag = (info.get("tag_name") or "").strip()
    if not tag:
        raise HttpError("未获取到最新版本号")
    assets = {a.get("name"): a for a in (info.get("assets") or []) if a.get("name")}
    cands = core_arch_candidates()
    os_n = core_os()
    machine = (platform.machine() or "?")
    for arch in cands:
        for exact in core_manager.core_asset_candidates(os_n, arch, tag):
            a = assets.get(exact)
            if a:
                url = a.get("browser_download_url") or ""
                if url and GH_BASE not in url:
                    # 镜像场景：换成配置的域，保留其余路径
                    url = GH_BASE + urllib.parse.urlparse(url).path
                return {"tag": tag, "version": tag.lstrip("v"), "os": os_n, "arch": arch,
                        "asset": exact, "url": url, "size": a.get("size") or 0,
                        "name": info.get("name") or tag, "machine": machine}
    if not assets:
        # 拿不到资产清单（限流 / 镜像 API 精简）：按命名规则拼 URL，失败再说
        arch = cands[0]
        exact = core_manager.core_asset_candidates(os_n, arch, tag)[0]
        return {"tag": tag, "version": tag.lstrip("v"), "os": os_n, "arch": arch,
                "asset": exact,
                "url": "%s/%s/releases/download/%s/%s" % (GH_BASE, MIHOMO_REPO, tag, exact),
                "size": 0, "name": info.get("name") or tag, "machine": machine}
    raise HttpError("上游 release %s 没有适配本机 %s/%s 的内核（已尝试 %s）"
                    % (tag, os_n, machine, "/".join(cands)))


# release 查询结果缓存：一次点击会先「检查」再「更新」，避免两次打 GitHub API（限流）
_RELEASE_CACHE = {"ts": 0.0, "rel": None}
_RELEASE_TTL = 90.0


def latest_release_cached(force=False):
    now = time.time()
    if not force and _RELEASE_CACHE["rel"] and now - _RELEASE_CACHE["ts"] < _RELEASE_TTL:
        return _RELEASE_CACHE["rel"]
    rel = latest_release()
    _RELEASE_CACHE["rel"] = rel
    _RELEASE_CACHE["ts"] = now
    return rel


def ver_tuple(v):
    """把版本号解析成可比较的元组；无法解析的片段按 0 处理。"""
    out = []
    for part in re.split(r"[.\-+]", normalize_version(v)):
        m = re.match(r"^(\d+)", part)
        out.append(int(m.group(1)) if m else 0)
    return tuple(out or [0])


def do_core_check(task=None):
    """只查版本，不下载。"""
    cur = core_version() or api_version()
    try:
        rel = latest_release_cached()
    except HttpError as e:
        code = getattr(e, "code", None)
        hint = "（GitHub API 限流，请稍后重试或改用代理）" if code == 403 else ""
        return {"ok": False, "message": "检查更新失败: %s%s" % (e, hint)}
    except Exception as e:
        return {"ok": False, "message": "检查更新失败: %s" % e}
    latest = rel["version"]
    behind = bool(cur) and ver_tuple(cur) < ver_tuple(latest)
    ahead = bool(cur) and ver_tuple(cur) > ver_tuple(latest)
    uptodate = bool(cur) and not behind
    if not cur:
        msg = "当前版本未知，最新 v%s" % latest
    elif uptodate and not ahead:
        msg = "已是最新版本 v%s" % cur
    elif ahead:
        msg = "当前 v%s 高于上游 v%s（无需更新）" % (cur, latest)
    else:
        msg = "v%s → v%s" % (cur, latest)
    return {"ok": True, "current": cur, "latest": latest, "tag": rel["tag"],
            "arch": rel["arch"], "asset": rel["asset"], "url": rel["url"],
            "size": rel["size"], "uptodate": uptodate, "ahead": ahead,
            "message": msg}


def do_update_core(task=None):
    """内核热更新：查版本 → 下载 → 解压校验 → 原子替换 → 重启。任一步失败保留原内核。

    支持 Linux/macOS (.gz) 与 Windows (.zip)；若安装目录只读（桌面安装包），自动落盘到
    DATA_DIR/bin/ 并停用托管内核释放文件锁。下载源固定由服务端向 GitHub 查询得到。
    """
    global CORE_BIN

    def step(i, detail=""):
        if task:
            task.goto(i, detail)

    use_data_bin = core_manager.should_store_core_in_data_dir(CORE_BIN, DATA_DIR)
    dest_bin = core_manager.data_core_path(DATA_DIR) if use_data_bin else CORE_BIN
    if not dest_bin:
        return {"ok": False, "message": "未找到内核二进制，无法热更新"}

    step(0, "读取当前版本…")
    cur = core_version() or api_version()
    try:
        rel = latest_release_cached()
    except HttpError as e:
        code = getattr(e, "code", None)
        hint = "（GitHub API 限流，请稍后重试或改用代理）" if code == 403 else ""
        return {"ok": False, "message": "检查更新失败: %s%s" % (e, hint)}
    except Exception as e:
        return {"ok": False, "message": "检查更新失败: %s" % e}
    tag, new_ver, url = rel["tag"], rel["version"], rel["url"]
    if ver_tuple(cur) >= ver_tuple(new_ver):
        return {"ok": True, "message": "已是最新版本 v%s" % (cur or new_ver), "version": cur, "uptodate": True}

    is_zip = url.lower().endswith(".zip") or (rel.get("asset") or "").lower().endswith(".zip")
    tmp_archive = os.path.join(DATA_DIR, "mihomo.new.zip" if is_zip else "mihomo.new.gz")
    tmp_bin = os.path.join(DATA_DIR, "mihomo.new.exe" if core_os() == "windows" else "mihomo.new")
    cleanup_tmp(tmp_archive, tmp_bin)

    step(1, "下载 %s…" % rel["asset"])
    try:
        nbytes = http_download(url, tmp_archive, timeout=300, max_bytes=MAX_CORE_BYTES)
    except Exception as e:
        cleanup_tmp(tmp_archive, tmp_bin)
        return {"ok": False, "message": "下载失败: %s" % e}

    step(2, "解压并校验…")
    try:
        core_manager.extract_core_archive(tmp_archive, tmp_bin, is_zip=is_zip)
        out = subprocess.run([tmp_bin, "-v"], capture_output=True, text=True, timeout=15).stdout or ""
        if new_ver not in out:
            raise RuntimeError("解压后版本校验失败：%s" % out.strip()[:120])
    except Exception as e:
        cleanup_tmp(tmp_archive, tmp_bin)
        return {"ok": False, "message": "解压/校验失败: %s" % e}

    step(3, "原子替换二进制…")
    was_managed_running = bool(CORE_MANAGER is not None and CORE_MANAGER.is_running())
    if was_managed_running:
        # Windows 正在运行的 .exe 会锁文件；替换前先停托管进程
        CORE_MANAGER.stop()

    os.makedirs(os.path.dirname(os.path.abspath(dest_bin)), exist_ok=True)
    backup = dest_bin + ".bak"
    had_dest = os.path.isfile(dest_bin)
    try:
        cleanup_tmp(backup)
        if had_dest:
            os.rename(dest_bin, backup)
        try:
            shutil.move(tmp_bin, dest_bin)
            try:
                os.chmod(dest_bin, 0o755)
            except OSError:
                pass
        except Exception:
            if had_dest and os.path.isfile(backup) and not os.path.isfile(dest_bin):
                os.rename(backup, dest_bin)
            raise
    except Exception as e:
        cleanup_tmp(tmp_archive, tmp_bin)
        if had_dest and os.path.isfile(backup) and not os.path.isfile(dest_bin):
            try:
                os.rename(backup, dest_bin)
            except OSError:
                pass
        if was_managed_running and CORE_MANAGER is not None:
            CORE_MANAGER.start(wait_seconds=15)
        return {"ok": False, "message": "替换失败: %s" % e}

    # 校验新内核可执行；不行就回滚
    verify = core_version(bin_path=dest_bin)
    if verify != new_ver:
        try:
            cleanup_tmp(dest_bin)
            if had_dest and os.path.isfile(backup):
                os.rename(backup, dest_bin)
        except OSError:
            pass
        cleanup_tmp(tmp_archive)
        if was_managed_running and CORE_MANAGER is not None:
            CORE_MANAGER.start(wait_seconds=15)
        return {"ok": False, "message": "新内核无法运行（检测到 v%s），已回滚到原内核" % (verify or "?")}
    CORE_BIN = dest_bin
    cleanup_tmp(backup, tmp_archive, tmp_bin)

    step(4, "重启内核进程…")
    hint = ""
    if CORE_MANAGER is not None:
        ok_start, start_msg = CORE_MANAGER.start(wait_seconds=20)
        hint = "内核已重启" if ok_start else ("重启失败: %s" % start_msg)
        if ok_start and not _wait_core_ready(new_ver, 30):
            hint = "内核已重启，但状态 API 尚未就绪（稍后刷新状态页）"
    else:
        main_sh = find_main_script()
        if main_sh:
            try:
                subprocess.Popen(["bash", main_sh, "restart"],
                                 stdout=open(os.path.join(DATA_DIR, "mihomo.log"), "a"),
                                 stderr=subprocess.STDOUT, cwd=APP_DIR)
                hint = "内核已重启"
                if not _wait_core_ready(new_ver, 45):
                    hint = "内核已重启，但状态 API 尚未就绪（稍后刷新状态页）"
            except Exception as e:
                hint = "已替换二进制，但自动重启失败（%s），请重启应用" % e
        else:
            hint = "已替换二进制，请重启应用后生效"

    return {"ok": True, "message": "v%s → v%s 更新完成（%s，%s）%s" % (
        cur or "?", new_ver, rel["arch"], _human(nbytes), hint), "version": new_ver}


def _wait_core_ready(want_ver, seconds):
    end = time.time() + seconds
    while time.time() < end:
        if api_version() == want_ver:
            return True
        time.sleep(1.5)
    return api_version() == want_ver


def _human(n):
    try:
        n = float(n)
    except Exception:
        return str(n)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return "%.1f%s" % (n, unit) if unit != "B" else "%dB" % int(n)
        n /= 1024.0
    return "%dB" % int(n)


def _proxy_opener(proxy_url):
    """走指定代理的 opener（直连失败时的兜底通道），只认我们给的这一个代理。

    urllib 会按 no_proxy / 系统「本地地址不走代理」设置绕过本机地址；真实下载
    目标是 github.com 一类外部域名，不在绕过名单里，所以兜底确实生效。
    """
    return urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url}))


def _proxy_usable():
    """本机 mixed 端口是否可能可用：内核进程在，或状态 API 已有应答。"""
    return _core_alive() or bool(api_version())


def panel_proxy_url():
    """面板下载兜底用的代理地址（默认为本机 mixed 端口，可用环境变量覆盖）。"""
    return os.environ.get("MIHOMO_PANEL_PROXY") or "http://127.0.0.1:%s" % PROXY_PORT


def http_download_panel(url, dest, timeout=300, max_bytes=None):
    """下载面板包：先直连，失败再走本机 mixed 端口（7890）兜底。

    返回 (字节数, 实际使用的通道)。两条路都失败时抛最后一次异常。
    max_bytes 必须在调用时读全局值 —— 写成默认参数会在定义时冻结，
    测试与运维都改不动上限。
    """
    max_bytes = max_bytes or MAX_PANEL_BYTES
    last = None
    for label, proxy in (("direct", None), ("proxy", panel_proxy_url())):
        if proxy and not _proxy_usable():
            continue          # 内核没跑，代理兜底必然失败，直接跳过
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            if proxy:
                target = _proxy_opener(proxy).open(req, timeout=timeout)
            else:
                target = urllib.request.urlopen(req, timeout=timeout)
            got = _stream_to_file(target, dest, max_bytes)
            return got, label
        except HttpError:
            # 体积上限这类策略拒绝：换通道拿到的也是同一个文件，重试毫无意义；
            # 继续走兜底通道只会让它的连接错误覆盖真实原因，用户看到
            # 「下载失败: Connection refused」而不是「超过大小上限」（1.2.2 CI 实测）。
            cleanup_tmp(dest)
            raise
        except Exception as e:
            last = e
            cleanup_tmp(dest)
            continue
    raise (last if isinstance(last, HttpError) else HttpError("下载失败: %s" % last))


def _stream_to_file(resp, dest, max_bytes):
    """流式写盘（.part → 原子改名），带体积上限。"""
    part = dest + ".part"
    got = 0
    try:
        with resp, open(part, "wb") as f:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                got += len(chunk)
                if got > max_bytes:
                    raise HttpError("下载超过大小上限 %d 字节" % max_bytes)
                f.write(chunk)
            f.flush()
            os.fsync(f.fileno())
        os.replace(part, dest)
        return got
    finally:
        cleanup_tmp(part)


# 面板 release 查询缓存（与内核更新同样：一次点击会先「检查」再「更新」）
_PANEL_RELEASE_CACHE = {"ts": 0.0, "rel": None}
_PANEL_RELEASE_TTL = 90.0


def panel_seed_dir():
    """随包分发的面板文件目录（安装即用，不必等联网下载）。

    MIHOMO_PANEL_DIST 可显式指定（打包/测试用），否则按随包布局找。
    """
    cands = []
    env = (os.environ.get("MIHOMO_PANEL_DIST") or "").strip()
    if env:
        cands.append(env)
    # fnOS 安装后随包文件可能在 APP_DIR 或其 target/ 子目录（与内核二进制同规则）
    parent = os.path.dirname(APP_DIR)
    cands += [os.path.join(APP_DIR, "panel-dist"),
              os.path.join(APP_DIR, "target", "panel-dist"),
              os.path.join(parent, "panel-dist"),
              os.path.join(parent, "target", "panel-dist")]
    for fd in core_manager._frozen_search_dirs():
        cands.append(os.path.join(fd, "panel-dist"))
    for cand in cands:
        if cand and os.path.isfile(os.path.join(cand, "index.html")):
            return cand
    return None


def seed_panel_files(force=False):
    """把随包的面板静态文件复制进 UI_DIR（目录已有内容则跳过）。

    返回 (copied, message)。内核的自动下载只在目录为空时触发，所以这一步
    同时避免了首次启动去联网拉面板。
    """
    if not force and os.path.isdir(UI_DIR) and os.listdir(UI_DIR):
        return (False, "面板目录已有文件")
    src = panel_seed_dir()
    if not src:
        return (False, "安装包内没有 panel-dist（面板需联网安装）")
    tmp = UI_DIR + ".seed"
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        shutil.copytree(src, tmp)
        if not os.path.isfile(os.path.join(tmp, "index.html")):
            return (False, "随包面板缺少 index.html")
        if os.path.isdir(UI_DIR):
            shutil.rmtree(UI_DIR, ignore_errors=True)
        os.makedirs(os.path.dirname(UI_DIR), exist_ok=True)
        os.rename(tmp, UI_DIR)
    except Exception as e:
        shutil.rmtree(tmp, ignore_errors=True)
        return (False, "复制随包面板失败: %s" % e)
    # 随包版本由打包时写入的 .panel-version 记录
    ver = ""
    try:
        with open(os.path.join(src, ".panel-version"), encoding="utf-8") as f:
            ver = normalize_version(f.read().strip())
    except Exception:
        ver = ""
    if ver:
        try:
            atomic_write(UI_VERSION_PATH, ver + "\n")
        except Exception:
            pass
    ensure_panel_home_button()
    return (True, "已装入随包面板%s" % ("（v%s）" % ver if ver else ""))


# ── 面板内「返回状态页」浮钮 ──────────────────────────────
# 桌面图标直接进面板（app/ui/config 的 url 指 :9092/ui/，由状态页 302 到内核
# /ui/）之后，面板自身没有回维护页（状态页）的路：fnOS 桌面窗口里跳过去就
# 出不来，也不需要再靠独立 metacubexd-fnos fpk 做快捷方式了。
#
# 注入点选 config.js 而不是 index.html：上游 PWA 的 sw.js 把 index.html 放进了
# precache（revision 就是它的 md5），改磁盘上的 index.html 缓存不会失效，
# 浮钮会被旧缓存吞掉；config.js 不在 precache 清单里、每次进面板都同步执行，
# 而且本就是上游设计给用户改的运行时配置文件。SPA 各页面复用同一个
# index.html 壳，所以注入一次全站生效。
PANEL_HOME_BEGIN = "/* mihomo-core:home-link begin */"
PANEL_HOME_END = "/* mihomo-core:home-link end */"

# 段首的分号不能省：上游 config.js 以「}」结尾且无分号，直接接
# 「(function(){…})()」会被解析成函数调用（headless Chrome 实测
# Uncaught TypeError），整段浮钮静默失效。
PANEL_HOME_JS = """%s
;(function () {
  var HOME = 'http://' + (location.hostname || '127.0.0.1') + ':%d/';
  try {
    if (window.__MIHOMO_STATUS_PROXY__ || String(location.port || '') !== '%s') {
      var hp = location.pathname || '/';
      var uiPos = hp.indexOf('/ui');
      var orig = location.origin || (location.protocol + '//' + location.host);
      HOME = orig + (uiPos >= 0 ? hp.slice(0, uiPos) : '') + '/';
    }
  } catch (e) {}
  try {
    var u = new URL(location.href);
    if (u.searchParams.has('utm_v')) {
      u.searchParams.delete('utm_v');
      history.replaceState(history.state, '', u.pathname + u.search + u.hash);
    }
  } catch (e) {}
  // 样式全部走面板自己的 DaisyUI v5 主题变量（--color-base-100/200、
  // --color-base-content、--color-primary）：浅色/深色/自定义主题自动贴合。
  // 桌面端（>=1024px）使用实底卡片色 + 外推安全边距避开右侧滚动条与边线，
  // 窄屏 / fnOS iframe（<1024px）自动停靠进顶部标题栏，彻底避开底部导航栏与卡片角。
  var CSS = [
    '#mihomo-core-home{position:fixed;right:calc(28px + env(safe-area-inset-right,0px));',
    'bottom:calc(20px + env(safe-area-inset-bottom,0px));z-index:2147483647;',
    'display:inline-flex;align-items:center;gap:6px;height:34px;padding:0 14px 0 11px;',
    'border-radius:999px;font:500 13px/1 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Noto Sans",sans-serif;',
    'letter-spacing:.2px;text-decoration:none;white-space:nowrap;cursor:grab;user-select:none;touch-action:none;',
    'color:var(--color-base-content,#18181b);',
    'background:var(--color-base-100,#ffffff);',
    'border:1px solid rgba(128,128,128,.22);',
    'border-color:color-mix(in srgb,var(--color-base-content,#18181b) 16%%,transparent);',
    'box-shadow:0 4px 16px rgba(0,0,0,.12),0 1px 3px rgba(0,0,0,.08);',
    'transition:transform .18s ease,box-shadow .18s ease,background-color .18s ease,border-color .18s ease,color .18s ease;}',
    '#mihomo-core-home[data-dragging="1"]{cursor:grabbing;transition:none;transform:scale(1.03);',
    'box-shadow:0 10px 26px rgba(0,0,0,.22),0 2px 8px rgba(0,0,0,.12);}',
    '#mihomo-core-home:hover{',
    'background:var(--color-base-200,#f4f4f5);',
    'background:color-mix(in srgb,var(--color-primary,#605dff) 10%%,var(--color-base-200,#f4f4f5));',
    'border-color:color-mix(in srgb,var(--color-primary,#605dff) 52%%,transparent);',
    'transform:translateY(-1px);',
    'box-shadow:0 6px 20px rgba(0,0,0,.16),0 2px 6px rgba(0,0,0,.08);}',
    '#mihomo-core-home:hover svg.mh-arrow{color:var(--color-primary,#605dff);transform:translateX(-2px);}',
    '#mihomo-core-home:hover svg.mh-grip{color:var(--color-primary,#605dff);opacity:.85;}',
    '#mihomo-core-home:active{transform:translateY(0);box-shadow:0 2px 6px rgba(0,0,0,.10);}',
    '#mihomo-core-home:focus-visible{outline:2px solid var(--color-primary,#605dff);outline-offset:2px;}',
    '#mihomo-core-home svg.mh-arrow{width:16px;height:16px;flex:0 0 auto;stroke:currentColor;fill:none;stroke-width:2;stroke-linecap:round;stroke-linejoin:round;transition:transform .18s ease,color .18s ease;}',
    '#mihomo-core-home svg.mh-grip{width:10px;height:14px;flex:0 0 auto;fill:currentColor;stroke:none;opacity:.45;margin-right:-1px;transition:opacity .18s ease,color .18s ease;}',
    '#mihomo-core-home[data-place="header"]{z-index:55;top:var(--mh-top,12px);bottom:auto;right:var(--mh-right,92px);',
    'height:32px;padding:0 11px 0 9px;border-radius:8px;font-size:12.5px;gap:5px;',
    'background:var(--color-base-200,#f4f4f5);',
    'border-color:var(--sidebar-border,color-mix(in srgb,var(--color-base-content,#18181b) 14%%,transparent));',
    'box-shadow:none;}',
    '#mihomo-core-home[data-place="header"] svg.mh-grip{display:none;}',
    '#mihomo-core-home[data-place="header"]:hover{transform:none;box-shadow:none;',
    'background:var(--color-base-100,#ffffff);',
    'border-color:color-mix(in srgb,var(--color-primary,#605dff) 48%%,transparent);}',
    '#mihomo-core-home[data-compact="1"]{width:32px;padding:0;justify-content:center;}',
    '#mihomo-core-home[data-compact="1"] span{display:none;}',
    '@media (min-width:1024px){',
    '.drawer-content > .flex-1 > .flex-1 > .overflow-y-auto,',
    '.drawer-content > .flex-1 > .flex-1 > * > .overflow-y-auto{padding-bottom:68px;}}',
    '@media (prefers-reduced-motion:reduce){#mihomo-core-home,#mihomo-core-home svg{transition:none;}}'
  ].join('');
  var POS_KEY = 'mihomo-core-home-pos';
  var rafId = 0, ro = null, roTarget = null, suppressClick = false;
  function readSavedPos() {
    try {
      var raw = localStorage.getItem(POS_KEY);
      if (!raw) return null;
      var p = JSON.parse(raw);
      if (p && typeof p.left === 'number' && typeof p.top === 'number') return p;
    } catch (e) {}
    return null;
  }
  function savePos(left, top) {
    try { localStorage.setItem(POS_KEY, JSON.stringify({left: Math.round(left), top: Math.round(top)})); } catch (e) {}
  }
  function clearPos() {
    try { localStorage.removeItem(POS_KEY); } catch (e) {}
  }
  function clampPos(a, left, top) {
    var rect = a.getBoundingClientRect();
    var w = rect.width || 90, h = rect.height || 34;
    var maxL = Math.max(8, (window.innerWidth || 800) - w - 8);
    var maxT = Math.max(8, (window.innerHeight || 600) - h - 8);
    return {
      left: Math.min(maxL, Math.max(8, left)),
      top: Math.min(maxT, Math.max(8, top))
    };
  }
  function applyCustomPos(a, left, top) {
    var c = clampPos(a, left, top);
    a.removeAttribute('data-place');
    a.removeAttribute('data-compact');
    a.setAttribute('data-dragged', '1');
    a.style.left = Math.round(c.left) + 'px';
    a.style.top = Math.round(c.top) + 'px';
    a.style.right = 'auto';
    a.style.bottom = 'auto';
    return c;
  }
  function resetCustomPos(a) {
    clearPos();
    a.removeAttribute('data-dragged');
    a.style.left = '';
    a.style.top = '';
    a.style.right = '';
    a.style.bottom = '';
    syncPlace();
  }
  function syncPlace() {
    rafId = 0;
    var a = document.getElementById('mihomo-core-home');
    if (!a) return;
    var saved = readSavedPos();
    if (saved) {
      applyCustomPos(a, saved.left, saved.top);
      return;
    }
    a.removeAttribute('data-dragged');
    a.style.left = '';
    a.style.top = '';
    a.style.right = '';
    a.style.bottom = '';
    var hdr = document.querySelector('.drawer-content > header');
    var hr = hdr ? hdr.getBoundingClientRect() : null;
    if (hr && hr.height > 0) {
      var ml = hdr.querySelector('.ml-auto');
      if (ro && ml && ml !== roTarget) {
        try {
          if (roTarget) ro.unobserve(roTarget);
          ro.observe(ml);
          roTarget = ml;
        } catch (e) {}
      }
      var mr = ml ? ml.getBoundingClientRect() : null;
      var logo = hdr.querySelector('.min-w-0');
      var lr = logo ? logo.getBoundingClientRect() : null;
      var rightPx = mr ? Math.max(8, Math.round(window.innerWidth - mr.left + 8)) : 92;
      var topPx = Math.round(hr.top + (hr.height - 32) / 2);
      var avail = (mr && lr) ? (mr.left - lr.right - 16) : 200;
      a.setAttribute('data-place', 'header');
      a.style.setProperty('--mh-top', topPx + 'px');
      a.style.setProperty('--mh-right', rightPx + 'px');
      if (avail < 96) a.setAttribute('data-compact', '1');
      else a.removeAttribute('data-compact');
    } else {
      a.removeAttribute('data-place');
      a.removeAttribute('data-compact');
    }
  }
  function bindDrag(a) {
    var active = false, moved = false, startX = 0, startY = 0, baseL = 0, baseT = 0, pid = null;
    a.addEventListener('dragstart', function (e) { e.preventDefault(); });
    a.addEventListener('pointerdown', function (e) {
      if (e.button && e.button !== 0) return;
      active = true; moved = false; pid = e.pointerId;
      startX = e.clientX; startY = e.clientY;
      var r = a.getBoundingClientRect();
      baseL = r.left; baseT = r.top;
      if (a.setPointerCapture && pid != null) { try { a.setPointerCapture(pid); } catch (ex) {} }
    });
    window.addEventListener('pointermove', function (e) {
      if (!active || (pid != null && e.pointerId != null && e.pointerId !== pid)) return;
      var dx = e.clientX - startX, dy = e.clientY - startY;
      if (!moved && Math.hypot(dx, dy) > 5) {
        moved = true;
        a.setAttribute('data-dragging', '1');
      }
      if (moved) {
        e.preventDefault();
        applyCustomPos(a, baseL + dx, baseT + dy);
      }
    });
    function finishDrag(e) {
      if (!active || (pid != null && e.pointerId != null && e.pointerId !== pid)) return;
      active = false;
      a.removeAttribute('data-dragging');
      if (a.releasePointerCapture && pid != null) { try { a.releasePointerCapture(pid); } catch (ex) {} }
      pid = null;
      if (moved) {
        suppressClick = true;
        var c = applyCustomPos(a, baseL + (e.clientX - startX), baseT + (e.clientY - startY));
        savePos(c.left, c.top);
        setTimeout(function () { suppressClick = false; }, 120);
      }
    }
    window.addEventListener('pointerup', finishDrag);
    window.addEventListener('pointercancel', function (e) {
      if (!active || (pid != null && e.pointerId != null && e.pointerId !== pid)) return;
      active = false;
      pid = null;
      a.removeAttribute('data-dragging');
    });
    a.addEventListener('click', function (e) {
      if (suppressClick) {
        e.preventDefault();
        e.stopPropagation();
        suppressClick = false;
      }
    });
    a.addEventListener('contextmenu', function (e) {
      if (readSavedPos() || a.getAttribute('data-dragged') === '1') {
        e.preventDefault();
        resetCustomPos(a);
      }
    });
  }
  function scheduleSync() {
    if (!rafId && typeof requestAnimationFrame === 'function') {
      rafId = requestAnimationFrame(syncPlace);
    }
  }
  function mount() {
    if (document.getElementById('mihomo-core-home')) { syncPlace(); return; }
    if (!document.getElementById('mihomo-core-home-style')) {
      var st = document.createElement('style');
      st.id = 'mihomo-core-home-style';
      st.textContent = CSS;
      (document.head || document.documentElement).appendChild(st);
    }
    var a = document.createElement('a');
    a.id = 'mihomo-core-home';
    a.href = HOME;
    a.draggable = false;
    a.title = 'Mihomo Core 状态页（可拖拽移动位置，右键恢复默认停靠）';
    a.setAttribute('aria-label', '返回 Mihomo Core 状态页');
    a.innerHTML = '<svg class="mh-grip" viewBox="0 0 10 16" aria-hidden="true"><circle cx="2.5" cy="3" r="1.3"/><circle cx="7.5" cy="3" r="1.3"/><circle cx="2.5" cy="8" r="1.3"/><circle cx="7.5" cy="8" r="1.3"/><circle cx="2.5" cy="13" r="1.3"/><circle cx="7.5" cy="13" r="1.3"/></svg><svg class="mh-arrow" xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" aria-hidden="true"><path d="M19 12H5"/><path d="M12 19l-7-7 7-7"/></svg><span>状态页</span>';
    document.body.appendChild(a);
    bindDrag(a);
    if (typeof ResizeObserver !== 'undefined') {
      ro = new ResizeObserver(scheduleSync);
      ro.observe(document.documentElement);
    }
    syncPlace();
    setTimeout(syncPlace, 250);
    setTimeout(syncPlace, 1000);
    window.addEventListener('resize', scheduleSync);
    window.addEventListener('hashchange', scheduleSync);
    window.addEventListener('popstate', scheduleSync);
  }
  if (document.body) mount();
  else document.addEventListener('DOMContentLoaded', mount);
})();
%s""" % (PANEL_HOME_BEGIN, PORT, API_PORT, PANEL_HOME_END)


# 通过状态页(:9092)同源反代访问 /ui/ 时追加到 config.js 尾部：
# 在未设置或混合内容/回环地址场景下，将 defaultBackendURL 指向同源 /_api，
# 使外网 HTTPS（FN Connect / 反向代理）与 fnOS 桌面容器都能直连内核 API 与 WebSocket。
PROXY_CONFIG_TAIL = r"""
;(function () {
  if (typeof window === 'undefined' || !window.location) return;
  var p = window.location.pathname || '/';
  var idx = p.indexOf('/ui');
  var prefix = idx >= 0 ? p.slice(0, idx) : '';
  var origin = window.location.origin || (window.location.protocol + '//' + window.location.host);
  var apiUrl = origin + prefix + '/_api';
  var cfg = window.__METACUBEXD_CONFIG__ = window.__METACUBEXD_CONFIG__ || {};
  var cur = String(cfg.defaultBackendURL || '');
  var isHttps = window.location.protocol === 'https:';
  if (!cur || (isHttps && cur.indexOf('http://') === 0) ||
      /^https?:\/\/(?:127\.0\.0\.1|localhost|\[::1\])(?::\d+)?(?:\/|$)/i.test(cur)) {
    cfg.defaultBackendURL = apiUrl;
  }
})();
"""


def _panel_home_tag():
    """返回浮钮脚本的内容指纹，用于给 config.js / 跳转入口破缓存。"""
    return hashlib.md5(PANEL_HOME_JS.encode("utf-8")).hexdigest()[:8]


def ensure_panel_home_button():
    """给面板的 config.js 补「返回状态页」浮钮，并给 index.html / sw.js 破缓存（幂等）。

    返回 (changed, message)。面板文件不在（还没装）时静默跳过——
    装配与更新流程会在文件就位后再调一次。
    """
    cfg = os.path.join(UI_DIR, "config.js")
    if not os.path.isdir(UI_DIR) or not os.path.isfile(cfg):
        return (False, "面板无 config.js，跳过状态页浮钮")
    try:
        with open(cfg, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except Exception as e:
        return (False, "读取 config.js 失败: %s" % e)
    want = PANEL_HOME_JS
    changed = False
    if want not in text:
        # 端口改过（MIHOMO_STATUS_PORT）时旧段里的地址已失效：切除后重写
        stripped = text
        if PANEL_HOME_BEGIN in stripped:
            pat = re.compile(re.escape(PANEL_HOME_BEGIN) + r".*?" + re.escape(PANEL_HOME_END),
                             re.S)
            stripped = pat.sub("", stripped)
            stripped = re.sub(r"\n{3,}", "\n\n", stripped)
        new = stripped.rstrip("\n") + "\n" + want + "\n"
        try:
            atomic_write(cfg, new)
        except Exception as e:
            return (False, "写入 config.js 失败: %s" % e)
        changed = True
    # 内核 /ui FileServer 不发 Cache-Control: no-cache，浏览器会按 Last-Modified
    # 长期缓存 config.js 与 index.html；给 script src 加 ?v=<tag> 并同步 sw.js
    # 里 ./ 的 revision，确保升级后普通刷新也能立刻拿到新版浮钮。
    tag = _panel_home_tag()
    html_pat = re.compile(r'(<script\b[^>]*\bsrc=)(["\'])config\.js(?:\?v=[0-9a-f]+)?\2', re.I)
    index_md5 = None
    for name in ("index.html", "200.html", "404.html"):
        hp = os.path.join(UI_DIR, name)
        if not os.path.isfile(hp):
            continue
        try:
            with open(hp, encoding="utf-8", errors="replace") as f:
                htext = f.read()
        except Exception:
            continue
        hnew = html_pat.sub(r'\g<1>\g<2>config.js?v=%s\g<2>' % tag, htext)
        if hnew != htext:
            try:
                atomic_write(hp, hnew)
                changed = True
                htext = hnew
            except Exception:
                pass
        if name == "index.html":
            index_md5 = hashlib.md5(htext.encode("utf-8")).hexdigest()
    swp = os.path.join(UI_DIR, "sw.js")
    if index_md5 and os.path.isfile(swp):
        try:
            with open(swp, encoding="utf-8", errors="replace") as f:
                sw_text = f.read()
            sw_pat = re.compile(r'(url\s*:\s*(["\x27`])\./\2\s*,\s*revision\s*:\s*)(["\x27`])[0-9a-f]+\3')
            sw_new = sw_pat.sub(r'\g<1>\g<3>%s\g<3>' % index_md5, sw_text)
            if sw_new != sw_text:
                atomic_write(swp, sw_new)
                changed = True
        except Exception:
            pass
    if not changed:
        return (False, "状态页浮钮已就位")
    return (True, "已注入面板状态页浮钮")


def panel_download_url():
    """内核自动下载面板用的固定链接（latest 形式，镜像场景走 GH_BASE）。

    内核只在面板目录为空时下载它，所以不需要钉版本；我们自己的更新流程
    始终按 release API 查到的具体 tag 下载。
    """
    return "%s/%s/releases/latest/download/%s" % (GH_BASE, PANEL_REPO, PANEL_ASSET)


def panel_release():
    """查询 MetaCubeXD 最新 release 的 compressed-dist.tgz（失败抛 HttpError）。"""
    info = http_get_json("%s/repos/%s/releases/latest" % (GH_API, PANEL_REPO),
                         timeout=15, retries=2)
    tag = (info.get("tag_name") or "").strip()
    if not tag:
        raise HttpError("未获取到面板最新版本号")
    url = ""
    size = 0
    for a in (info.get("assets") or []):
        if (a.get("name") or "") == PANEL_ASSET:
            url = a.get("browser_download_url") or ""
            size = a.get("size") or 0
            break
    if not url:
        # 拿不到资产清单（限流 / 镜像精简）：按固定命名拼 URL
        url = "%s/%s/releases/download/%s/%s" % (GH_BASE, PANEL_REPO, tag, PANEL_ASSET)
    elif GH_BASE not in url:
        url = GH_BASE + urllib.parse.urlparse(url).path
    return {"tag": tag, "version": normalize_version(tag), "asset": PANEL_ASSET,
            "url": url, "size": size, "name": info.get("name") or tag}


def panel_release_cached(force=False):
    now = time.time()
    if not force and _PANEL_RELEASE_CACHE["rel"] and now - _PANEL_RELEASE_CACHE["ts"] < _PANEL_RELEASE_TTL:
        return _PANEL_RELEASE_CACHE["rel"]
    rel = panel_release()
    _PANEL_RELEASE_CACHE["rel"] = rel
    _PANEL_RELEASE_CACHE["ts"] = now
    return rel


def do_panel_check(task=None):
    """只查面板版本，不下载。"""
    cur = panel_version()
    try:
        rel = panel_release_cached()
    except HttpError as e:
        code = getattr(e, "code", None)
        hint = "（GitHub API 限流，请稍后重试或改用代理）" if code == 403 else ""
        return {"ok": False, "message": "检查面板更新失败: %s%s" % (e, hint)}
    except Exception as e:
        return {"ok": False, "message": "检查面板更新失败: %s" % e}
    latest = rel["version"]
    behind = bool(cur) and ver_tuple(cur) < ver_tuple(latest)
    uptodate = bool(cur) and not behind
    if not cur:
        msg = "面板未安装，最新 v%s" % latest if not panel_installed() \
            else "面板已安装但版本未知，最新 v%s" % latest
    elif uptodate:
        msg = "已是最新版本 v%s" % cur
    else:
        msg = "v%s → v%s" % (cur, latest)
    return {"ok": True, "current": cur, "latest": latest, "tag": rel["tag"],
            "asset": rel["asset"], "url": rel["url"], "size": rel["size"],
            "uptodate": uptodate, "installed": panel_installed(),
            "served": panel_served(), "message": msg}


def panel_installed():
    """面板静态文件是否已在位（有 index.html）。"""
    return os.path.isfile(os.path.join(UI_DIR, "index.html"))


_PANEL_SERVED_CACHE = {"ts": 0.0, "val": False}
_PANEL_SERVED_TTL = 10.0


def panel_served(timeout=4, force=False):
    """内核是否已挂载 /ui —— external-ui 路由只在内核启动时注册，热重载不会补上。

    状态页每 5 秒刷一次，这里做 10 秒缓存，避免内核离线时反复空等超时。
    """
    now = time.time()
    if not force and now - _PANEL_SERVED_CACHE["ts"] < _PANEL_SERVED_TTL:
        return _PANEL_SERVED_CACHE["val"]
    val = False
    try:
        req = urllib.request.Request(CLASH_API + PANEL_PATH, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            head = r.read(256).decode("utf-8", "replace").lower()
            val = r.status == 200 and ("<" in head or "doctype" in head)
    except Exception:
        val = False
    _PANEL_SERVED_CACHE["ts"] = now
    _PANEL_SERVED_CACHE["val"] = val
    return val


def panel_state():
    """面板三态汇总：版本 / 文件在位 / 内核已挂载。"""
    return {"version": panel_version(), "installed": panel_installed(),
            "served": panel_served()}


def panel_version():
    """已安装面板的版本（读 ui.version 标记；内核自动下载的面板没有标记，返回空）。"""
    try:
        with open(UI_VERSION_PATH, encoding="utf-8", errors="replace") as f:
            return normalize_version(f.read().strip())
    except Exception:
        return ""


def _read_config_text():
    try:
        with open(CONFIG_PATH, encoding="utf-8", errors="replace") as f:
            return f.read()
    except Exception:
        return ""


def external_ui_needed(data=None):
    """配置里是否已指向本应用的面板目录。返回 (要不要改, 新配置文本)。"""
    if data is None:
        data = _read_config_text()
    if not data:
        return (False, data)
    m = re.search(r"(?m)^external-ui[ \t]*:[ \t]*(.*)$", data)
    want = UI_DIRNAME
    have = (m.group(1).strip().strip("'\"") if m else "")
    if have == want:
        # 目录已指向本应用面板：只补 external-ui-url（缺失时），不触发重启
        url_want = panel_download_url()
        if re.search(r"(?m)^external-ui-url[ \t]*:", data):
            return (False, data)
        return (True, _force_top_key(data, "external-ui-url",
                                     "external-ui-url: %s" % url_want))
    new = _force_top_key(data, "external-ui", "external-ui: %s" % want)
    if not re.search(r"(?m)^external-ui-url[ \t]*:", new):
        new = _force_top_key(new, "external-ui-url",
                             "external-ui-url: %s" % panel_download_url())
    return (True, new)


def ensure_external_ui(write=True):
    """确保 config.yaml 挂上面板目录；改动时先 `mihomo -t` 校验再原子写入。

    返回 (changed, ok, message)。write=False 只报告要不要改。
    """
    data = _read_config_text()
    if not data:
        return (False, False, "config.yaml 不存在或不可读")
    changed, new = external_ui_needed(data)
    if not changed:
        return (False, True, "已配置 external-ui")
    if not write:
        return (True, True, "需要注入 external-ui")
    new_path = CONFIG_PATH + ".new"
    try:
        atomic_write(new_path, new)
    except Exception as e:
        cleanup_tmp(new_path)
        return (True, False, "写入临时配置失败: %s" % e)
    ok_test, why = run_config_test(new_path)
    if not ok_test:
        cleanup_tmp(new_path)
        return (True, False, "注入 external-ui 后校验未通过，保持原配置：%s" % why)
    try:
        os.replace(new_path, CONFIG_PATH)
    except Exception as e:
        cleanup_tmp(new_path)
        return (True, False, "替换配置失败: %s" % e)
    return (True, True, "已注入 external-ui（%s）" % why)


def _safe_extract_tgz(tgz_path, dest, max_total=None):
    """安全解压 tar.gz：拒绝越界路径与特殊文件，限制总量。

    与内核 component/updater 的 untgz 同口径（保留成员路径，不剥顶层目录），
    剥单顶层目录的工作交给 _panel_root_dir，行为与内核 moveDir 一致。
    """
    max_total = max_total or MAX_PANEL_BYTES * 4
    os.makedirs(dest, exist_ok=True)
    dest_root = os.path.normpath(dest)
    total = 0
    with tarfile.open(tgz_path, "r:gz") as tar:
        for member in tar:
            name = (member.name or "").replace("\\", "/")
            parts = [p for p in name.split("/") if p and p != "."]
            if name.startswith("/") or ".." in parts:
                raise HttpError("压缩包包含越界路径：%s" % member.name)
            target = os.path.normpath(os.path.join(dest, *parts)) if parts else dest_root
            # 归档根（"./"）会归到 dest 本身，那是合法的目录项，不算越界
            if target != dest_root and not target.startswith(dest_root + os.sep):
                raise HttpError("压缩包包含越界路径：%s" % member.name)
            if member.isdir():
                os.makedirs(target, exist_ok=True)
                continue
            if not member.isfile():
                continue          # 符号链接 / 设备 / FIFO：一律跳过
            total += member.size or 0
            if total > max_total:
                raise HttpError("解压后体积超过上限 %s" % _human(max_total))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            src = tar.extractfile(member)
            if src is None:
                continue
            with src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
    return total


def _panel_root_dir(path):
    """若解压结果只有一个顶层目录（如 dist/），返回它；否则返回原路径。"""
    try:
        entries = os.listdir(path)
    except OSError:
        return path
    if len(entries) == 1 and os.path.isdir(os.path.join(path, entries[0])) \
            and not os.path.isfile(os.path.join(path, "index.html")):
        return os.path.join(path, entries[0])
    return path


def _restart_core_and_wait(seconds=45):
    """重启内核（让 external-ui 路由生效），等 API 与 /ui 就绪。

    优先用内核自带的 `POST /restart`：它只 re-exec 内核自己，状态页进程不受影响，
    任务能正常跑完并返回结果。走 cmd/main restart 会把状态页一起停掉（stop 里
    包含 status.pid），进行中的请求就断了 —— 只作为兜底。

    返回 (api_ok, ui_ok, 说明)。
    """
    want = api_version()
    ok, msg = clash_api_strict("/restart", "POST", timeout=10)
    if not ok:
        if CORE_MANAGER is not None:
            ok_r, rmsg = CORE_MANAGER.restart(wait_seconds=min(20, seconds))
            if not ok_r:
                return (False, False, rmsg)
            msg = "已重启托管内核"
        else:
            main_sh = find_main_script()
            if not main_sh:
                return (False, False, "无法重启内核（/restart 不可用：%s；也未找到 cmd/main）" % msg)
            try:
                subprocess.Popen(["bash", main_sh, "restart"],
                                 stdout=open(os.path.join(DATA_DIR, "mihomo.log"), "a"),
                                 stderr=subprocess.STDOUT, cwd=APP_DIR)
                msg = "已通过 cmd/main restart 重启"
            except Exception as e:
                return (False, False, "重启内核失败: %s" % e)
    else:
        msg = "内核已自重启"
    api_ok = False
    end = time.time() + seconds
    while time.time() < end:
        cur = api_version()
        # 版本变化或进程换过都算起来了；空串说明还没就绪
        if cur:
            api_ok = True
            break
        time.sleep(1.5)
    ui_ok = panel_served(force=True, timeout=4) if api_ok else False
    for _ in range(6):
        if ui_ok:
            break
        time.sleep(1.5)
        ui_ok = panel_served(force=True, timeout=4)
    return (api_ok, ui_ok, msg if api_ok else "内核重启后状态 API 未就绪")


def do_update_panel(task=None):
    """安装 / 更新内置面板（MetaCubeXD）。

    查版本 → 下载 compressed-dist.tgz（直连失败走本机代理）→ 安全解压校验 →
    整目录原子替换 → 确保 config.yaml 挂了 external-ui → 若 /ui 未挂载则重启内核。
    任一步失败都保留原面板。
    """
    def step(i, detail=""):
        if task:
            task.goto(i, detail)

    step(0, "检查最新面板版本…")
    try:
        rel = panel_release_cached()
    except HttpError as e:
        code = getattr(e, "code", None)
        hint = "（GitHub API 限流，请稍后重试或改用代理）" if code == 403 else ""
        return {"ok": False, "message": "检查更新失败: %s%s" % (e, hint)}
    except Exception as e:
        return {"ok": False, "message": "检查更新失败: %s" % e}
    new_ver, url = rel["version"], rel["url"]
    cur = panel_version()
    if cur and ver_tuple(cur) >= ver_tuple(new_ver):
        served = panel_served()
        if served:
            return {"ok": True, "message": "已是最新版本 v%s" % cur,
                    "panel_version": cur, "uptodate": True}
        # 版本已是最新但内核没挂载 /ui（例如首次注入 external-ui）：继续走挂载流程

    step(1, "下载 %s…" % rel["asset"])
    tmp_tgz = os.path.join(DATA_DIR, "panel.new.tgz")
    tmp_dir = os.path.join(DATA_DIR, "panel.new")
    cleanup_tmp(tmp_tgz)
    shutil.rmtree(tmp_dir, ignore_errors=True)
    try:
        nbytes, channel = http_download_panel(url, tmp_tgz)
    except Exception as e:
        cleanup_tmp(tmp_tgz)
        return {"ok": False, "message": "下载失败: %s" % e}

    step(2, "解压并校验…")
    try:
        _safe_extract_tgz(tmp_tgz, tmp_dir)
        root = _panel_root_dir(tmp_dir)
        if not os.path.isfile(os.path.join(root, "index.html")):
            raise HttpError("解压后没找到 index.html，包内容不对")
    except Exception as e:
        cleanup_tmp(tmp_tgz)
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return {"ok": False, "message": "解压/校验失败: %s" % e}

    step(3, "替换面板文件…")
    old_dir = UI_DIR + ".old"
    shutil.rmtree(old_dir, ignore_errors=True)
    marker_new = UI_VERSION_PATH + ".new"
    try:
        if os.path.isdir(UI_DIR):
            os.rename(UI_DIR, old_dir)
        try:
            os.rename(root, UI_DIR)
        except Exception:
            if os.path.isdir(old_dir) and not os.path.isdir(UI_DIR):
                os.rename(old_dir, UI_DIR)       # 回滚
            raise
        atomic_write(marker_new, new_ver + "\n")
        os.replace(marker_new, UI_VERSION_PATH)
    except Exception as e:
        cleanup_tmp(tmp_tgz, marker_new)
        shutil.rmtree(UI_DIR, ignore_errors=True)
        if os.path.isdir(old_dir):
            try:
                os.rename(old_dir, UI_DIR)
            except OSError:
                pass
        return {"ok": False, "message": "替换失败: %s" % e}
    shutil.rmtree(old_dir, ignore_errors=True)
    # 单顶层目录布局时 root 是 tmp_dir 的子目录，搬走后 tmp_dir 会空着留下：
    # doctor 按名字（*.new）会把它报成残留临时文件，这里一并清掉
    shutil.rmtree(tmp_dir, ignore_errors=True)
    cleanup_tmp(tmp_tgz)

    step(4, "挂载 /ui 并回读版本…")
    ensure_panel_home_button()
    changed, cfg_ok, cfg_msg = ensure_external_ui()
    note = ""
    if not cfg_ok:
        if not os.path.isfile(CONFIG_PATH):
            # 还没有配置（内核没跑过）：文件已就位，等配置生成时再挂
            note = "config.yaml 尚不存在，external-ui 将在配置生成时一并写入"
        else:
            return {"ok": False, "message": "面板文件已就位，但配置注入失败：%s" % cfg_msg,
                    "panel_version": new_ver}
    elif not panel_served(force=True):
        if not _core_alive():
            note = "内核未运行，启动后即挂载 %s" % PANEL_PATH
        else:
            api_ok, ui_ok, hint = _restart_core_and_wait()
            if not api_ok:
                note = "%s；面板文件已就位，请在应用中心重启应用后生效" % hint
            elif not ui_ok:
                note = "内核已重启，但 /ui 尚未就绪（稍后刷新状态页）"
    ver = panel_version()
    msg = "面板 v%s 已%s（%s，%s）" % (ver or new_ver, "安装" if not cur else "更新",
                                     rel["asset"], _human(nbytes))
    if channel == "proxy":
        msg += "，经本机代理下载"
    if note:
        msg = "%s%s" % (msg, "（%s）" % note)
    return {"ok": True, "message": msg, "panel_version": ver or new_ver,
            "current": cur, "latest": new_ver, "served": panel_served(force=True),
            "config_changed": changed, "installed": True}


def tail_log(lines=200, max_bytes=262144):
    if not os.path.isfile(LOG_PATH):
        return {"ok": True, "lines": [], "path": LOG_PATH, "empty": True}
    try:
        size = os.path.getsize(LOG_PATH)
        with open(LOG_PATH, "rb") as f:
            if size > max_bytes:
                f.seek(size - max_bytes)
            raw = f.read().decode("utf-8", "replace")
        arr = raw.splitlines()
        return {"ok": True, "lines": arr[-int(lines):], "path": LOG_PATH,
                "truncated": size > max_bytes, "size": size}
    except Exception as e:
        return {"ok": False, "message": "%s" % e, "lines": []}


def apply_custom_rules(action, items):
    """增 / 删 / 覆盖自定义规则，返回 (结果 dict, HTTP 状态码)。

    action: 'add' | 'remove' | 'set'；items: 原始规则字符串列表。
    规则统一规范化 + 去重后原子写入 custom-rules.txt，再确保 provider 注入并热重载。
    """
    if action not in ("add", "remove", "set"):
        return ({"ok": False, "message": "未知 action：%s（add/remove/set）" % action}, 400)
    if isinstance(items, str):
        items = [items]
    items = list(items or [])

    rules = read_rules()
    if action == "set":
        norm = []
        seen = set()
        for it in items:
            r, err = normalize_rule(it)
            if err:
                return ({"ok": False, "message": err, "input": it}, 400)
            if r.lower() not in seen:
                seen.add(r.lower())
                norm.append(r)
        applied, rules = norm, norm
        changed = True
    else:
        norm = []
        for it in items:
            r, err = normalize_rule(it)
            if err:
                return ({"ok": False, "message": err, "input": it}, 400)
            norm.append(r)
        lowered = [r.lower() for r in rules]
        if action == "add":
            applied = []
            for r in norm:
                if r.lower() in lowered:
                    continue
                rules.append(r)
                lowered.append(r.lower())
                applied.append(r)
            changed = bool(applied)
        else:  # remove
            drop = set(r.lower() for r in norm)
            applied = [r for r in rules if r.lower() in drop]
            rules = [r for r in rules if r.lower() not in drop]
            changed = bool(applied)

    if not changed:
        return ({"ok": True, "message": "无变化", "applied": [], "count": len(rules),
                 "reloaded": True}, 200)

    try:
        write_rules(rules)
    except Exception as e:
        return ({"ok": False, "message": "写入规则文件失败: %s" % e}, 500)

    _ensure_provider_in_config()
    rok, rmsg = clash_api_strict("/configs?force=true", "PUT", {"path": CONFIG_PATH}, timeout=15)
    label = {"add": "规则已添加", "remove": "规则已删除", "set": "规则已覆盖"}[action]
    return ({"ok": True, "message": label, "applied": applied, "count": len(rules),
             "reloaded": rok, "reload_message": "" if rok else rmsg}, 200)


def _mask_url(url):
    """在带 API_KEY 且未鉴权的响应中遮蔽订阅 URL 里的敏感 query/token。"""
    if not url:
        return ""
    sp = urllib.parse.urlsplit(url)
    if sp.query:
        return "%s://%s%s?***" % (sp.scheme, sp.netloc, sp.path)
    return "%s://%s%s" % (sp.scheme, sp.netloc, sp.path[:16] + ("…" if len(sp.path) > 16 else ""))


def save_subscription_url(url, name=""):
    """校验并原子写入 subscription_url，返回 (ok, message, clean_name, clean_url)。"""
    clean_url = re.sub(r"\s+", "", (url or "").replace("\r", ""))
    if not clean_url:
        return (False, "订阅链接不能为空", "", "")
    if not re.match(r"^https?://", clean_url, re.I):
        return (False, "订阅链接必须以 http:// 或 https:// 开头", "", "")
    if len(clean_url) > 2000:
        return (False, "订阅链接过长（>2000 字符）", "", "")
    clean_name = re.sub(r"[|\r\n]", "", (name or "").strip())[:40]
    os.makedirs(DATA_DIR, exist_ok=True)
    content = ("%s|%s" % (clean_name, clean_url)) if clean_name else clean_url
    atomic_write(SUBSCRIPTION_PATH, content + "\n")
    return (True, "已保存订阅配置", clean_name, clean_url)


def clear_subscription_url():
    try:
        if os.path.isfile(SUBSCRIPTION_PATH):
            os.remove(SUBSCRIPTION_PATH)
    except OSError as e:
        return (False, "清除订阅失败: %s" % e)
    return (True, "已清除订阅配置")


def status_payload():
    """状态页与 CLI 共用的状态快照。"""
    ver = clash_api("/version")
    cfg = clash_api("/configs")
    proxies = clash_api("/proxies")
    rules_api = clash_api("/rules") or {}
    providers = clash_api("/providers/proxies") or {}
    sub_configured = os.path.isfile(SUBSCRIPTION_PATH)
    sub_name, _sub_url = read_subscription_url()

    subs = []
    for name, prov in (providers.get("providers") or {}).items():
        vt = prov.get("vehicleType", prov.get("vehicle-type", ""))
        if vt in ("Compatible", "Direct"):
            continue
        subs.append({
            "name": name,
            "type": prov.get("type", ""),
            "vehicle_type": vt,
            "proxies": len(prov.get("proxies", []) or []),
            "updated_at": prov.get("updatedAt", prov.get("updated_at", "")),
            "error": prov.get("error", ""),
        })

    sub_proxies = 0
    if sub_configured and os.path.isfile(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, encoding="utf-8", errors="replace") as f:
                sub_proxies = count_nodes(f.read())
        except Exception:
            pass
        if sub_proxies == 0:
            sub_proxies = _count_loaded_nodes_from_api(proxies, providers)

    tasks = {}
    for k, t in TASKS.items():
        tasks[k] = {"state": t.state, "step": t.step, "detail": t.detail,
                    "running": t._running, "message": t.message}

    panel = panel_state()
    return {
        "ok": ver is not None,
        "app_version": APP_VERSION,
        "version": normalize_version((ver or {}).get("version", "")),
        "mode": (cfg or {}).get("mode", ""),
        "proxies": len((proxies or {}).get("proxies", {}) or {}),
        "rules": len(rules_api.get("rules", []) or []),
        "subscriptions": subs,
        "subscription_configured": sub_configured,
        "subscription_name": sub_name,
        "sub_proxies": sub_proxies,
        "panel_version": panel["version"],
        "panel_installed": panel["installed"],
        "panel_served": panel["served"],
        "panel_path": PANEL_PATH,
        "custom_rules": len(read_rules()),
        "core_binary": CORE_BIN or "",
        "os": core_os(),
        "arch": core_arch(),
        "host": LAN_IP,
        "data_dir": DATA_DIR,
        "proxy_port": int(PROXY_PORT),
        "api_port": int(API_PORT),
        "status_port": int(PORT),
        "config_test_skipped": SKIP_CONFIG_TEST,
        "managed_core": CORE_MANAGER is not None,
        "core_running": bool(CORE_MANAGER.is_running()) if CORE_MANAGER is not None else (ver is not None),
        "install_channel": INSTALL_CHANNEL,
        "allow_lan": ALLOW_LAN,
        "system_proxy_supported": bool(ALLOW_SYS_PROXY and core_os() in ("windows", "darwin")),
        "tasks": tasks,
        "auth": bool(API_KEY),
        "time": int(time.time()),
    }


# ─────────────────────────────────────────────────────────────────
# 页面（自定义模态对话框；占位符用 @@NAME@@ 替换，避免 % 转义踩坑）
# ─────────────────────────────────────────────────────────────────
PAGE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#f5f6f8" id="metaThemeColor">
<title>Mihomo Core</title>
<link rel="icon" type="image/svg+xml" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E%3Cdefs%3E%3ClinearGradient id='g' x1='0' y1='0' x2='0' y2='1'%3E%3Cstop offset='0' stop-color='%23ff7a18'/%3E%3Cstop offset='1' stop-color='%23e8520a'/%3E%3C/linearGradient%3E%3C/defs%3E%3Crect x='4' y='4' width='56' height='56' rx='14' fill='url(%23g)'/%3E%3Cpath d='M18 44V20l14 14 14-14v24' fill='none' stroke='%23fff' stroke-width='6.5' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E">
<style>
  :root{
    color-scheme:light;
    --bg:#f5f6f8;--surface:#ffffff;--surface-2:#fafafa;--tertiary:#f0f0f0;--hover:#f5f6f8;--active:#eef0f3;
    --border-subtle:#eeeeee;--border:#e5e5e5;--border-strong:#cccccc;
    --text:#1f1f1f;--text-2:#5f6368;--text-3:#999999;
    --btn-bg:#1f1f1f;--btn-fg:#ffffff;
    --accent:@@BRAND@@;--accent-rgb:255,106,0;
    --ok:#16a34a;--ok-soft:rgba(22,163,74,.12);
    --warn:#d97706;--warn-soft:rgba(245,158,11,.12);
    --err:#dc2626;--err-soft:rgba(239,68,68,.10);
    --shadow:0 10px 40px rgba(0,0,0,.12);--card-shadow:0 1px 2px rgba(0,0,0,.03);
    --mask:rgba(15,17,20,.42);
  }
  html[data-theme="dark"]{
    color-scheme:dark;
    --bg:#0a0a0c;--surface:#131316;--surface-2:#17171b;--tertiary:#1b1b20;--hover:rgba(255,255,255,.06);--active:rgba(255,255,255,.10);
    --border-subtle:#202025;--border:rgba(255,255,255,.13);--border-strong:#3a3a42;
    --text:#e6e6e9;--text-2:rgba(230,230,233,.72);--text-3:rgba(230,230,233,.50);
    --btn-bg:rgba(255,255,255,.92);--btn-fg:#0a0a0c;
    --accent:#ff8533;--accent-rgb:255,133,51;
    --ok:#2ee59d;--ok-soft:rgba(46,229,157,.14);
    --warn:#ffb03a;--warn-soft:rgba(255,176,58,.14);
    --err:#ff6b6b;--err-soft:rgba(255,107,107,.14);
    --shadow:0 10px 40px rgba(0,0,0,.5);--card-shadow:none;
    --mask:rgba(0,0,0,.58);
  }
  html[data-theme="brutal"]{
    color-scheme:light;
    --bg:#fff6e5;--surface:#fffdf7;--surface-2:#ffeccd;--tertiary:#ffedcf;--hover:rgba(20,19,26,.05);--active:rgba(20,19,26,.09);
    --border-subtle:rgba(20,19,26,.45);--border:#14131a;--border-strong:#14131a;
    --text:#14131a;--text-2:#4a4757;--text-3:#6b6774;
    --btn-bg:#14131a;--btn-fg:#fff6e5;
    --accent:#e8541c;--accent-rgb:232,84,28;
    --ok:#0fae7a;--ok-soft:rgba(15,174,122,.16);
    --warn:#d98200;--warn-soft:rgba(217,130,0,.16);
    --err:#e5484d;--err-soft:rgba(229,72,77,.16);
    --shadow:4px 4px 0 0 #14131a;--card-shadow:4px 4px 0 0 #14131a;
    --mask:rgba(20,19,26,.5);
  }
  *{box-sizing:border-box;margin:0;padding:0}
  body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'PingFang SC','Microsoft YaHei',sans-serif;font-size:13px;background:var(--bg);color:var(--text);padding:18px 22px 32px;display:flex;flex-direction:column;align-items:center;min-height:100vh;min-height:100dvh;-webkit-font-smoothing:antialiased;transition:background .2s}
  button,input,select,textarea{font-family:inherit;font-size:inherit;color:inherit}
  .num{font-variant-numeric:tabular-nums}
  .wrap{width:min(100%,880px);margin:auto 0}
  /* ── 顶栏（对齐 CreditDaddy .head） ───────────────── */
  .head{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:4px 2px 16px;flex-wrap:wrap}
  .brand{display:flex;align-items:center;gap:10px;min-width:0}
  .logo{width:36px;height:36px;flex-shrink:0;display:block}
  .title{font-family:'Avenir Next',Avenir,'Segoe UI Variable Display','Segoe UI',sans-serif;font-size:17px;font-weight:750;letter-spacing:-.4px;line-height:1.15;color:var(--text)}
  .title span{color:var(--accent)}
  .title .ver-tag{font-size:11.5px;color:var(--text-3);font-weight:600;margin-left:5px;letter-spacing:0}
  .ver{color:var(--text-3);font-size:11.5px;line-height:1.55;font-variant-numeric:tabular-nums;overflow-wrap:anywhere;margin-top:2px}
  .head-right{display:flex;align-items:center;gap:8px;color:var(--text-3);font-size:12px}
  .sched-chip{appearance:none;border:1px solid transparent;display:inline-flex;align-items:center;gap:6px;padding:5px 11px 5px 9px;border-radius:999px;background:var(--tertiary);color:var(--text-2);font-size:12px;font-weight:600;white-space:nowrap;cursor:pointer;transition:background .15s,border-color .15s,color .15s}
  .sched-chip:hover{background:var(--hover);border-color:var(--border);color:var(--text)}
  .sched-chip svg{width:13px;height:13px;flex-shrink:0;opacity:.85;stroke:currentColor;fill:none;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
  .head-sep{width:1px;height:18px;background:var(--border);flex:none}
  .hmenu{position:relative;display:inline-flex}
  .icon-btn{width:28px;height:28px;border-radius:8px;display:inline-flex;align-items:center;justify-content:center;border:1px solid transparent;background:var(--hover);color:var(--text-2);cursor:pointer;transition:all .15s;padding:0}
  .icon-btn:hover{background:var(--active);color:var(--text)}
  .icon-btn:active{transform:scale(.92)}
  .icon-btn svg{width:15px;height:15px;flex-shrink:0;stroke:currentColor;fill:none;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
  .hmenu-pop{position:absolute;right:0;top:calc(100% + 10px);z-index:60;width:292px;background:var(--surface);border:1px solid var(--border-subtle);border-radius:14px;padding:7px;box-shadow:var(--shadow);display:none}
  .hmenu-pop.show{display:block}
  .hmenu-group{padding:3px 0}
  .hmenu-group + .hmenu-group{margin-top:4px;padding-top:7px;border-top:1px solid var(--border-subtle)}
  .hmenu-title{padding:4px 10px 5px;font-size:10.5px;font-weight:700;letter-spacing:.6px;color:var(--text-3);text-transform:uppercase}
  .hmenu-item{display:flex;align-items:center;gap:9px;width:100%;padding:7px 10px;border:0;border-radius:8px;background:transparent;color:var(--text-2);font-size:12.5px;font-weight:600;cursor:pointer;text-align:left;text-decoration:none}
  .hmenu-item:hover{background:var(--hover);color:var(--text)}
  .hmenu-item svg{width:14px;height:14px;flex-shrink:0;stroke:currentColor;fill:none;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
  .hmenu-ext{margin-left:auto;color:var(--text-3);font-size:11px;font-weight:600}
  .mode-seg{display:flex;width:100%;gap:3px;margin:2px 0 4px;padding:3px;border-radius:9px;background:var(--tertiary)}
  .seg-btn{flex:1 1 0;min-width:0;display:inline-flex;align-items:center;justify-content:center;gap:3px;padding:6px 2px;border:0;border-radius:7px;background:transparent;color:var(--text-3);font-size:11.5px;font-weight:600;line-height:1;cursor:pointer;white-space:nowrap}
  .seg-btn:hover{color:var(--text)}
  .seg-btn.on{background:var(--surface);color:var(--text);box-shadow:0 1px 3px rgba(0,0,0,.12)}
  html[data-theme="dark"] .seg-btn.on{background:var(--active);box-shadow:none}
  html[data-theme="brutal"] .seg-btn.on{background:var(--surface);color:var(--text);border:1px solid var(--border);box-shadow:none}
  .hmenu-ver{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:7px 10px 4px;margin-top:4px;border-top:1px solid var(--border-subtle);color:var(--text-3);font-size:11px}
  /* ── 外壳面板 + 工具栏 + 双栏子卡片（对齐 CreditDaddy .panel/.toolbar/.list/.card） ── */
  .panel{background:var(--surface);border:1px solid var(--border-subtle);border-radius:18px;box-shadow:var(--card-shadow);overflow:hidden;margin-bottom:12px}
  .toolbar{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:10px 14px;border-bottom:1px solid var(--border-subtle);flex-wrap:wrap}
  .summary{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
  .stat{display:inline-flex;align-items:baseline;gap:4px;white-space:nowrap;font-size:12px}
  .stat span{color:var(--text-3);font-weight:500}
  .stat strong{font-weight:700;color:var(--text);font-variant-numeric:tabular-nums}
  .divider{width:1px;height:14px;background:var(--border-subtle)}
  .actions{display:flex;align-items:center;gap:6px;flex-wrap:wrap}
  .dot{width:7px;height:7px;border-radius:50%;background:var(--text-3);opacity:.45;flex:none;display:inline-block}
  .dot.on{background:var(--ok);opacity:1;box-shadow:0 0 5px var(--ok)}
  .dot.pulse{animation:dot-pulse 2.2s ease-out infinite}
  .dot.off{background:var(--err);opacity:1;box-shadow:0 0 5px var(--err)}
  @keyframes dot-pulse{0%{box-shadow:0 0 0 0 rgba(22,163,74,.45)}70%{box-shadow:0 0 0 5px transparent}100%{box-shadow:0 0 0 0 transparent}}
  .list{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px;padding:12px}
  .card{position:relative;padding:13px 15px;border-radius:12px;background:var(--surface-2);border:1px solid var(--border-subtle);transition:background .12s,border-color .12s;min-width:0}
  .card:hover{border-color:var(--border-strong)}
  .card-h{display:flex;align-items:center;justify-content:space-between;gap:8px;font-size:12.5px;font-weight:700;color:var(--text);margin-bottom:8px;padding-bottom:6px;border-bottom:1px dashed var(--border-subtle)}
  .card-sub{font-size:11px;font-weight:500;color:var(--text-3)}
  .row{display:flex;justify-content:space-between;align-items:center;gap:10px;padding:7px 0;border-bottom:1px solid var(--border-subtle);min-width:0}
  .row:last-child{border-bottom:none;padding-bottom:2px}
  .k{color:var(--text-2);font-size:12.5px;white-space:nowrap;flex-shrink:0}
  .v{font-weight:600;font-size:12.5px;text-align:right;color:var(--text);min-width:0;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
  .click{cursor:pointer}
  .click:hover{text-decoration:underline}
  .pill{display:inline-flex;align-items:center;gap:5px;padding:2px 9px;border-radius:999px;font-size:11.5px;font-weight:600;line-height:1.4}
  .ok{background:var(--ok-soft);color:var(--ok)}
  .down{background:var(--err-soft);color:var(--err)}
  .notice{margin-bottom:12px;padding:10px 14px;border-radius:12px;background:var(--warn-soft);border:1px solid rgba(217,119,6,.25);color:var(--warn);font-size:12.5px;line-height:1.6}
  .meta-tip{padding:11px 16px;text-align:center;color:var(--text-3);font-size:12.5px;line-height:1.75}
  .meta-tip a{color:var(--accent);font-weight:600;text-decoration:none;cursor:pointer}
  .meta-tip a:hover{text-decoration:underline}
  .meta-short{display:none}
  /* ── 初始化引导（收纳在家族 .panel 风格中） ────────── */
  .init-card{border-color:rgba(var(--accent-rgb),.45);padding:14px 16px}
  .init-head{display:flex;align-items:center;justify-content:space-between;gap:10px;margin-bottom:8px}
  .init-title{font-size:14px;font-weight:700;color:var(--text)}
  .init-badge{font-size:11px;font-weight:600;padding:2px 8px;border-radius:999px;background:rgba(var(--accent-rgb),.14);color:var(--accent)}
  .init-tip{font-size:12px;color:var(--text-2);line-height:1.6;background:var(--surface-2);border:1px solid var(--border-subtle);border-radius:10px;padding:8px 11px;margin-bottom:10px}
  .init-tip code,.init-warn code{background:var(--tertiary);border-radius:4px;padding:1px 5px;font-size:11.5px}
  .init-warn{font-size:12px;color:var(--warn);background:var(--warn-soft);border:1px solid rgba(217,119,6,.28);border-radius:8px;padding:7px 10px;margin-bottom:8px;line-height:1.5}
  .init-grid{display:grid;grid-template-columns:1fr 2fr;gap:10px}
  .init-grid .m-field{margin-top:0}
  .init-err{font-size:12px;color:var(--err);margin-top:7px;min-height:16px}
  .init-actions{display:flex;gap:8px;justify-content:flex-end;margin-top:10px;flex-wrap:wrap}
  /* ── 全平台提示弹窗内容 ─────────────────────────── */
  .env-pills{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:8px}
  .env-pill{display:inline-flex;align-items:center;padding:2px 9px;border-radius:999px;font-size:11.5px;font-weight:600;background:var(--tertiary);color:var(--text-2)}
  .env-pill.accent{background:rgba(var(--accent-rgb),.14);color:var(--accent)}
  .env-line{font-size:12.5px;color:var(--text-2);line-height:1.7;margin-top:4px;word-break:break-all}
  .env-line code{background:var(--tertiary);border-radius:4px;padding:1px 5px;font-size:11.5px;color:var(--text)}
  .env-links{margin-top:10px;padding-top:8px;border-top:1px solid var(--border-subtle);font-size:12px;color:var(--text-3)}
  .env-links a{color:var(--accent);font-weight:600;text-decoration:none;cursor:pointer}
  .env-links a:hover{text-decoration:underline}
  /* ── 按钮族（对齐 CreditDaddy .btn） ─────────────── */
  .btn{appearance:none;display:inline-flex;align-items:center;justify-content:center;gap:4px;padding:6px 10px;border:1px solid var(--border);border-radius:8px;background:var(--surface-2);color:var(--text-2);font-size:12px;font-weight:600;cursor:pointer;transition:all .15s;line-height:1.25;white-space:nowrap}
  .btn:hover{background:var(--hover);border-color:var(--border-strong);color:var(--text)}
  .btn:active{transform:translateY(1px)}
  .btn.primary{background:var(--btn-bg);color:var(--btn-fg);border-color:var(--btn-bg)}
  .btn.primary:hover{opacity:.88;background:var(--btn-bg);color:var(--btn-fg);border-color:var(--btn-bg)}
  .btn.danger{background:var(--err);border-color:var(--err);color:#fff}
  .btn.danger:hover{filter:brightness(.93);background:var(--err);border-color:var(--err);color:#fff}
  .btn.ghost{background:transparent;border-color:var(--border);color:var(--text-2)}
  .btn.ghost:hover{background:var(--hover);border-color:var(--border-strong);color:var(--text)}
  .btn:disabled{opacity:.55;cursor:not-allowed}
  .btn svg{width:14px;height:14px;flex-shrink:0;stroke:currentColor;fill:none;stroke-width:2;stroke-linecap:round;stroke-linejoin:round}
  .btn:focus-visible,.icon-btn:focus-visible,.sched-chip:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
  /* ── 狂野派贴纸化增强（对齐 CreditDaddy & 10Router） ── */
  html[data-theme="brutal"] .panel,
  html[data-theme="brutal"] .card,
  html[data-theme="brutal"] .modal,
  html[data-theme="brutal"] .hmenu-pop{border:1.5px solid var(--border);box-shadow:4px 4px 0 0 #14131a}
  html[data-theme="brutal"] .card{box-shadow:3px 3px 0 0 #14131a}
  html[data-theme="brutal"] .icon-btn,
  html[data-theme="brutal"] .sched-chip{background:var(--surface);border:1.5px solid var(--border);box-shadow:2px 2px 0 0 #14131a}
  html[data-theme="brutal"] .btn{border:1.5px solid var(--border)}
  html[data-theme="brutal"] .btn:not(.primary):not(.danger){background:var(--surface);color:var(--text);box-shadow:2px 2px 0 0 #14131a}
  html[data-theme="brutal"] .btn.primary{box-shadow:3px 3px 0 0 #14131a}
  html[data-theme="brutal"] .btn.danger{background:var(--err);border-color:var(--border);color:#fff;box-shadow:3px 3px 0 0 #14131a}
  html[data-theme="brutal"] .btn:active,
  html[data-theme="brutal"] .icon-btn:active{transform:translate(1px,1px);box-shadow:1px 1px 0 0 #14131a}
  /* ── 自定义模态对话框 ───────────────────────────── */
  .mask{position:fixed;inset:0;background:var(--mask);display:flex;justify-content:center;padding:20px;z-index:50;overflow-y:auto;opacity:0;pointer-events:none;transition:opacity .18s ease}
  .mask.on{opacity:1;pointer-events:auto}
  .modal{width:min(94vw,440px);margin:auto;background:var(--surface);border:1px solid var(--border-subtle);border-radius:16px;box-shadow:var(--shadow);padding:20px;opacity:0;transform:translateY(10px) scale(.97);transition:opacity .18s ease,transform .18s ease}
  .modal.wide{width:min(95vw,600px)}
  .mask.on .modal{opacity:1;transform:none}
  .m-head{display:flex;align-items:center;gap:10px;margin-bottom:10px}
  .m-ic{width:30px;height:30px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-size:15px;font-weight:700;flex:0 0 auto;background:rgba(var(--accent-rgb),.14);color:var(--accent)}
  .m-ic.q{background:rgba(var(--accent-rgb),.14);color:var(--accent)}
  .m-ic.run{background:transparent}
  .m-ic.good{background:var(--ok-soft);color:var(--ok)}
  .m-ic.bad{background:var(--err-soft);color:var(--err)}
  .m-title{font-size:15px;font-weight:700;line-height:1.4;color:var(--text)}
  .m-body{font-size:13px;color:var(--text-2);line-height:1.7;word-break:break-word}
  .m-body b{color:var(--text)}
  .m-body code{background:var(--tertiary);border-radius:4px;padding:1px 5px;font-size:12px;word-break:break-all;color:var(--text)}
  .m-note{margin-top:8px;font-size:12px;color:var(--text-3);line-height:1.6}
  .steps{list-style:none;margin:12px 0 2px}
  .steps li{display:flex;align-items:center;gap:9px;padding:5px 0;font-size:13px;color:var(--text-3)}
  .steps li .dot{width:15px;height:15px;border-radius:50%;border:2px solid var(--border);flex:0 0 auto;display:flex;align-items:center;justify-content:center;font-size:9px;color:#fff}
  .steps li.doing{color:var(--text);font-weight:600}
  .steps li.doing .dot{border-color:var(--accent);border-top-color:transparent;animation:spin .7s linear infinite}
  .steps li.done{color:var(--text)}
  .steps li.done .dot{background:var(--ok-soft);border-color:var(--ok);color:var(--ok)}
  .steps li.fail .dot{background:var(--err-soft);border-color:var(--err);color:var(--err)}
  .steps li .det{margin-left:auto;color:var(--text-3);font-size:11.5px;font-weight:400;text-align:right;max-width:56%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  .spin{width:26px;height:26px;border:3px solid rgba(var(--accent-rgb),.22);border-top-color:var(--accent);border-radius:50%;animation:spin .7s linear infinite}
  @keyframes spin{to{transform:rotate(360deg)}}
  .m-foot{display:flex;gap:8px;justify-content:flex-end;margin-top:16px}
  .m-foot .btn{padding:7px 14px;font-size:12.5px}
  .m-field{margin-top:10px}
  .m-lbl{display:block;font-size:12px;color:var(--text-2);margin-bottom:4px;font-weight:600}
  .m-inp{width:100%;padding:8px 10px;border:1px solid var(--border);border-radius:8px;font-size:13px;outline:none;background:var(--surface-2);color:var(--text)}
  .m-inp:focus{border-color:var(--accent)}
  select.m-inp option{background:var(--surface);color:var(--text)}
  .r-tabs{display:flex;gap:4px;padding:3px;border-radius:9px;background:var(--tertiary);margin-top:8px}
  .r-tab{flex:1;border:0;border-radius:7px;padding:6px 10px;background:transparent;color:var(--text-2);font-size:12px;font-weight:600;cursor:pointer}
  .r-tab.on{background:var(--surface);color:var(--text);box-shadow:0 1px 3px rgba(0,0,0,.10)}
  html[data-theme="dark"] .r-tab.on{background:var(--active);box-shadow:none}
  html[data-theme="brutal"] .r-tab.on{background:var(--surface);border:1px solid var(--border);box-shadow:none}
  .r-builder{display:flex;gap:6px;margin-top:10px;align-items:stretch;flex-wrap:wrap}
  .r-builder .r-type{width:152px;flex:0 0 auto;padding:7px 8px;font-size:12.5px}
  .r-builder .r-val{flex:1 1 180px;min-width:0}
  .r-opt{display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-top:6px;font-size:12px;color:var(--text-2)}
  .r-opt label{display:inline-flex;align-items:center;gap:4px;cursor:pointer;user-select:none}
  .r-presets{display:flex;align-items:center;gap:5px;flex-wrap:wrap;margin-top:8px}
  .r-presets-lbl{font-size:11.5px;color:var(--text-3);margin-right:2px}
  .r-preset{appearance:none;border:1px solid var(--border);background:var(--surface-2);color:var(--text-2);border-radius:999px;padding:2px 9px;font-size:11.5px;font-weight:600;cursor:pointer;transition:all .12s}
  .r-preset:hover{border-color:var(--accent);color:var(--accent);background:var(--hover)}
  .r-tools{display:flex;align-items:center;gap:6px;margin-top:10px;flex-wrap:wrap}
  .r-tools .m-inp{flex:1 1 140px;padding:6px 9px;font-size:12px}
  .r-count{font-size:11.5px;color:var(--text-3);white-space:nowrap}
  .r-list{max-height:240px;overflow-y:auto;border:1px solid var(--border-subtle);border-radius:10px;padding:4px 10px;margin-top:8px;background:var(--surface-2)}
  .r-item{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:7px 0;border-bottom:1px solid var(--border-subtle);font-size:12px}
  .r-item:last-child{border-bottom:none}
  .r-main{display:flex;align-items:center;gap:6px;flex:1;min-width:0;flex-wrap:wrap}
  .r-badge{display:inline-flex;align-items:center;padding:1px 6px;border-radius:5px;background:rgba(var(--accent-rgb),.12);color:var(--accent);font-size:10.5px;font-weight:700;white-space:nowrap}
  .r-valtxt{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;color:var(--text);word-break:break-all;font-size:12px}
  .r-ops{display:inline-flex;align-items:center;gap:4px;flex-shrink:0}
  .r-op{appearance:none;border:1px solid var(--border);background:var(--surface);color:var(--text-2);border-radius:6px;padding:2px 7px;font-size:11.5px;font-weight:600;cursor:pointer}
  .r-op:hover{border-color:var(--border-strong);color:var(--text);background:var(--hover)}
  .r-op:disabled{opacity:.4;cursor:not-allowed}
  .r-del{appearance:none;border:none;background:var(--err-soft);color:var(--err);border-radius:6px;padding:2px 8px;font-size:11.5px;font-weight:600;cursor:pointer}
  .r-del:hover{background:var(--err);color:#fff}
  .r-edit-row{display:flex;gap:6px;width:100%;align-items:center}
  .r-edit-row .m-inp{flex:1;padding:5px 8px;font-size:12px}
  .r-textarea{width:100%;min-height:190px;max-height:300px;margin-top:8px;padding:9px 10px;border:1px solid var(--border);border-radius:10px;background:var(--surface-2);color:var(--text);font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:12px;line-height:1.6;resize:vertical;outline:none}
  .r-textarea:focus{border-color:var(--accent)}
  .r-bulk-acts{display:flex;gap:8px;justify-content:flex-end;margin-top:8px;flex-wrap:wrap}
  .r-status{margin-top:8px;font-size:12px;min-height:16px;color:var(--text-3)}
  .r-status.ok{color:var(--ok);background:transparent;padding:0}
  .r-status.err{color:var(--err)}
  .r-status.warn{color:var(--warn)}
  @media (max-width:680px){
    body{padding:14px 14px 28px}
    .head{padding:2px 0 12px}
    .list{grid-template-columns:1fr;padding:10px}
    .init-grid{grid-template-columns:1fr;gap:10px}
    .toolbar{padding:10px 12px}
    .actions{width:100%}
    .actions .btn{flex:1}
    .modal{padding:16px}
    .m-foot{flex-direction:row-reverse}
    .m-foot .btn{flex:1;padding:9px 12px}
    .meta-full{display:none}
    .meta-short{display:block}
  }
</style>
<script>
(function(){
  var m='auto';
  try{m=localStorage.getItem('mihomo-core-theme')||'auto';}catch(e){}
  var dark=(m==='dark')||(m==='auto'&&window.matchMedia&&window.matchMedia('(prefers-color-scheme: dark)').matches);
  if(m==='brutal')document.documentElement.setAttribute('data-theme','brutal');
  else if(dark)document.documentElement.setAttribute('data-theme','dark');
})();
</script>
</head><body>
<div class="wrap">
@@HINT@@
  <header class="head">
    <div class="brand">
      <svg class="logo" viewBox="0 0 64 64" aria-hidden="true">
        <defs><linearGradient id="mhLogoG" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#ff7a18"/><stop offset="1" stop-color="#e8520a"/></linearGradient></defs>
        <rect x="3" y="3" width="58" height="58" rx="15" fill="url(#mhLogoG)"/>
        <path d="M18 44V20l14 14 14-14v24" fill="none" stroke="#fff" stroke-width="6.5" stroke-linecap="round" stroke-linejoin="round"/>
      </svg>
      <div>
        <div class="title">Mihomo <span>Core</span> <span class="ver-tag" id="appVer">v@@APP_VERSION@@</span></div>
        <div class="ver">mixed @@PROXY_PORT@@ · Clash API @@API_PORT@@ · 面板 @@API_PORT@@@@PANEL_PATH@@</div>
      </div>
    </div>
    <div class="head-right">
      <button type="button" class="sched-chip" id="platformHintBtn" onclick="showPlatformHintsModal()" title="点击查看全平台接入与使用提示">
        <svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="M12 16v-4"/><path d="M12 8h.01"/></svg>
        <span id="hintChipLabel">全平台接入与使用提示</span>
      </button>
      <div class="head-sep"></div>
      <div class="hmenu">
        <button type="button" class="icon-btn" id="btnHeaderMenu" title="外观主题与快捷操作" aria-label="外观主题与快捷操作">
          <svg viewBox="0 0 24 24" aria-hidden="true"><line x1="4" y1="6" x2="20" y2="6"/><line x1="4" y1="12" x2="20" y2="12"/><line x1="4" y1="18" x2="20" y2="18"/></svg>
        </button>
        <div class="hmenu-pop" id="hmenuPop">
          <div class="hmenu-group">
            <div class="hmenu-title">外观</div>
            <div class="mode-seg" id="themeSeg">
              <button type="button" class="seg-btn" data-theme-mode="auto">跟随系统</button>
              <button type="button" class="seg-btn" data-theme-mode="light">亮色</button>
              <button type="button" class="seg-btn" data-theme-mode="dark">暗色</button>
              <button type="button" class="seg-btn" data-theme-mode="brutal">狂野派</button>
            </div>
          </div>
          <div class="hmenu-group">
            <div class="hmenu-title">工作区</div>
            <button type="button" class="hmenu-item" onclick="closeHeaderMenu();showPlatformHintsModal()">
              <svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/><path d="M12 16v-4"/><path d="M12 8h.01"/></svg>
              <span>全平台接入与使用提示</span>
            </button>
            <button type="button" class="hmenu-item" onclick="closeHeaderMenu();openSetupView()">
              <svg viewBox="0 0 24 24"><path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/></svg>
              <span>初始化 / 修改订阅地址</span>
            </button>
            <button type="button" class="hmenu-item" onclick="closeHeaderMenu();manageRules()">
              <svg viewBox="0 0 24 24"><path d="M9 6h11"/><path d="M9 12h11"/><path d="M9 18h11"/><path d="M4 6h.01"/><path d="M4 12h.01"/><path d="M4 18h.01"/></svg>
              <span>管理自定义规则</span>
            </button>
            <button type="button" class="hmenu-item" onclick="closeHeaderMenu();openPanel(event)">
              <svg viewBox="0 0 24 24"><rect x="3" y="3" width="18" height="18" rx="3"/><path d="M9 3v18"/><path d="M14 9l3 3-3 3"/></svg>
              <span>进入 MetaCubeXD 面板</span>
            </button>
          </div>
          <div class="hmenu-group">
            <div class="hmenu-title">关于</div>
            <a class="hmenu-item" id="hmGithubLink" href="https://github.com/techysy/mihomo-core" target="_blank" rel="noopener" onclick="closeHeaderMenu()">
              <svg viewBox="0 0 24 24"><path d="M9 19c-5 1.5-5-2.5-7-3m14 6v-3.87a3.37 3.37 0 0 0-.94-2.61c3.14-.35 6.44-1.54 6.44-7A5.44 5.44 0 0 0 20 4.77 5.07 5.07 0 0 0 19.91 1S18.73.65 16 2.48a13.38 13.38 0 0 0-7 0C6.27.65 5.09 1 5.09 1A5.07 5.07 0 0 0 5 4.77a5.44 5.44 0 0 0-1.5 3.78c0 5.42 3.3 6.61 6.44 7A3.37 3.37 0 0 0 9 18.13V22"/></svg>
              <span>GitHub 项目主页</span>
              <span class="hmenu-ext">↗</span>
            </a>
            <a class="hmenu-item" href="https://github.com/techysy/mihomo-core/releases" target="_blank" rel="noopener" onclick="closeHeaderMenu()">
              <svg viewBox="0 0 24 24"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg>
              <span>Releases 版本发布</span>
              <span class="hmenu-ext">↗</span>
            </a>
          </div>
          <div class="hmenu-ver"><span>Mihomo Core</span><span class="num">v@@APP_VERSION@@</span></div>
        </div>
      </div>
    </div>
  </header>
  <div class="panel init-card" id="initBanner" style="display:none">
    <div class="init-head">
      <div class="init-title" id="initTitle">首次使用 · 初始化订阅地址</div>
      <span class="init-badge" id="initBadge">初始化引导</span>
    </div>
    <div class="init-tip" id="initEnvTip">填入 Clash / Mihomo YAML 订阅链接后，将自动校验配置并热重载生效；后续随时可更改或清除。</div>
    <div class="init-warn" id="initAuthWarn" style="display:none">当前状态页已启用 API 密钥（<code>MIHOMO_STATUS_KEY</code>），请在浏览器地址后附加 <code>?key=你的密钥</code> 后再保存或修改订阅。</div>
    <div class="init-grid">
      <div class="m-field">
        <label class="m-lbl" for="initSubNameInp">订阅名称（可选）</label>
        <input class="m-inp" id="initSubNameInp" placeholder="如：主订阅 / 机场A">
      </div>
      <div class="m-field">
        <label class="m-lbl" for="initSubUrlInp">订阅链接（Clash / Mihomo YAML）</label>
        <input class="m-inp" id="initSubUrlInp" placeholder="https://...">
      </div>
    </div>
    <div class="init-err" id="initErr" style="display:none"></div>
    <div class="init-actions">
      <button type="button" class="btn ghost" id="initCancelBtn" style="display:none" onclick="exitSetup()">返回状态页</button>
      <button type="button" class="btn danger" id="initClearBtn" style="display:none" onclick="clearInitSub()">清除订阅</button>
      <button type="button" class="btn primary" id="initSaveBtn" onclick="saveInitSub()">保存并立即拉取</button>
    </div>
  </div>
  <section class="panel">
    <div class="toolbar">
      <div class="summary">
        <span class="dot" id="apiDot"></span>
        <div class="stat"><span>API :@@API_PORT@@</span><strong id="apiStateText">检测中</strong></div>
        <div class="divider"></div>
        <div class="stat"><span>节点</span><strong id="nodesSum">—</strong></div>
        <div class="divider"></div>
        <div class="stat"><span>规则</span><strong id="rulesSum">—</strong></div>
        <div class="divider"></div>
        <div class="stat"><span>混合端口</span><strong>@@PROXY_PORT@@</strong></div>
      </div>
      <div class="actions">
        <button type="button" class="btn" onclick="manageSub()">订阅管理</button>
        <button type="button" class="btn" onclick="manageRules()">自定义规则</button>
        <button type="button" class="btn primary" onclick="openPanel(event)">打开 MetaCubeXD</button>
      </div>
    </div>
    <div class="list">
      <div class="card">
        <div class="card-h"><span>内核与面板</span><span class="card-sub">点击高亮项检查更新</span></div>
        <div class="row"><span class="k">Clash API (:@@API_PORT@@)</span><span id="api" class="pill down">检测中…</span></div>
        <div class="row"><span class="k">内核版本</span><span id="ver" class="v click" style="color:var(--accent)" title="点击检查并更新内核">—</span></div>
        <div class="row"><span class="k">面板版本</span><span id="panelVer" class="v click" style="color:var(--accent)" title="点击检查并更新内置面板">—</span></div>
        <div class="row"><span class="k">运行模式</span><span id="mode" class="v">—</span></div>
        <div class="row"><span class="k">混合代理端口</span><span class="v">@@PROXY_PORT@@</span></div>
      </div>
      <div class="card">
        <div class="card-h"><span>订阅与规则策略</span><span class="card-sub">状态实时刷新</span></div>
        <div class="row"><span class="k">订阅</span><span id="subs" class="v click" title="点击配置或更新订阅">未配置</span></div>
        <div class="row"><span class="k">节点数</span><span id="nodes" class="v">—</span></div>
        <div class="row"><span class="k">规则数</span><span id="rules" class="v">—</span></div>
        <div class="row"><span class="k">自定义规则</span><span id="customRules" class="v click" style="color:var(--accent)" title="点击查看或管理自定义规则">0 条</span></div>
        <div class="row" id="sysProxyRow" style="display:none"><span class="k">系统代理</span><span id="sysProxy" class="v click" title="点击切换操作系统代理">检测中…</span></div>
      </div>
    </div>
  </section>
  <div class="panel meta-tip">
    <span class="meta-full">面板已内置，<a href="javascript:void(0)" onclick="openPanel(event)" title="在当前窗口打开 MetaCubeXD 面板">MetaCubeXD</a>（与 API 同源，打开即连，无需填地址）· 点上方「面板版本」可检查并更新面板</span>
    <span class="meta-short"><a href="javascript:void(0)" onclick="openPanel(event)">MetaCubeXD</a>（内置，打开即连）<br>点「面板版本」可检查更新</span>
  </div>
</div>

<!-- 自定义模态对话框（替代浏览器原生 confirm / alert） -->
<div class="mask" id="mask" aria-hidden="true">
  <div class="modal" role="dialog" aria-modal="true" aria-labelledby="mTitle" id="modal">
    <div class="m-head"><div class="m-ic q" id="mIc">?</div><div class="m-title" id="mTitle"></div></div>
    <div class="m-body" id="mBody"></div>
    <div class="m-foot" id="mFoot"></div>
  </div>
</div>

<script>
var HOST = '@@HOST@@', API_PORT = '@@API_PORT@@', PROXY_PORT = '@@PROXY_PORT@@';
var PANEL_PATH = '@@PANEL_PATH@@';
// 面板与 API 均由状态页同源反代（/ui/ 与 /_api/）：无论局域网 HTTP、
// fnOS 桌面窗口还是外网 HTTPS（FN Connect / 反向代理）都走同一来源与协议。
var BASE_PATH = (location.pathname || '/').replace(/\\/(?:index\\.html|ui(?:\\/.*)?)?$/, '');
var ORIGIN = location.origin || (location.protocol + '//' + location.host);
var PANEL_URL = ORIGIN + BASE_PATH + PANEL_PATH + '?utm_v=@@PANEL_BTN_VER@@';
var BRAND_COLOR = '@@BRAND@@';
var SETUP_MODE = '@@SETUP_MODE@@' === '1';
var API_KEY = new URLSearchParams(location.search).get('key') || '';

/* ── 模态对话框核心 ───────────────────────────────
   Modal.show({kind, title, body, steps, buttons, dismissible})
     kind: 'confirm' | 'progress' | 'result'
   返回句柄：{ result: Promise, setStep(i, detail), fail(i), swap(opts), close(v) }
*/
var Modal = (function(){
  var mask = document.getElementById('mask'),
      box = document.getElementById('modal'),
      elIc = document.getElementById('mIc'),
      elTt = document.getElementById('mTitle'),
      elBd = document.getElementById('mBody'),
      elFt = document.getElementById('mFoot');
  var cur = null, lastFocus = null;

  function esc(s){ return String(s == null ? '' : s).replace(/[&<>"]/g, function(c){
    return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]; }); }

  function renderSteps(o){
    var list = o.steps || [];
    if(!list.length) return '';
    var active = o.active == null ? 0 : o.active;
    var h = '<ul class="steps">';
    for(var i=0;i<list.length;i++){
      var st;
      if(o.failedAt != null && i === o.failedAt) st = 'fail';
      else if(i < active) st = 'done';
      else if(i === active) st = 'doing';
      else st = 'todo';
      var mark = st === 'done' ? '✓' : (st === 'fail' ? '!' : '');
      h += '<li class="' + st + '"><span class="dot">' + mark + '</span><span>' + esc(list[i]) + '</span>' +
           (st === 'doing' && o.detail ? '<span class="det">' + esc(o.detail) + '</span>' : '') + '</li>';
    }
    return h + '</ul>';
  }

  function paint(o){
    elTt.textContent = o.title || '';
    elIc.className = 'm-ic ' + (o.kind === 'progress' ? 'run'
                  : (o.kind === 'result' ? (o.ok ? 'good' : 'bad') : 'q'));
    elIc.innerHTML = o.kind === 'progress' ? '<div class="spin"></div>'
                  : (o.kind === 'result' ? (o.ok ? '✓' : '!') : 'i');
    var html = (o.body || '') + renderSteps(o);
    if(o.note) html += '<div class="m-note">' + esc(o.note) + '</div>';
    elBd.innerHTML = html;
    elFt.innerHTML = '';
    var btns = o.buttons || [];
    btns.forEach(function(b, idx){
      var el = document.createElement('button');
      el.type = 'button';
      el.className = 'btn ' + (b.style || (idx === btns.length - 1 ? 'primary' : 'ghost'));
      el.textContent = b.label;
      el.onclick = function(){ close(b.value); };
      elFt.appendChild(el);
      if(b.focus) el.setAttribute('data-focus','1');
    });
    elFt.style.display = btns.length ? '' : 'none';
    var f = elFt.querySelector('[data-focus]') || elFt.lastChild;
    if(f && f.focus) try{ f.focus(); }catch(e){}
  }

  function close(value){
    if(!mask.classList.contains('on')) return;
    mask.classList.remove('on');
    mask.setAttribute('aria-hidden','true');
    if(box) box.classList.remove('wide');
    var o = cur;
    cur = null;
    if(o) o.closed = true;
    if(lastFocus && lastFocus.focus){ try{ lastFocus.focus(); }catch(e){} }
    lastFocus = null;
    if(o && o._resolve) o._resolve(value);
  }

  function show(opts){
    var handle = {
      closed: false, _resolve: null, result: null,
      setStep: function(i, detail){
        if(cur !== handle) return;
        handle.active = i; handle.detail = detail || ''; paint(handle);
      },
      fail: function(i){ if(cur === handle){ handle.failedAt = i; paint(handle); } },
      swap: function(o){
        if(cur !== handle) return;
        for(var k in o) if(Object.prototype.hasOwnProperty.call(o, k)) handle[k] = o[k];
        paint(handle);
      },
      close: close
    };
    handle.result = new Promise(function(res){ handle._resolve = res; });
    var s = opts || {};
    handle.kind = s.kind || 'confirm';
    handle.title = s.title || '';
    handle.body = s.body || '';
    handle.steps = (s.steps || []).slice();
    handle.active = s.active == null ? 0 : s.active;
    handle.detail = s.detail || '';
    handle.failedAt = s.failedAt == null ? null : s.failedAt;
    handle.ok = s.ok;
    handle.note = s.note;
    handle.dismissible = s.dismissible !== false;
    handle.buttons = (s.buttons || []).slice();
    lastFocus = document.activeElement;
    cur = handle;
    if(box) box.classList.toggle('wide', !!s.wide);
    mask.classList.add('on');
    mask.setAttribute('aria-hidden','false');
    paint(handle);
    return handle;
  }

  document.addEventListener('keydown', function(e){
    if(!mask.classList.contains('on') || !cur) return;
    if(e.isComposing || e.keyCode === 229) return;
    if(e.key === 'Escape'){ if(cur.dismissible) close(null); }
    else if(e.key === 'Enter'){
      var tag = e.target ? e.target.tagName : '';
      if(tag === 'BUTTON' || tag === 'TEXTAREA' || tag === 'SELECT' || tag === 'A') return;
      var b = cur.buttons || [];
      for(var i=0;i<b.length;i++){
        if(b[i].style === 'primary' || b[i].style === 'danger'){ e.preventDefault(); close(b[i].value); return; }
      }
    }
  });
  mask.addEventListener('mousedown', function(e){
    if(e.target === mask && cur && cur.dismissible) close(null);
  });

  return {
    show: show,
    /* 确认框：Promise<boolean>（取消 / Esc → false） */
    confirm: function(title, bodyHtml, okLabel, danger){
      return show({kind:'confirm', title:title, body:bodyHtml,
        buttons:[{label:'取消', value:false, style:'ghost'},
                 {label:okLabel || '确认', value:true, style:danger ? 'danger' : 'primary', focus:true}]
      }).result;
    },
    /* 结果框：Promise（仅提示，无副作用） */
    result: function(title, bodyHtml, ok){
      return show({kind:'result', ok:ok !== false, title:title, body:bodyHtml,
        buttons:[{label:'知道了', value:null, style:'primary', focus:true}]
      }).result;
    }
  };
})();

function esc(s){ return String(s == null ? '' : s).replace(/[&<>"]/g, function(c){
  return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]; }); }

/* ── 带进度轮询的任务执行 ───────────────────────────
   runTask({task, title, steps, url, method, payload, confirmTitle, confirmBody, okTitle, failTitle, done})
*/
var BUSY = {};
async function runTask(o){
  if(BUSY[o.task]) return;
  BUSY[o.task] = true;
  try{
    if(o.confirmTitle){
      var yes = await Modal.confirm(o.confirmTitle, o.confirmBody, o.okLabel);
      if(!yes) return;
    }
    var m = Modal.show({
      kind: 'progress', title: o.title, steps: o.steps, active: 0,
      detail: '准备…', dismissible: false, buttons: []
    });
    var poll = setInterval(async function(){
      try{
        var d = await api('/api/task_status?name=' + encodeURIComponent(o.task));
        if(d && typeof d.step === 'number'){
          if(d.state === 'error'){ m.setStep(d.step, d.detail || d.message); m.fail(d.step); }
          else m.setStep(d.step, d.detail || '');
        }
      }catch(e){}
    }, 700);
    var res;
    try{
      res = await api(o.url, o.method || 'POST', o.payload);
    }catch(e){
      res = {ok:false, message:'请求失败：' + (e && e.message ? e.message : e)};
    }
    clearInterval(poll);
    // 收尾再读一次，把步骤定格在真实位置
    var fin = null;
    try{ fin = await api('/api/task_status?name=' + encodeURIComponent(o.task)); }catch(e){}
    var failedAt = null;
    if(fin && fin.state === 'error') failedAt = fin.step;
    m.swap({
      kind: 'result', ok: !!res.ok,
      title: res.ok ? (o.okTitle || '完成') : (o.failTitle || '失败'),
      body: resultBody(res, fin),
      steps: o.steps, active: fin ? fin.step : o.steps.length,
      detail: fin ? (fin.detail || '') : '', failedAt: failedAt,
      dismissible: true,
      buttons: [{label:'关闭', value:null, style:'primary', focus:true}]
    });
    await m.result;
    if(o.done) o.done(res);
    load();
  } finally {
    BUSY[o.task] = false;
  }
}

function resultBody(res, fin){
  var h = '<div>' + esc(res.message || (res.ok ? '操作已完成' : '操作未完成')) + '</div>';
  var extra = [];
  if(res.version) extra.push('新版本 <code>v' + esc(res.version) + '</code>');
  if(res.current && res.latest) extra.push('<code>v' + esc(res.current || '?') + ' → v' + esc(res.latest) + '</code>');
  if(res.nodes != null) extra.push('节点 ' + esc(res.nodes));
  if(res.panel_version) extra.push('面板 <code>v' + esc(res.panel_version) + '</code>');
  if(res.rule) extra.push('规则 <code>' + esc(res.rule) + '</code>');
  if(res.reloaded === false && res.ok) extra.push('热重载未确认，稍后自动生效');
  if(fin && fin.detail) extra.push(esc(fin.detail));
  if(extra.length) h += '<div class="m-note">' + extra.join(' · ') + '</div>';
  if(!res.ok) h += '<div class="m-note">原配置 / 原内核未被改动，可直接重试。</div>';
  return h;
}

async function api(path, method, payload, timeoutMs){
  var opt = {method: method || 'GET', headers: {'Accept':'application/json'}};
  if(API_KEY) opt.headers['X-Api-Key'] = API_KEY;
  if(payload != null){
    opt.method = method || 'POST';
    opt.headers['Content-Type'] = 'application/json';
    opt.body = JSON.stringify(payload);
  }
  var reqUrl = (path && path.charAt(0) === '/') ? (BASE_PATH + path) : path;
  var ms = timeoutMs || (String(path || '').indexOf('/api/update_') === 0 ? 180000 : 18000);
  var ctrl = (typeof AbortController !== 'undefined') ? new AbortController() : null;
  var timer = ctrl ? setTimeout(function(){ try{ ctrl.abort(); }catch(e){} }, ms) : null;
  if(ctrl) opt.signal = ctrl.signal;
  try{
    var r = await fetch(reqUrl, opt);
    var d;
    try{ d = await r.json(); }
    catch(e){ d = {ok:false, message:'服务返回异常（HTTP ' + r.status + '）'}; }
    if(r.status === 401) d.message = d.message || '需要 API 密钥：在地址后加 ?key=你的密钥 重新打开状态页';
    return d;
  }catch(e){
    var isTimeout = e && e.name === 'AbortError';
    return {ok:false, network_error:true, message:isTimeout ? '请求超时，请检查内核或网络连接' : ('请求失败：' + (e && e.message ? e.message : e))};
  }finally{
    if(timer) clearTimeout(timer);
  }
}

/* ── 打开内置面板（高亮文字入口，当前窗口） ─────────
   1.2.3 的弹出式新窗口在 fnOS 桌面容器里会出现「容器内 + 新窗口」
   两份面板；这里直接替换当前页，浏览器与容器内都只留一份。面板里的「← 状态页」
   浮钮同样在当前窗跳回 :9092/，二者来回不叠加窗口。 */
function openPanel(){
  location.href = PANEL_URL;
}

/* ── 三个可点击操作 ─────────────────────────────── */
async function updateCore(){
  if(BUSY.core) return;
  var el = document.getElementById('ver');
  var cur = el.textContent || '';
  el.style.color = 'var(--text-3)';
  el.textContent = '检查中…';
  var chk;
  try{ chk = await api('/api/core_check'); }
  catch(e){ chk = {ok:false, message:'检查失败：' + e}; }
  el.style.color = 'var(--accent)';
  el.textContent = cur;
  if(!chk.ok){
    Modal.result('检查更新失败', '<div>' + esc(chk.message || '未知原因') + '</div>' +
      '<div class="m-note">状态页只做检查，没有改动任何文件。</div>', false);
    return;
  }
  if(chk.uptodate){
    Modal.result('已是最新', '<div>当前内核 <code>v' + esc(chk.current || '?') +
      '</code> 已是上游最新版。</div><div class="m-note">上游发布新版后再点即可热更新。</div>', true);
    return;
  }
  runTask({
    task: 'core',
    title: '更新 mihomo 内核',
    steps: ['检查最新版本','下载内核','解压与校验','替换二进制','重启内核'],
    confirmTitle: '更新 mihomo 内核？',
    confirmBody: '<div>将从 <code>v' + esc(chk.current || '?') + '</code> 更新到 <b>v' + esc(chk.latest) +
      '</b><br>平台 <code>' + esc(chk.arch || '?') + '</code> · 约 ' + humanSize(chk.size) +
      '</div><div class="m-note">下载校验通过才会替换二进制，任一步失败都保留原内核；' +
      '更新结束会重启内核，代理中断几秒。</div>',
    okLabel: '开始更新',
    url: '/api/update_core', method: 'POST',
    okTitle: '内核已更新', failTitle: '内核更新失败'
  });
}
function humanSize(n){
  if(!n) return '若干 MB';
  var u = ['B','KB','MB','GB'], i = 0, v = Number(n);
  while(v >= 1024 && i < u.length - 1){ v /= 1024; i++; }
  return (i ? v.toFixed(1) : v) + ' ' + u[i];
}

var PANEL_STEPS = ['检查最新面板版本','下载面板','解压并校验','替换面板文件','挂载 /ui 并回读版本'];

async function updatePanel(){
  if(BUSY.panel) return;
  var el = document.getElementById('panelVer');
  var cur = el.textContent || '';
  el.style.color = 'var(--text-3)';
  el.textContent = '检查中…';
  var chk;
  try{ chk = await api('/api/panel_check'); }
  catch(e){ chk = {ok:false, message:'检查失败：' + e}; }
  el.style.color = 'var(--accent)';
  el.textContent = cur;
  if(!chk.ok){
    Modal.result('检查面板更新失败', '<div>' + esc(chk.message || '未知原因') + '</div>' +
      '<div class="m-note">状态页只做检查，没有改动任何文件。</div>', false);
    return;
  }
  if(!chk.installed){
    runTask({
      task: 'panel',
      title: '安装 MetaCubeXD 面板',
      steps: PANEL_STEPS,
      confirmTitle: '安装内置面板？',
      confirmBody: '<div>将下载 MetaCubeXD 官方静态文件 <code>v' + esc(chk.latest) +
        '</code>（约 ' + humanSize(chk.size) + '）并挂到 <code>:@@API_PORT@@@@PANEL_PATH@@</code>。</div>' +
        '<div class="m-note">不需要再单独安装面板应用；下载校验通过才会落盘，' +
        '首次挂载需重启内核让 /ui 生效，代理中断几秒。</div>',
      okLabel: '开始安装',
      url: '/api/update_panel', method: 'POST',
      okTitle: '面板已安装', failTitle: '面板安装失败'
    });
    return;
  }
  if(chk.uptodate && chk.served !== false){
    Modal.result('已是最新', '<div>当前面板 <code>v' + esc(chk.current || '?') +
      '</code> 已是上游最新版。</div><div class="m-note">上游发布新版后再点即可更新。</div>', true);
    return;
  }
  runTask({
    task: 'panel',
    title: '更新 MetaCubeXD 面板',
    steps: PANEL_STEPS,
    confirmTitle: '更新 MetaCubeXD 面板？',
    confirmBody: '<div>将从 <code>v' + esc(chk.current || '?') + '</code> 更新到 <b>v' + esc(chk.latest) +
      '</b><br>资产 <code>' + esc(chk.asset || 'compressed-dist.tgz') + '</code> · 约 ' + humanSize(chk.size) +
      '</div><div class="m-note">下载校验通过才会替换面板文件，任一步失败都保留原面板；' +
      '换文件不需要重启内核，代理不中断。</div>',
    okLabel: '开始更新',
    url: '/api/update_panel', method: 'POST',
    okTitle: '面板已更新', failTitle: '面板更新失败'
  });
}

function updateSub(){
  if(BUSY.subscription) return;
  runTask({
    task: 'subscription',
    title: '获取订阅',
    steps: ['拉取订阅','改写端口与局域网设置','注入自定义规则','校验配置','写入并热重载'],
    url: '/api/update_subscription', method: 'POST',
    okTitle: '订阅已更新', failTitle: '订阅更新失败'
  });
}

async function editSubModal(curInfo){
  var nameVal = (curInfo && curInfo.name) || '';
  var urlVal = (curInfo && curInfo.url) || '';
  var masked = !!(curInfo && curInfo.masked);
  var isEdit = !!(curInfo && curInfo.configured);
  var curHint = '';
  if(isEdit && masked){
    curHint = '<div class="init-warn">当前已启用 API 密钥且未携带 <code>?key=</code>，链接已脱敏显示（<code>' +
      esc(urlVal) + '</code>）。请在地址栏加 <code>?key=你的密钥</code> 后编辑，或直接输入新链接替换。</div>';
  } else if(isEdit && urlVal){
    curHint = '<div class="m-note" style="margin-top:0;margin-bottom:6px">当前链接：<code>' + esc(urlVal) + '</code></div>';
  }
  var body = curHint +
    '<div class="m-field"><label class="m-lbl" for="subNameInp">订阅名称（可选）</label>' +
    '<input class="m-inp" id="subNameInp" placeholder="如：机场A" value="' + esc(nameVal) + '"></div>' +
    '<div class="m-field"><label class="m-lbl" for="subUrlInp">' + (isEdit ? '新订阅链接（Clash / Mihomo YAML）' : '订阅链接（Clash / Mihomo YAML）') + '</label>' +
    '<input class="m-inp" id="subUrlInp" placeholder="' + (masked ? '输入新的完整 https://... 链接以替换' : 'https://...') + '" value="' + esc(masked ? '' : urlVal) + '"></div>' +
    '<div class="m-note">修改订阅会自动保留 <code>custom-rules.txt</code> 自定义规则；新配置须经内核校验通过才会替换正式配置。</div>';
  var btns = [{label:'取消', value:'cancel', style:'ghost'}];
  if(isEdit) btns.push({label:'清除订阅', value:'clear', style:'danger'});
  btns.push({label:'保存并拉取', value:'save', style:'primary', focus:true});
  var act = Modal.show({kind:'confirm', title:(isEdit ? '修改 / 更换订阅链接' : '初始化订阅链接'), body:body, buttons:btns});
  setTimeout(function(){ var el = document.getElementById('subUrlInp'); if(el) el.focus(); }, 30);
  var choice = await act.result;
  if(choice === 'clear'){
    var yesClear = await Modal.confirm('清除当前订阅？',
      '<div>清除后将删除已保存的订阅链接（不会立即破坏当前已缓存的运行配置）。</div>',
      '确认清除', true);
    if(!yesClear) return;
    var cr = await api('/api/subscription', 'POST', {action:'clear'});
    await Modal.result(cr.ok ? '已清除' : '操作失败', '<div>' + esc(cr.message || '') + '</div>', !!cr.ok);
    load();
    return;
  }
  if(choice !== 'save') return;
  var inpN = document.getElementById('subNameInp');
  var inpU = document.getElementById('subUrlInp');
  var n = inpN ? inpN.value.trim() : nameVal;
  var rawU = inpU ? inpU.value : (masked ? '' : urlVal);
  var u = String(rawU || '').replace(/\\s+/g, '');
  if(!u || !/^https?:\\/\\/\\S+/i.test(u)){
    await Modal.result('保存订阅失败', '<div>请输入有效的 http:// 或 https:// 订阅链接</div>', false);
    return;
  }
  var sr = await api('/api/subscription', 'POST', {action:'set', name:n, url:u});
  if(!sr.ok){
    await Modal.result('保存订阅失败', '<div>' + esc(sr.message || '链接格式有误') + '</div>', false);
    return;
  }
  if(SETUP_MODE) SETUP_MODE = false;
  updateSub();
}

function openSetupView(){
  SETUP_MODE = true;
  window._initHydrated = false;
  load();
  window.scrollTo({top: 0, behavior: 'smooth'});
  setTimeout(function(){ var el = document.getElementById('initSubUrlInp'); if(el) el.focus(); }, 120);
}

function exitSetup(){
  SETUP_MODE = false;
  var b = document.getElementById('initBanner');
  if(b) b.style.display = 'none';
  if((location.pathname || '').match(/\\/(?:setup|init)\\/?$/)){
    var qs = location.search || '';
    try{ history.replaceState(null, '', BASE_PATH + '/' + qs); }catch(e){}
  }
}

async function saveInitSub(){
  var errEl = document.getElementById('initErr');
  var nEl = document.getElementById('initSubNameInp');
  var uEl = document.getElementById('initSubUrlInp');
  var n = nEl ? nEl.value.trim() : '';
  var u = uEl ? uEl.value.replace(/\\s+/g, '') : '';
  if(!u || !/^https?:\\/\\/\\S+/i.test(u)){
    if(errEl){ errEl.textContent = '请输入以 http:// 或 https:// 开头的有效订阅链接'; errEl.style.display = ''; }
    if(uEl) uEl.focus();
    return;
  }
  if(errEl){ errEl.textContent = ''; errEl.style.display = 'none'; }
  var sr = await api('/api/subscription', 'POST', {action:'set', name:n, url:u});
  if(!sr.ok){
    if(errEl){ errEl.textContent = sr.message || '保存订阅失败'; errEl.style.display = ''; }
    return;
  }
  SETUP_MODE = false;
  window._initHydrated = false;
  updateSub();
}

async function clearInitSub(){
  var yes = await Modal.confirm('清除当前订阅？',
    '<div>清除后将删除已保存的订阅链接（不会立即破坏当前已缓存的运行配置）。</div>',
    '确认清除', true);
  if(!yes) return;
  var cr = await api('/api/subscription', 'POST', {action:'clear'});
  await Modal.result(cr.ok ? '已清除' : '操作失败', '<div>' + esc(cr.message || '') + '</div>', !!cr.ok);
  window._initHydrated = false;
  load();
}

function buildPlatformHintsHtml(d){
  d = d || {};
  var ch = d.install_channel || 'fnos';
  var chMap = {
    desktop: '桌面轻量托盘',
    docker: 'Docker 容器',
    server: 'Linux 独立服务端',
    pypi: 'PyPI CLI / 托盘',
    homebrew: 'Homebrew 服务',
    fnos: '飞牛 fnOS (.fpk)'
  };
  var chLabel = chMap[ch] || ch;
  var osArch = (d.os || 'linux') + '/' + (d.arch || 'amd64');
  var lanText = d.allow_lan ? '局域网开放 (0.0.0.0)' : '仅本机 (127.0.0.1)';
  var proxyHost = d.allow_lan ? (d.host || HOST || '127.0.0.1') : '127.0.0.1';
  var tip = '';
  if(ch === 'desktop'){
    tip = d.allow_lan
      ? '提示：当前已开启局域网共享；右键系统托盘可一键开关操作系统代理、切换规则模式或恢复仅本机监听。'
      : '提示：桌面端默认仅监听本机防局域网未鉴权暴露；可在系统托盘开启「系统代理」，或需要给手机/局域网设备代理时打开「允许局域网」。';
  } else if(ch === 'docker'){
    tip = '提示：容器更新或重建前请确保已挂载 <code>/data</code> 卷；可通过 <code>docker exec &lt;容器&gt; mihomoctl status --json</code> 或远程 CLI 自动化运维。';
  } else if(ch === 'fnos'){
    tip = '提示：桌面图标与 <code>:9092/ui/</code> 均走同源反代，局域网与 FN Connect 外网 HTTPS 打开即用；订阅修改与 App 设置实时互通。';
  } else {
    tip = '提示：支持通过 <code>mihomoctl doctor --json</code> 体检与自动化调度；如需外网/局域网防护建议设置 <code>MIHOMO_STATUS_KEY</code>。';
  }
  return '<div class="env-pills">' +
    '<span class="env-pill accent">' + esc(chLabel) + '</span>' +
    '<span class="env-pill">' + esc(osArch) + '</span>' +
    '<span class="env-pill">' + esc(lanText) + '</span>' +
    '</div>' +
    '<div class="env-line">代理接入：<code>http://' + esc(proxyHost) + ':' + esc(d.proxy_port || PROXY_PORT) +
    '</code>（HTTP / SOCKS5 混合） · 数据目录：<code>' + esc(d.data_dir || '') + '</code></div>' +
    '<div class="env-line">' + tip + '</div>' +
    '<div class="env-links">快捷操作：' +
    '<a href="javascript:void(0)" id="hintSetupLink">初始化 / 修改订阅地址</a> · ' +
    '<a href="javascript:void(0)" id="hintRulesLink">自定义规则</a> · ' +
    '<a href="javascript:void(0)" onclick="openPanel(event)">进入 MetaCubeXD</a></div>';
}

async function showPlatformHintsModal(){
  var d = window._lastStatus;
  if(!d){
    try{ d = await api('/api/status'); window._lastStatus = d; }catch(e){ d = {}; }
  }
  var dlg = Modal.show({
    kind:'confirm',
    title:'全平台接入与使用提示',
    body:buildPlatformHintsHtml(d),
    buttons:[{label:'关闭', value:'close', style:'primary', focus:true}]
  });
  var setupLink = document.getElementById('hintSetupLink');
  if(setupLink) setupLink.onclick = function(){ dlg.close('setup'); openSetupView(); };
  var rulesLink = document.getElementById('hintRulesLink');
  if(rulesLink) rulesLink.onclick = function(){ dlg.close('rules'); manageRules(); };
  await dlg.result;
}

async function syncInitBanner(d){
  var box = document.getElementById('initBanner');
  if(!box) return;
  var needShow = !d.subscription_configured || SETUP_MODE;
  if(!needShow){
    box.style.display = 'none';
    window._initHydrated = false;
    return;
  }
  box.style.display = '';
  var tEl = document.getElementById('initTitle');
  var bEl = document.getElementById('initBadge');
  var tipEl = document.getElementById('initEnvTip');
  var cancelBtn = document.getElementById('initCancelBtn');
  var clearBtn = document.getElementById('initClearBtn');
  var authWarn = document.getElementById('initAuthWarn');
  if(tEl) tEl.textContent = d.subscription_configured ? '修改 / 更换订阅地址' : '首次使用 · 初始化订阅地址';
  if(bEl) bEl.textContent = d.subscription_configured ? '随时可改' : '初始化引导';
  if(cancelBtn) cancelBtn.style.display = d.subscription_configured ? '' : 'none';
  if(clearBtn) clearBtn.style.display = d.subscription_configured ? '' : 'none';
  var ch = d.install_channel || 'fnos';
  if(tipEl){
    if(ch === 'desktop'){
      tipEl.innerHTML = '当前运行在<b>桌面轻量托盘</b>（默认仅监听 <code>127.0.0.1</code>）。填入 Clash / Mihomo 订阅链接保存并拉取后，点击「<b>MetaCubeXD</b>」选节点，并在托盘开启「<b>系统代理</b>」即可使用；修改订阅时自定义规则自动保留。';
    } else if(ch === 'docker'){
      tipEl.innerHTML = '当前运行在 <b>Docker 容器</b>（已开放局域网 <code>0.0.0.0</code>）。请确认宿主机已映射 <code>7890 / 9090 / 9092</code> 并持久化 <code>/data</code>；填入订阅后经内核校验通过才替换配置。';
    } else if(ch === 'fnos'){
      tipEl.innerHTML = '当前运行在<b>飞牛 fnOS</b>：可直接在此初始化或更新订阅（与「应用中心 → 应用设置」同步）；保存后自动适配局域网端口与自定义规则，失败不破坏原配置。';
    } else {
      tipEl.innerHTML = '填入 Clash / Mihomo YAML 订阅链接后，系统将自动校验 YAML、适配当前平台监听策略并注入 <code>custom-rules.txt</code> 自定义规则后热重载，失败自动回滚。';
    }
  }
  var info = null;
  if(!window._initHydrated){
    try{ info = await api('/api/subscription'); }catch(e){}
    if(info && info.ok){
      var nEl = document.getElementById('initSubNameInp');
      var uEl = document.getElementById('initSubUrlInp');
      if(nEl && document.activeElement !== nEl) nEl.value = info.name || '';
      if(uEl && document.activeElement !== uEl) uEl.value = info.masked ? '' : (info.url || '');
      if(uEl && info.masked){
        uEl.placeholder = '当前链接已脱敏（' + (info.url || '***') + '），请输入新链接替换';
      }
      if(authWarn) authWarn.style.display = (info.masked || (d.auth && !API_KEY)) ? '' : 'none';
      window._initHydrated = true;
    }
  } else if(authWarn){
    authWarn.style.display = (d.auth && !API_KEY) ? '' : 'none';
  }
}

async function manageSub(){
  if(BUSY.subscription) return;
  var info = {configured:false, name:'', url:''};
  try{ info = await api('/api/subscription'); }catch(e){}
  if(!info.configured){
    return editSubModal(info);
  }
  var pick = await Modal.show({
    kind:'confirm',
    title:'订阅管理',
    body:'<div>当前订阅：<b>' + esc(info.name || '未命名') + '</b></div>' +
      (info.url ? '<div class="m-note"><code>' + esc(info.url) + '</code></div>' : ''),
    buttons:[
      {label:'修改 / 清除', value:'edit', style:'ghost'},
      {label:'取消', value:'cancel', style:'ghost'},
      {label:'立即拉取更新', value:'update', style:'primary', focus:true}
    ]
  }).result;
  if(pick === 'update') updateSub();
  else if(pick === 'edit') editSubModal(info);
}

var RULE_TYPE_OPTIONS = [
  {v:'DOMAIN-SUFFIX', lbl:'域名后缀 (DOMAIN-SUFFIX)', ph:'如：openai.com（或直接粘贴网址）'},
  {v:'DOMAIN', lbl:'精确域名 (DOMAIN)', ph:'如：api.openai.com'},
  {v:'DOMAIN-KEYWORD', lbl:'域名关键词 (DOMAIN-KEYWORD)', ph:'如：claude'},
  {v:'DOMAIN-REGEX', lbl:'域名正则 (DOMAIN-REGEX)', ph:'如：^chatgpt\\\\..+\\\\.com$'},
  {v:'IP-CIDR', lbl:'IPv4 网段 (IP-CIDR)', ph:'如：192.168.10.0/24 或 1.1.1.1/32', noRes:true},
  {v:'IP-CIDR6', lbl:'IPv6 网段 (IP-CIDR6)', ph:'如：2001:db8::/32', noRes:true},
  {v:'GEOSITE', lbl:'GeoSite 分组 (GEOSITE)', ph:'如：openai / github / steam'},
  {v:'GEOIP', lbl:'GeoIP 地区 (GEOIP)', ph:'如：JP / US / CN', noRes:true},
  {v:'PROCESS-NAME', lbl:'进程名 (PROCESS-NAME)', ph:'如：curl / claude.exe'},
  {v:'DST-PORT', lbl:'目标端口 (DST-PORT)', ph:'如：443 或 8000-9000'},
  {v:'RAW', lbl:'完整规则行 (原样识别)', ph:'如：DOMAIN-SUFFIX,example.com 或 IP-CIDR,1.2.3.0/24,no-resolve'}
];
var RULE_PRESETS = [
  {name:'+ 常用 AI', rules:['DOMAIN-SUFFIX,openai.com','DOMAIN-SUFFIX,chatgpt.com','DOMAIN-SUFFIX,oaistatic.com','DOMAIN-SUFFIX,oaiusercontent.com','DOMAIN-SUFFIX,anthropic.com','DOMAIN-SUFFIX,claude.ai','DOMAIN-SUFFIX,gemini.google.com','DOMAIN-SUFFIX,generativelanguage.googleapis.com']},
  {name:'+ GitHub', rules:['DOMAIN-SUFFIX,github.com','DOMAIN-SUFFIX,githubusercontent.com','DOMAIN-SUFFIX,githubassets.com','DOMAIN-SUFFIX,ghcr.io']},
  {name:'+ Telegram', rules:['DOMAIN-SUFFIX,t.me','DOMAIN-SUFFIX,telegram.org','IP-CIDR,91.108.4.0/22,no-resolve','IP-CIDR,149.154.160.0/20,no-resolve']},
  {name:'+ Steam', rules:['DOMAIN-SUFFIX,steampowered.com','DOMAIN-SUFFIX,steamcommunity.com','DOMAIN-SUFFIX,steamstatic.com']}
];

function splitRuleParts(rule){
  var s = String(rule || '').trim();
  var idx = s.indexOf(',');
  if(idx < 0) return {type: s.toUpperCase(), val: ''};
  return {type: s.slice(0, idx).trim().toUpperCase(), val: s.slice(idx + 1).trim()};
}

function buildTypedRule(type, rawVal, noResolve){
  var v = String(rawVal || '').trim().replace(/^-\\s*/, '');
  if(!v) return '';
  if(type === 'RAW' || v.indexOf(',') > 0) return v;
  if((type === 'DOMAIN-SUFFIX' || type === 'DOMAIN') && /^https?:\\/\\//i.test(v)){
    try{ v = new URL(v).hostname || v; }catch(e){}
  }
  if((type === 'IP-CIDR' || type === 'IP-CIDR6') && v.indexOf('/') < 0){
    v += (type === 'IP-CIDR6' || v.indexOf(':') >= 0) ? '/128' : '/32';
  }
  var out = type + ',' + v;
  if(noResolve && (type === 'IP-CIDR' || type === 'IP-CIDR6' || type === 'GEOIP')) out += ',no-resolve';
  return out;
}

async function manageRules(){
  var data = await api('/api/custom_rules');
  var state = {
    rules: (data && data.rules) ? data.rules.slice() : [],
    tab: 'list',
    type: 'DOMAIN-SUFFIX',
    noResolve: true,
    filter: '',
    editIdx: -1,
    busy: false,
    statusText: (data && !data.ok) ? (data.message || '读取规则失败') : '',
    statusCls: (data && !data.ok) ? 'err' : ''
  };

  function typeOptMeta(t){
    for(var i=0;i<RULE_TYPE_OPTIONS.length;i++) if(RULE_TYPE_OPTIONS[i].v === t) return RULE_TYPE_OPTIONS[i];
    return RULE_TYPE_OPTIONS[0];
  }

  function formatReloadNote(prefix, res){
    if(!res || !res.ok) return {cls:'err', msg:(res && res.message) || '操作失败'};
    if(res.reloaded === false) return {cls:'warn', msg:prefix + '（内核热重载未确认：' + (res.reload_message || '稍后自动生效') + '）'};
    return {cls:'ok', msg:prefix + '，已热重载生效'};
  }

  function buildHtml(){
    var meta = typeOptMeta(state.type);
    var h = '<div class="m-note" style="margin-top:0">所有规则统一归入 <code>@@CUSTOM_RULE_GROUP@@</code> 独立策略组（可在 MetaCubeXD 切换直连或任意节点组），更新订阅时自动保留。</div>' +
      '<div class="r-tabs">' +
      '<button type="button" class="r-tab' + (state.tab === 'list' ? ' on' : '') + '" data-rtab="list">规则列表（' + state.rules.length + '）</button>' +
      '<button type="button" class="r-tab' + (state.tab === 'bulk' ? ' on' : '') + '" data-rtab="bulk">批量编辑 / 导入</button>' +
      '</div>';

    if(state.tab === 'list'){
      h += '<div class="r-builder">' +
        '<select class="m-inp r-type" id="ruleTypeSel" aria-label="规则类型">';
      for(var i=0;i<RULE_TYPE_OPTIONS.length;i++){
        var o = RULE_TYPE_OPTIONS[i];
        h += '<option value="' + esc(o.v) + '"' + (o.v === state.type ? ' selected' : '') + '>' + esc(o.lbl) + '</option>';
      }
      h += '</select>' +
        '<input class="m-inp r-val" id="newRuleInp" placeholder="' + esc(meta.ph) + '">' +
        '<button type="button" class="btn primary" id="addRuleBtn">添加</button>' +
        '</div>';
      if(meta.noRes){
        h += '<div class="r-opt"><label><input type="checkbox" id="ruleNoResChk"' + (state.noResolve ? ' checked' : '') + '> 附加 <code>no-resolve</code>（跳过本地 DNS 解析）</label></div>';
      }
      h += '<div class="r-presets"><span class="r-presets-lbl">常用预设：</span>';
      for(var p=0;p<RULE_PRESETS.length;p++){
        h += '<button type="button" class="r-preset" data-preset="' + p + '">' + esc(RULE_PRESETS[p].name) + '</button>';
      }
      h += '</div>';

      var q = state.filter.trim().toLowerCase();
      var shown = [];
      for(var k=0;k<state.rules.length;k++){
        if(!q || state.rules[k].toLowerCase().indexOf(q) >= 0) shown.push({idx:k, rule:state.rules[k]});
      }
      h += '<div class="r-tools">' +
        '<input class="m-inp" id="ruleFilterInp" placeholder="搜索规则…" value="' + esc(state.filter) + '">' +
        '<span class="r-count">' + (q ? ('匹配 ' + shown.length + ' / ' + state.rules.length + ' 条') : ('共 ' + state.rules.length + ' 条')) + '</span>' +
        '<button type="button" class="r-op" id="copyRulesBtn"' + (state.rules.length ? '' : ' disabled') + '>复制全部</button>' +
        '<button type="button" class="r-del" id="clearRulesBtn"' + (state.rules.length ? '' : ' disabled') + '>清空</button>' +
        '</div>';

      h += '<div class="r-list" id="rulesListBox">';
      if(!state.rules.length){
        h += '<div class="m-note" style="margin:10px 0;text-align:center">暂无自定义规则：可上方选择类型添加，或点常用预设一键导入。</div>';
      } else if(!shown.length){
        h += '<div class="m-note" style="margin:10px 0;text-align:center">没有匹配 “' + esc(state.filter) + '” 的规则</div>';
      } else {
        for(var j=0;j<shown.length;j++){
          var item = shown[j], idx = item.idx, sp = splitRuleParts(item.rule);
          if(state.editIdx === idx){
            h += '<div class="r-item"><div class="r-edit-row">' +
              '<input class="m-inp" id="editRuleInp" value="' + esc(item.rule) + '">' +
              '<button type="button" class="btn primary" id="saveEditRuleBtn">保存</button>' +
              '<button type="button" class="r-op" id="cancelEditRuleBtn">取消</button>' +
              '</div></div>';
          } else {
            h += '<div class="r-item">' +
              '<div class="r-main"><span class="r-badge">' + esc(sp.type) + '</span>' +
              '<span class="r-valtxt">' + esc(sp.val || item.rule) + '</span></div>' +
              '<div class="r-ops">' +
              '<button type="button" class="r-op" data-move="-1" data-idx="' + idx + '" title="上移"' + (idx === 0 || q ? ' disabled' : '') + '>↑</button>' +
              '<button type="button" class="r-op" data-move="1" data-idx="' + idx + '" title="下移"' + (idx === state.rules.length - 1 || q ? ' disabled' : '') + '>↓</button>' +
              '<button type="button" class="r-op" data-edit="' + idx + '">编辑</button>' +
              '<button type="button" class="r-del" data-rule="' + esc(item.rule) + '">删除</button>' +
              '</div></div>';
          }
        }
      }
      h += '</div>';
    } else {
      h += '<div class="m-note">每行一条规则（支持粘贴带 <code>- </code> 前缀的 Clash 配置片段，空行与 <code>#</code> 注释行自动忽略）。</div>' +
        '<textarea class="r-textarea" id="rulesBulkTa" placeholder="例如：&#10;DOMAIN-SUFFIX,openai.com&#10;IP-CIDR,1.1.1.1/32,no-resolve&#10;example.ai">' + esc(state.rules.join('\\n')) + '</textarea>' +
        '<div class="r-bulk-acts">' +
        '<button type="button" class="btn" id="bulkAddBtn">增量追加</button>' +
        '<button type="button" class="btn primary" id="bulkSetBtn">保存并覆盖全部</button>' +
        '</div>';
    }

    h += '<div class="r-status' + (state.statusCls ? (' ' + state.statusCls) : '') + '" id="rulesStatusNote">' + esc(state.statusText) + '</div>';
    return h;
  }

  var dlg = Modal.show({
    kind:'confirm', title:'自定义规则', body:buildHtml(), wide:true,
    buttons:[{label:'关闭', value:'close', style:'primary'}]
  });

  function repaint(focusId){
    dlg.swap({body:buildHtml()});
    bindEvents();
    if(focusId){
      var fel = document.getElementById(focusId);
      if(fel && fel.focus){ try{ fel.focus(); }catch(e){} }
    }
  }

  function setStatus(cls, msg){
    state.statusCls = cls || '';
    state.statusText = msg || '';
    var note = document.getElementById('rulesStatusNote');
    if(note){
      note.className = 'r-status' + (state.statusCls ? (' ' + state.statusCls) : '');
      note.textContent = state.statusText;
    }
  }

  async function applyMutate(payload, okPrefix, focusId){
    if(state.busy) return;
    state.busy = true;
    try{
      var r = await api('/api/custom_rules', 'POST', payload);
      if(!r.ok){
        setStatus('err', r.message || '操作失败');
        return false;
      }
      var fresh = await api('/api/custom_rules');
      if(fresh && fresh.ok) state.rules = fresh.rules || [];
      state.editIdx = -1;
      var st = formatReloadNote(okPrefix, r);
      state.statusCls = st.cls;
      state.statusText = st.msg;
      repaint(focusId);
      load();
      return true;
    }finally{
      state.busy = false;
    }
  }

  function parseBulkLines(raw){
    var out = [], lines = String(raw || '').split(/\\r?\\n/);
    for(var i=0;i<lines.length;i++){
      var s = lines[i].trim();
      if(!s || s.charAt(0) === '#') continue;
      s = s.replace(/^-\\s*/, '').trim();
      if(s) out.push(s);
    }
    return out;
  }

  function bindEvents(){
    var box = document.getElementById('mBody');
    if(!box) return;
    var tabs = box.querySelectorAll('[data-rtab]');
    for(var t=0;t<tabs.length;t++){
      tabs[t].onclick = function(){
        state.tab = this.getAttribute('data-rtab');
        state.editIdx = -1;
        setStatus('', '');
        repaint(state.tab === 'bulk' ? 'rulesBulkTa' : 'newRuleInp');
      };
    }

    if(state.tab === 'list'){
      var typeSel = document.getElementById('ruleTypeSel');
      if(typeSel){
        typeSel.onchange = function(){
          var draft = document.getElementById('newRuleInp') ? document.getElementById('newRuleInp').value : '';
          state.type = this.value;
          repaint('newRuleInp');
          var ni = document.getElementById('newRuleInp');
          if(ni) ni.value = draft;
        };
      }
      var noResChk = document.getElementById('ruleNoResChk');
      if(noResChk){
        noResChk.onchange = function(){ state.noResolve = !!this.checked; };
      }
      var addBtn = document.getElementById('addRuleBtn');
      var inp = document.getElementById('newRuleInp');
      async function doAdd(){
        var raw = inp ? inp.value.trim() : '';
        if(!raw){ setStatus('err', '请输入要添加的域名、IP 或规则内容'); if(inp) inp.focus(); return; }
        var rule = buildTypedRule(state.type, raw, state.noResolve);
        var ok = await applyMutate({action:'add', rule:rule}, '已添加规则', 'newRuleInp');
        if(ok && document.getElementById('newRuleInp')) document.getElementById('newRuleInp').value = '';
      }
      if(addBtn) addBtn.onclick = doAdd;
      if(inp) inp.onkeydown = function(e){
        if(e.isComposing || e.keyCode === 229) return;
        if(e.key === 'Enter'){ e.preventDefault(); e.stopPropagation(); doAdd(); }
      };

      var presets = box.querySelectorAll('[data-preset]');
      for(var p=0;p<presets.length;p++){
        presets[p].onclick = function(){
          var item = RULE_PRESETS[Number(this.getAttribute('data-preset'))];
          if(item) applyMutate({action:'add', rules:item.rules}, '已应用预设「' + item.name.replace('+ ','') + '」');
        };
      }

      var flt = document.getElementById('ruleFilterInp');
      if(flt){
        flt.oninput = function(){
          var pos = this.selectionStart;
          state.filter = this.value;
          repaint('ruleFilterInp');
          var f2 = document.getElementById('ruleFilterInp');
          if(f2 && pos != null){ try{ f2.setSelectionRange(pos, pos); }catch(e){} }
        };
      }

      var copyBtn = document.getElementById('copyRulesBtn');
      if(copyBtn){
        copyBtn.onclick = async function(){
          var txt = state.rules.join('\\n');
          try{
            if(navigator.clipboard && navigator.clipboard.writeText){
              await navigator.clipboard.writeText(txt);
            } else {
              var ta = document.createElement('textarea');
              ta.value = txt; document.body.appendChild(ta); ta.select();
              document.execCommand('copy'); document.body.removeChild(ta);
            }
            setStatus('ok', '已复制 ' + state.rules.length + ' 条规则到剪贴板');
          }catch(e){
            setStatus('err', '复制失败，可切到「批量编辑」手动全选复制');
          }
        };
      }

      var clrBtn = document.getElementById('clearRulesBtn');
      if(clrBtn){
        clrBtn.onclick = function(){
          if(!state.rules.length) return;
          if(this.getAttribute('data-armed') !== '1'){
            this.setAttribute('data-armed', '1');
            this.textContent = '确认清空?';
            setStatus('warn', '再次点击「确认清空?」将移除全部自定义规则');
            return;
          }
          applyMutate({action:'set', rules:[]}, '已清空全部自定义规则');
        };
      }

      var moves = box.querySelectorAll('[data-move]');
      for(var m=0;m<moves.length;m++){
        moves[m].onclick = function(){
          var idx = Number(this.getAttribute('data-idx'));
          var delta = Number(this.getAttribute('data-move'));
          var target = idx + delta;
          if(target < 0 || target >= state.rules.length) return;
          var next = state.rules.slice();
          var tmp = next[idx]; next[idx] = next[target]; next[target] = tmp;
          applyMutate({action:'set', rules:next}, '已调整规则顺序');
        };
      }

      var edits = box.querySelectorAll('[data-edit]');
      for(var ed=0;ed<edits.length;ed++){
        edits[ed].onclick = function(){
          state.editIdx = Number(this.getAttribute('data-edit'));
          repaint('editRuleInp');
        };
      }

      var saveEditBtn = document.getElementById('saveEditRuleBtn');
      var cancelEditBtn = document.getElementById('cancelEditRuleBtn');
      var editInp = document.getElementById('editRuleInp');
      function doSaveEdit(){
        var v = editInp ? editInp.value.trim() : '';
        if(!v){ setStatus('err', '规则内容不能为空'); return; }
        var next = state.rules.slice();
        next[state.editIdx] = v;
        applyMutate({action:'set', rules:next}, '已更新规则');
      }
      if(saveEditBtn) saveEditBtn.onclick = doSaveEdit;
      if(cancelEditBtn) cancelEditBtn.onclick = function(){ state.editIdx = -1; repaint(); };
      if(editInp) editInp.onkeydown = function(e){
        if(e.isComposing || e.keyCode === 229) return;
        if(e.key === 'Enter'){ e.preventDefault(); e.stopPropagation(); doSaveEdit(); }
        else if(e.key === 'Escape'){ e.preventDefault(); e.stopPropagation(); state.editIdx = -1; repaint(); }
      };

      var dels = box.querySelectorAll('.r-del[data-rule]');
      for(var i=0;i<dels.length;i++){
        dels[i].onclick = function(){
          var rule = this.getAttribute('data-rule');
          applyMutate({action:'remove', rule:rule}, '已删除规则');
        };
      }
    } else {
      var ta = document.getElementById('rulesBulkTa');
      var bAdd = document.getElementById('bulkAddBtn');
      var bSet = document.getElementById('bulkSetBtn');
      if(bAdd) bAdd.onclick = function(){
        var arr = parseBulkLines(ta ? ta.value : '');
        if(!arr.length){ setStatus('err', '没有可追加的有效规则行'); return; }
        applyMutate({action:'add', rules:arr}, '已增量追加 ' + arr.length + ' 条输入');
      };
      if(bSet) bSet.onclick = function(){
        var arr = parseBulkLines(ta ? ta.value : '');
        applyMutate({action:'set', rules:arr}, '已保存覆盖（共 ' + arr.length + ' 条）');
      };
    }
  }
  bindEvents();
  await dlg.result;
}

async function toggleSysProxy(enableTarget){
  var r = await api('/api/system_proxy', 'POST', {enable: !!enableTarget});
  if(!r.ok){
    await Modal.result('系统代理设置失败', '<div>' + esc(r.message || '') + '</div>', false);
  }
  loadSysProxy();
}

async function loadSysProxy(){
  var row = document.getElementById('sysProxyRow');
  var el = document.getElementById('sysProxy');
  if(!row || !el) return;
  try{
    var sp = await api('/api/system_proxy');
    if(!sp.supported){ row.style.display = 'none'; return; }
    row.style.display = '';
    if(sp.is_ours){
      var txt = '已开启（' + esc(sp.server || '127.0.0.1:@@PROXY_PORT@@') + '）';
      if(sp.has_backup && sp.backup_server){
        txt += ' · 关闭恢复 ' + esc(sp.backup_server);
      }
      el.innerHTML = '<span style="color:var(--ok)">' + txt + '</span>';
      el.onclick = function(){ toggleSysProxy(false); };
    } else if(sp.external || sp.enabled){
      el.innerHTML = '<span style="color:var(--warn)">外部代理生效中（' + esc(sp.server || '其他代理') + ' · 点击接管为本机 127.0.0.1:@@PROXY_PORT@@）</span>';
      el.onclick = function(){ toggleSysProxy(true); };
    } else {
      el.innerHTML = '<span style="color:var(--text-3)">未开启（点击开启）</span>';
      el.onclick = function(){ toggleSysProxy(true); };
    }
  }catch(e){}
}

async function coreControlModal(d){
  if(!d || !d.managed_core) return;
  var btns = [{label:'取消', value:'cancel', style:'ghost'}];
  if(d.core_running){
    btns.push({label:'停止内核', value:'stop', style:'danger'});
    btns.push({label:'重启内核', value:'restart', style:'primary', focus:true});
  } else {
    btns.push({label:'启动内核', value:'start', style:'primary', focus:true});
  }
  var act = await Modal.show({
    kind:'confirm', title:'内核进程控制',
    body:'<div>当前状态：<b>' + (d.core_running ? '运行中' : '已停止') + '</b></div>',
    buttons:btns
  }).result;
  if(act !== 'start' && act !== 'stop' && act !== 'restart') return;
  var r = await api('/api/core/control', 'POST', {action:act});
  await Modal.result(r.ok ? '操作完成' : '操作失败', '<div>' + esc(r.message || '') + '</div>', !!r.ok);
  load();
}

var _loadingStatus = false;
async function load(){
  if(_loadingStatus) return;
  _loadingStatus = true;
  try{
    var d = await api('/api/status', 'GET', null, 8000);
    if(!d || d.network_error){
      var apiEl0 = document.getElementById('api');
      var dotEl0 = document.getElementById('apiDot');
      var stText0 = document.getElementById('apiStateText');
      if(apiEl0){ apiEl0.textContent = '断开'; apiEl0.className = 'pill down'; }
      if(dotEl0) dotEl0.className = 'dot off';
      if(stText0){ stText0.textContent = '连接断开'; stText0.style.color = 'var(--err)'; }
      return;
    }
    window._lastStatus = d;
    var apiEl = document.getElementById('api');
    var dotEl = document.getElementById('apiDot');
    var stText = document.getElementById('apiStateText');
    if(d.ok){
      apiEl.textContent = '在线'; apiEl.className = 'pill ok';
      if(dotEl) dotEl.className = 'dot on pulse';
      if(stText){ stText.textContent = '在线'; stText.style.color = 'var(--ok)'; }
    } else {
      apiEl.textContent = '离线'; apiEl.className = 'pill down';
      if(dotEl) dotEl.className = 'dot off';
      if(stText){ stText.textContent = '离线'; stText.style.color = 'var(--err)'; }
    }
    if(d.managed_core){
      apiEl.style.cursor = 'pointer';
      apiEl.title = '点击控制内核启停 / 重启';
      apiEl.onclick = function(){ coreControlModal(d); };
    } else {
      apiEl.style.cursor = '';
      apiEl.onclick = null;
    }

    var tasks = d.tasks || {};

    var ver = document.getElementById('ver');
    if(!BUSY.core && !(tasks.core && tasks.core.running)){
      ver.textContent = d.version ? 'v' + d.version : '—';
      ver.style.color = 'var(--accent)';
      ver.onclick = updateCore;
      ver.title = '点击检查并更新内核';
    } else { ver.textContent = '更新中…'; ver.onclick = null; }

    var pv = document.getElementById('panelVer');
    if(!BUSY.panel && !(tasks.panel && tasks.panel.running)){
      pv.onclick = updatePanel;
      pv.style.color = 'var(--accent)';
      if(d.panel_version){
        pv.textContent = 'v' + d.panel_version;
        pv.title = '点击检查并更新内置面板（不中断代理）';
      } else if(d.panel_installed){
        pv.textContent = '已安装（版本未知）';
        pv.title = '面板文件已就位但没有版本标记（内核自动下载所致）：点击可装上官方版并记录版本';
      } else if(d.panel_served){
        pv.textContent = '已挂载';
        pv.title = '点击安装面板文件';
      } else {
        pv.textContent = '未安装';
        pv.title = '点击安装内置面板（MetaCubeXD，装到 @@API_PORT@@@@PANEL_PATH@@）';
      }
    } else { pv.textContent = '更新中…'; pv.onclick = null; }

    document.getElementById('mode').textContent = d.mode || '—';
    var pxTxt = d.proxies == null ? '—' : d.proxies;
    var rlTxt = d.rules == null ? '—' : d.rules;
    document.getElementById('nodes').textContent = pxTxt;
    document.getElementById('rules').textContent = rlTxt;
    var ns = document.getElementById('nodesSum'); if(ns) ns.textContent = pxTxt;
    var rs = document.getElementById('rulesSum'); if(rs) rs.textContent = rlTxt;
    var crEl = document.getElementById('customRules');
    if(crEl){
      crEl.textContent = (d.custom_rules == null ? 0 : d.custom_rules) + ' 条';
      crEl.onclick = manageRules;
    }
    var av = document.getElementById('appVer');
    if(av && d.app_version) av.textContent = 'v' + d.app_version;

    // 订阅：未配置灰 / 有节点绿 / 无节点灰（点击可配置或手动更新，首次自动获取）
    var subsEl = document.getElementById('subs');
    if(BUSY.subscription || (tasks.subscription && tasks.subscription.running)){
      subsEl.textContent = '获取中…'; subsEl.onclick = null;
    } else {
      subsEl.style.cursor = 'pointer';
      subsEl.onclick = manageSub;
      subsEl.title = '点击配置或更新订阅';
      if(d.subscription_configured){
        var nm = d.subscription_name || '订阅配置', n = d.sub_proxies || 0;
        if(n > 0){
          subsEl.innerHTML = '<span style="color:var(--ok)">' + esc(nm) + ' · 已启用</span>';
          window._subAuto = true;
        } else {
          subsEl.innerHTML = '<span style="color:var(--text-3)">' + esc(nm) + ' · 未获取到节点</span>';
          if(!window._subAuto){ window._subAuto = true; setTimeout(updateSub, 400); }
        }
      } else {
        subsEl.innerHTML = '<span style="color:var(--text-3)">未配置（点击配置）</span>';
        window._subAuto = true;
      }
    }
    if(d.system_proxy_supported){ loadSysProxy(); }
    else { var sr = document.getElementById('sysProxyRow'); if(sr) sr.style.display = 'none'; }
    syncInitBanner(d);
  }catch(e){}
  finally{ _loadingStatus = false; }
}
/* ── 四态主题切换（跟随系统 / 亮色 / 暗色 / 狂野派，对齐 CreditDaddy） ── */
var THEME_KEY = 'mihomo-core-theme';
function resolveThemeMode(mode){
  if(mode === 'brutal') return 'brutal';
  if(mode === 'dark') return 'dark';
  if(mode === 'light') return 'light';
  return (window.matchMedia && window.matchMedia('(prefers-color-scheme: dark)').matches) ? 'dark' : 'light';
}
function applyThemeMode(mode){
  mode = (mode === 'light' || mode === 'dark' || mode === 'brutal') ? mode : 'auto';
  try{ localStorage.setItem(THEME_KEY, mode); }catch(e){}
  var actual = resolveThemeMode(mode);
  if(actual === 'dark' || actual === 'brutal') document.documentElement.setAttribute('data-theme', actual);
  else document.documentElement.removeAttribute('data-theme');
  var meta = document.getElementById('metaThemeColor');
  if(meta) meta.setAttribute('content', actual === 'dark' ? '#0a0a0c' : (actual === 'brutal' ? '#fff6e5' : '#f5f6f8'));
  var segs = document.querySelectorAll('#themeSeg .seg-btn');
  for(var i=0;i<segs.length;i++){
    segs[i].classList.toggle('on', segs[i].getAttribute('data-theme-mode') === mode);
  }
}
function closeHeaderMenu(){
  var pop = document.getElementById('hmenuPop');
  if(pop) pop.classList.remove('show');
}
(function initHeaderMenuAndTheme(){
  var saved = 'auto';
  try{ saved = localStorage.getItem(THEME_KEY) || 'auto'; }catch(e){}
  applyThemeMode(saved);
  if(window.matchMedia){
    var mq = window.matchMedia('(prefers-color-scheme: dark)');
    var onSys = function(){
      var cur = 'auto';
      try{ cur = localStorage.getItem(THEME_KEY) || 'auto'; }catch(e){}
      if(cur === 'auto') applyThemeMode('auto');
    };
    if(mq.addEventListener) mq.addEventListener('change', onSys);
    else if(mq.addListener) mq.addListener(onSys);
  }
  var seg = document.getElementById('themeSeg');
  if(seg){
    seg.addEventListener('click', function(e){
      var b = e.target && e.target.closest ? e.target.closest('[data-theme-mode]') : null;
      if(!b) return;
      applyThemeMode(b.getAttribute('data-theme-mode'));
    });
  }
  var btn = document.getElementById('btnHeaderMenu');
  var pop = document.getElementById('hmenuPop');
  if(btn && pop){
    btn.addEventListener('click', function(e){
      e.stopPropagation();
      pop.classList.toggle('show');
    });
    pop.addEventListener('click', function(e){ e.stopPropagation(); });
    document.addEventListener('click', closeHeaderMenu);
  }
})();
load(); setInterval(load, 5000);
</script></body></html>
"""


def render_page(note=None):
    """渲染状态页。note='panel_not_ready' 时提示面板尚未挂载（桌面图标走这条路进来）。"""
    hint = ""
    if note == "panel_not_ready":
        hint = ('<div class="notice">'
                '面板还没挂载到内核上：点下面「面板版本」安装并挂载，'
                '或在应用中心重启应用后重试。</div>')
    out = (PAGE
           .replace("@@HINT@@", hint)
           .replace("@@HOST@@", LAN_IP)
           .replace("@@BRAND@@", BRAND)
           .replace("@@APP_VERSION@@", APP_VERSION)
           .replace("@@PROXY_PORT@@", str(PROXY_PORT))
           .replace("@@API_PORT@@", str(API_PORT))
           .replace("@@PANEL_PATH@@", PANEL_PATH)
           .replace("@@CUSTOM_RULE_GROUP@@", html.escape(CUSTOM_RULE_GROUP))
           .replace("@@PANEL_BTN_VER@@", _panel_home_tag())
           .replace("@@SETUP_MODE@@", "1" if note == "setup" else "0"))
    return out


# ─────────────────────────────────────────────────────────────────
# HTTP 层
# ─────────────────────────────────────────────────────────────────
MUTATING = {"/api/update_subscription", "/api/update_core", "/api/update_panel",
            "/api/custom_rules", "/api/config_test", "/api/subscription",
            "/api/core/control", "/api/system_proxy", "/api/shutdown"}


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "mihomo-core-status/" + APP_VERSION

    def log_message(self, *a):  # 静默
        pass

    # ── 基础响应 ─────────────────────────────────
    def _send(self, code, body, ctype, extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            extra_hdrs = dict(extra or {})
            if not any(k.lower() == "cache-control" for k in extra_hdrs):
                self.send_header("Cache-Control", "no-store")
            for k, v in extra_hdrs.items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False), "application/json; charset=utf-8")

    def _authorized(self):
        if not API_KEY:
            return True
        given = (self.headers.get("X-Api-Key") or
                 urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("key", [""])[0])
        try:
            return bool(given) and _consteq(given, API_KEY)
        except Exception:
            return False

    def _read_raw_body(self):
        """读取请求体（限长）。HTTP/1.1 keep-alive 下必须读完，否则下个请求会错位。"""
        try:
            length = int(self.headers.get("Content-Length", 0) or 0)
        except ValueError:
            return (None, "Content-Length 非法")
        if length < 0:
            return (None, "Content-Length 非法")
        if length > MAX_BODY_BYTES:
            # 超限时丢弃剩余字节，保持连接一致
            left = length
            while left > 0:
                chunk = self.rfile.read(min(left, 65536))
                if not chunk:
                    break
                left -= len(chunk)
            return (None, "请求体过大（>%d 字节）" % MAX_BODY_BYTES)
        return (self.rfile.read(length) if length else b"", None)

    @staticmethod
    def _json_body(raw):
        """把已读出的请求体解析成 dict。返回 (payload, 错误)。"""
        if not raw:
            return ({}, None)
        try:
            data = json.loads(raw.decode("utf-8", "replace"))
        except Exception:
            return (None, "请求体不是合法 JSON")
        if not isinstance(data, dict):
            return (None, "请求体必须是 JSON 对象")
        return (data, None)

    # ── 任务执行：占用 + 释放 ─────────────────────
    def _run_task(self, task, fn, *args, **kw):
        """长任务统一入口：占用互斥槽 → 执行 → 记录进度 → 返回。

        HTTP 状态码只表达「请求是否被受理」：成功受理一律 200，业务成败看 JSON 里的 ok；
        忙（409）/ 未授权（401）/ 入参错误（400）才用非 200，方便 curl -f 与监控脚本区分。
        kw 里的 deprecated 是响应附注，不传给 fn。
        """
        note = kw.pop("deprecated", None)
        if not task.try_start():
            self._json({"ok": False, "busy": True,
                        "message": "已有更新任务在进行中（%s），请等待完成后再试" % task.name}, 409)
            return
        try:
            result = fn(*args, **kw)
        except Exception as e:
            result = {"ok": False, "message": "内部错误 %s: %s" % (type(e).__name__, e)}
        finally:
            task.finish(bool(result.get("ok")), result.get("message", ""), result)
        if note:
            result = dict(result)
            result["deprecated"] = note
        self._json(result, 200)

    # ── GET ─────────────────────────────────────
    def do_GET(self):  # noqa: N802
        path, query = _split(self.path)
        # 兼容旧用法：v1.1.5 及文档里这两个更新接口是 GET，已有脚本/cron 在用。
        # 保留可用（同样受互斥与鉴权约束），但提示改用 POST。
        if path == "/api/update_subscription":
            if not self._authorized():
                self._json({"ok": False, "message": "未授权：需要 API 密钥"}, 401)
                return
            self._run_task(TASKS["subscription"], do_update_subscription,
                           TASKS["subscription"], deprecated="GET 已弃用，请改用 POST /api/update_subscription")
            return
        if path == "/api/update_core":
            if not self._authorized():
                self._json({"ok": False, "message": "未授权：需要 API 密钥"}, 401)
                return
            self._run_task(TASKS["core"], do_update_core, TASKS["core"],
                           deprecated="GET 已弃用，请改用 POST /api/update_core")
            return
        if path == "/api/status":
            self._safe(status_payload)
        elif path == "/api/health":
            panel = panel_state()
            self._safe(lambda: {"ok": True, "app_version": APP_VERSION,
                               "core_version": api_version(), "panel_version": panel["version"],
                               "panel_installed": panel["installed"], "panel_served": panel["served"],
                               "arch": core_arch(), "auth": bool(API_KEY), "time": int(time.time())})
        elif path == "/api/task_status":
            name = (query.get("name") or "").strip()
            t = TASKS.get(name)
            if not t:
                self._json({"ok": False, "message": "未知任务：%s" % (name or "?")}, 404)
            else:
                self._json(t.snapshot())
        elif path == "/api/core_check":
            self._safe(do_core_check)
        elif path == "/api/panel_check":
            self._safe(do_panel_check)
        elif path == "/api/custom_rules":
            rules = read_rules()
            self._json({"ok": True, "rules": rules, "count": len(rules),
                        "path": CUSTOM_RULES_PATH})
        elif path == "/api/subscription":
            name, url = read_subscription_url()
            masked = bool(url and not self._authorized())
            show_url = _mask_url(url) if masked else url
            self._json({"ok": True, "configured": bool(url), "name": name, "url": show_url,
                        "masked": masked})
        elif path == "/api/system_proxy":
            if not ALLOW_SYS_PROXY:
                self._json({"ok": True, "supported": False, "enabled": False, "server": "",
                            "is_ours": False, "external": False})
            else:
                self._safe(lambda: core_manager.get_system_proxy_status(
                    expected_port=int(PROXY_PORT), data_dir=DATA_DIR))
        elif path == "/api/panel_version":
            panel = panel_state()
            if panel["installed"]:
                self._json({"ok": True, "version": panel["version"],
                            "served": panel["served"], "path": PANEL_PATH,
                            "message": "" if panel["version"] else "版本未知（内核自动下载的面板没有版本标记）"})
            else:
                self._json({"ok": False, "installed": False, "served": False,
                            "message": "面板未安装（%s 无文件）" % PANEL_PATH})
        elif path == "/api/logs":
            try:
                n = max(1, min(2000, int(query.get("tail", "200"))))
            except ValueError:
                n = 200
            self._safe(lambda: tail_log(n))
        elif path in ("/", "/index.html"):
            self._send(200, render_page(), "text/html; charset=utf-8")
        elif path in ("/setup", "/init"):
            self._send(200, render_page(note="setup"), "text/html; charset=utf-8")
        elif path == "/_api" or path.startswith("/_api/"):
            return self._handle_api()
        elif path == "/ui":
            # 桌面图标入口（app/ui/config 指向 :9092/ui/）：内核已挂面板时跳到 /ui/
            # 让前端相对资源（config.js / _nuxt）落在 /ui/ 下；未挂载时退回状态页提示。
            if panel_served():
                sp = urllib.parse.urlsplit(self.path)
                loc = "ui/" + (("?" + sp.query) if sp.query else "")
                self.send_response(302)
                self.send_header("Location", loc)
                self.send_header("Content-Length", "0")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
            else:
                self._send(200, render_page(note="panel_not_ready"),
                           "text/html; charset=utf-8")
        elif path.startswith("/ui/"):
            return self._handle_ui()
        else:
            self._send(200, render_page(), "text/html; charset=utf-8")

    @staticmethod
    def _has_traversal(raw_subpath):
        decoded = urllib.parse.unquote(raw_subpath or "/")
        if "\\" in decoded:
            return True
        for seg in decoded.split("/"):
            if seg == "..":
                return True
        return False

    def _ui_target(self, raw_path):
        """把 /ui/* 映射到 CLASH_API/ui/*。拒绝越界（../、%2e%2e、反斜杠）。"""
        sp = urllib.parse.urlsplit(raw_path)
        if self._has_traversal(sp.path):
            return None, None
        raw_p = sp.path or "/"
        norm = posixpath.normpath("/" + raw_p.lstrip("/"))
        if raw_p.endswith("/") and not norm.endswith("/"):
            norm += "/"
        if norm == "/ui":
            norm = "/ui/"
        if ".." in norm.split("/") or not (norm == "/ui/" or norm.startswith("/ui/")):
            return None, None
        base, _, _, _, _ = _clash_api_parts()
        url = base + norm + (("?" + sp.query) if sp.query else "")
        return norm, url

    def _api_target(self, raw_path):
        """把 /_api/* 映射到上游 Mihomo API 路径（含 query）。拒绝越界。"""
        sp = urllib.parse.urlsplit(raw_path)
        if self._has_traversal(sp.path):
            return None
        path = sp.path or "/"
        if path == "/_api":
            sub = "/"
        elif path.startswith("/_api/"):
            sub = path[len("/_api"):]
        else:
            return None
        norm = posixpath.normpath("/" + sub.lstrip("/"))
        if sub.endswith("/") and norm != "/":
            norm += "/"
        if ".." in norm.split("/"):
            return None
        _, _, _, _, base_path = _clash_api_parts()
        target = base_path + norm
        if sp.query:
            target += "?" + sp.query
        return target

    def _fetch_ui(self, url, timeout=15):
        req = urllib.request.Request(
            url, headers={"User-Agent": UA, "Accept": "*/*", "Accept-Encoding": "identity"},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read(MAX_PROXY_BYTES + 1)
            if len(data) > MAX_PROXY_BYTES:
                raise HttpTooBig()
            headers = {}
            ctype = r.getheader("Content-Type") or "application/octet-stream"
            for k, v in r.getheaders():
                if k.lower() not in PROXY_HOP_BY_HOP:
                    headers.setdefault(k, v)
            return r.status, ctype, data, headers

    def _serve_ui_config(self, url):
        """为同源反代入口生成 config.js（保留浮钮并注入同源 /_api 后端地址）。"""
        cfg_text = None
        try:
            _st, _ct, data, _hdrs = self._fetch_ui(url, timeout=8)
            cfg_text = data.decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code == 404 and panel_served():
                cfg_text = "window.__METACUBEXD_CONFIG__ = {\n  defaultBackendURL: '',\n  githubToken: '',\n};\n"
            else:
                return self._send(e.code, e.read()[:65536] if e.fp else b"",
                                  e.headers.get("Content-Type") or "text/plain; charset=utf-8")
        except HttpTooBig:
            return self._send(502, "upstream config.js too large", "text/plain; charset=utf-8")
        except Exception as e:
            _log("ui config proxy %s failed: %r" % (url, e))
            return self._send(502, "mihomo-core UI 不可达", "text/plain; charset=utf-8")

        if PANEL_HOME_BEGIN not in cfg_text:
            cfg_text = cfg_text.rstrip("\n") + "\n" + PANEL_HOME_JS + "\n"
        out = "window.__MIHOMO_STATUS_PROXY__ = true;\n" + cfg_text.rstrip("\n") + "\n" + PROXY_CONFIG_TAIL
        self._send(200, out, "application/javascript; charset=utf-8", {"Cache-Control": "no-store"})

    def _handle_ui(self):
        norm, url = self._ui_target(self.path)
        if url is None:
            return self._send(400, "bad path", "text/plain; charset=utf-8")
        if norm == "/ui/config.js":
            return self._serve_ui_config(url)
        if norm == "/ui/":
            try:
                status, ctype, data, headers = self._fetch_ui(url, timeout=6)
                head = data[:256].decode("utf-8", "replace").lower()
                if status == 200 and ("<" in head or "doctype" in head):
                    _PANEL_SERVED_CACHE["ts"] = time.time()
                    _PANEL_SERVED_CACHE["val"] = True
                    headers["Cache-Control"] = "no-store"
                    return self._send(status, data, ctype, headers)
            except HttpTooBig:
                return self._send(502, "upstream response too large", "text/plain; charset=utf-8")
            except Exception:
                pass
            return self._send(200, render_page(note="panel_not_ready"), "text/html; charset=utf-8")

        base, _, _, _, _ = _clash_api_parts()
        try:
            status, ctype, data, headers = self._fetch_ui(url, timeout=15)
            if "html" in ctype.lower():
                headers["Cache-Control"] = "no-store"
            self._send(status, data, ctype, headers)
        except HttpTooBig:
            self._send(502, "upstream response too large", "text/plain; charset=utf-8")
        except urllib.error.HTTPError as e:
            if e.code == 404 and "." not in posixpath.basename(norm):
                try:
                    status, ctype, data, headers = self._fetch_ui(base + "/ui/", timeout=6)
                    head = data[:256].decode("utf-8", "replace").lower()
                    if status == 200 and ("<" in head or "doctype" in head):
                        headers["Cache-Control"] = "no-store"
                        return self._send(status, data, ctype, headers)
                except Exception:
                    pass
            self._send(e.code, e.read()[:65536] if e.fp else b"",
                       e.headers.get("Content-Type") or "text/plain; charset=utf-8")
        except Exception as e:
            _log("ui proxy %s failed: %r" % (url, e))
            self._send(502, "mihomo-core UI 不可达", "text/plain; charset=utf-8")

    def _is_ws_upgrade(self):
        upgrade = (self.headers.get("Upgrade") or "").strip().lower()
        conn = (self.headers.get("Connection") or "").lower()
        return self.command == "GET" and upgrade == "websocket" and "upgrade" in conn

    def _handle_api(self):
        if self._is_ws_upgrade():
            return self._proxy_websocket()
        return self._proxy_api()

    def _proxy_api(self):
        target = self._api_target(self.path)
        if target is None:
            return self._send(400, "bad path", "text/plain; charset=utf-8")
        try:
            length = int(self.headers.get("Content-Length", 0) or 0)
        except ValueError:
            return self._send(400, "invalid content-length", "text/plain; charset=utf-8")
        if length < 0 or length > MAX_PROXY_BYTES:
            return self._send(413, "request entity too large", "text/plain; charset=utf-8")
        body = self.rfile.read(length) if length else None

        _base, scheme, host, port, _bp = _clash_api_parts()
        fwd_headers = {"Host": "%s:%d" % (host, port), "Accept-Encoding": "identity"}
        for k, v in self.headers.items():
            if k.lower() not in REQ_HOP_BY_HOP:
                fwd_headers[k] = v

        conn = None
        try:
            cls = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
            conn = cls(host, port, timeout=API_PROXY_TIMEOUT)
            conn.request(self.command, target, body=body, headers=fwd_headers)
            resp = conn.getresponse()
            no_body = self.command == "HEAD" or resp.status in (204, 304) or (100 <= resp.status < 200)
            resp_body = b"" if no_body else resp.read(MAX_PROXY_BYTES + 1)
            if len(resp_body) > MAX_PROXY_BYTES:
                return self._send(502, "upstream response too large", "text/plain; charset=utf-8")

            self.send_response(resp.status)
            for k, v in resp.getheaders():
                if k.lower() not in PROXY_HOP_BY_HOP:
                    self.send_header(k, v)
            if not no_body:
                self.send_header("Content-Length", str(len(resp_body)))
            self.end_headers()
            if resp_body and self.command != "HEAD":
                self.wfile.write(resp_body)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:
            _log("api proxy %s %s failed: %r" % (self.command, target, e))
            self._json({"ok": False, "message": "mihomo-core API 不可达"}, 502)
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    def _proxy_websocket(self):
        target = self._api_target(self.path)
        if target is None:
            return self._send(400, "bad path", "text/plain; charset=utf-8")

        _base, scheme, host, port, _bp = _clash_api_parts()
        if scheme == "https":
            return self._send(502, "websocket over https upstream unsupported", "text/plain; charset=utf-8")

        up = None
        try:
            up = socket.create_connection((host, port), timeout=API_PROXY_TIMEOUT)
            lines = ["GET %s HTTP/1.1" % target]
            has_host = False
            for k, v in self.headers.items():
                kl = k.lower()
                if kl.startswith("proxy-"):
                    continue
                if kl == "host":
                    lines.append("Host: %s:%d" % (host, port))
                    has_host = True
                else:
                    lines.append("%s: %s" % (k, v))
            if not has_host:
                lines.append("Host: %s:%d" % (host, port))
            req_raw = ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1", "replace")
            up.sendall(req_raw)

            buf = b""
            while b"\r\n\r\n" not in buf:
                chunk = up.recv(4096)
                if not chunk:
                    break
                buf += chunk
                if len(buf) > 65536:
                    break
            if b"\r\n\r\n" not in buf:
                return self._send(502, "bad upstream websocket handshake", "text/plain; charset=utf-8")

            head_end = buf.index(b"\r\n\r\n") + 4
            head_bytes = buf[:head_end]
            extra = buf[head_end:]

            status_line = head_bytes.split(b"\r\n", 1)[0]
            parts = status_line.split(b" ", 2)
            is_101 = len(parts) >= 2 and parts[1] == b"101"

            client_sock = self.connection
            client_sock.sendall(head_bytes)
            if extra:
                client_sock.sendall(extra)

            if not is_101:
                self.close_connection = True
                return

            self.close_connection = True
            up.settimeout(None)
            client_sock.settimeout(None)
            while True:
                rlist, _, _ = select.select([client_sock, up], [], [], 300)
                if not rlist:
                    continue
                for s in rlist:
                    data = s.recv(65536)
                    if not data:
                        return
                    dst = up if s is client_sock else client_sock
                    dst.sendall(data)
        except (BrokenPipeError, ConnectionResetError, OSError) as e:
            _log("ws proxy %s ended: %r" % (target, e))
            self.close_connection = True
        finally:
            if up is not None:
                try:
                    up.close()
                except Exception:
                    pass

    def do_HEAD(self):  # noqa: N802
        self.do_GET()

    def _safe(self, fn):
        try:
            self._json(fn())
        except Exception as e:
            self._json({"ok": False, "message": "内部错误 %s: %s" % (type(e).__name__, e)}, 500)

    # ── POST ────────────────────────────────────
    def do_POST(self):  # noqa: N802
        path, _query = _split(self.path)
        if path == "/_api" or path.startswith("/_api/"):
            return self._handle_api()
        # 先读完请求体：keep-alive 下不读完会让下一个请求错位
        raw, err = self._read_raw_body()
        if err:
            self._json({"ok": False, "message": err}, 400)
            return
        if path in MUTATING and not self._authorized():
            self._json({"ok": False, "message": "未授权：需要 API 密钥"}, 401)
            return
        if path == "/api/update_subscription":
            self._run_task(TASKS["subscription"], do_update_subscription, TASKS["subscription"])
        elif path == "/api/update_core":
            # 故意忽略请求体：下载源只能由服务端查询，不接受客户端指定 URL
            self._run_task(TASKS["core"], do_update_core, TASKS["core"])
        elif path == "/api/update_panel":
            self._run_task(TASKS["panel"], do_update_panel, TASKS["panel"])
        elif path == "/api/config_test":
            self._safe(lambda: dict(zip(("ok", "message"), run_config_test(CONFIG_PATH)),
                       path=CONFIG_PATH))
        elif path == "/api/custom_rules":
            payload, perr = self._json_body(raw)
            if perr:
                self._json({"ok": False, "message": perr}, 400)
                return
            self._custom_rules(payload or {})
        elif path == "/api/subscription":
            payload, perr = self._json_body(raw)
            if perr:
                self._json({"ok": False, "message": perr}, 400)
                return
            self._handle_subscription(payload or {})
        elif path == "/api/core/control":
            payload, perr = self._json_body(raw)
            if perr:
                self._json({"ok": False, "message": perr}, 400)
                return
            self._handle_core_control(payload or {})
        elif path == "/api/system_proxy":
            payload, perr = self._json_body(raw)
            if perr:
                self._json({"ok": False, "message": perr}, 400)
                return
            if not ALLOW_SYS_PROXY:
                self._json({"ok": False, "supported": False, "message": "当前平台未启用系统代理控制"}, 400)
                return
            en = bool((payload or {}).get("enable"))
            host = (payload or {}).get("host") or "127.0.0.1"
            restore = bool((payload or {}).get("restore", True))
            self._safe(lambda: core_manager.set_system_proxy(
                en, int(PROXY_PORT), str(host), data_dir=DATA_DIR, restore=restore))
        elif path == "/api/shutdown":
            if os.environ.get("MIHOMO_ALLOW_SHUTDOWN") != "1":
                self._json({"ok": False, "message": "未启用远程关闭"}, 403)
                return
            self._json({"ok": True, "message": "正在停止服务"})
            def _stop_all():
                time.sleep(0.15)
                if CORE_MANAGER is not None:
                    CORE_MANAGER.stop()
                if _HTTPD_REF is not None:
                    try:
                        _HTTPD_REF.shutdown()
                    except Exception:
                        pass
            threading.Thread(target=_stop_all, daemon=True).start()
        else:
            self._json({"ok": False, "message": "not found"}, 404)

    def do_DELETE(self):  # noqa: N802
        path, _query = _split(self.path)
        if path == "/_api" or path.startswith("/_api/"):
            return self._handle_api()
        if path == "/api/custom_rules":
            if not self._authorized():
                self._json({"ok": False, "message": "未授权：需要 API 密钥"}, 401)
                return
            self._custom_rules({"action": "remove", "rule": _query.get("rule", "")})
        else:
            self._json({"ok": False, "message": "not found"}, 404)

    def _dispatch_api_other(self):
        path, _query = _split(self.path)
        if path == "/_api" or path.startswith("/_api/"):
            return self._handle_api()
        self._json({"ok": False, "message": "不支持的请求方法"}, 405)

    def do_PUT(self):  # noqa: N802
        self._dispatch_api_other()

    def do_PATCH(self):  # noqa: N802
        self._dispatch_api_other()

    def do_OPTIONS(self):  # noqa: N802
        self._dispatch_api_other()

    # ── 自定义规则增删 ───────────────────────────
    def _custom_rules(self, payload):
        action = (payload.get("action") or "add").strip().lower()
        items = payload.get("rules")
        if items is None:
            items = payload.get("rule") or ""
        result, code = apply_custom_rules(action, items)
        self._json(result, code)

    def _handle_subscription(self, payload):
        action = (payload.get("action") or "set").strip().lower()
        if action == "clear":
            ok, msg = clear_subscription_url()
            self._json({"ok": ok, "message": msg}, 200 if ok else 500)
            return
        if action != "set":
            self._json({"ok": False, "message": "未知 action：%s（set/clear）" % action}, 400)
            return
        ok, msg, cname, curl = save_subscription_url(payload.get("url", ""), payload.get("name", ""))
        if not ok:
            self._json({"ok": False, "message": msg}, 200)
            return
        if payload.get("apply"):
            self._run_task(TASKS["subscription"], do_update_subscription, TASKS["subscription"])
            return
        self._json({"ok": True, "message": msg, "name": cname, "url": curl}, 200)

    def _handle_core_control(self, payload):
        action = (payload.get("action") or "").strip().lower()
        if action not in ("start", "stop", "restart"):
            self._json({"ok": False, "message": "未知 action：%s（start/stop/restart）" % action}, 400)
            return
        if CORE_MANAGER is not None:
            if action == "start":
                ok, msg = CORE_MANAGER.start(wait_seconds=15)
            elif action == "stop":
                ok, msg = CORE_MANAGER.stop()
            else:
                ok, msg = CORE_MANAGER.restart(wait_seconds=15)
            self._json({"ok": ok, "message": msg, "running": CORE_MANAGER.is_running()}, 200)
            return
        main_sh = find_main_script()
        if main_sh:
            try:
                p = subprocess.run(["bash", main_sh, action], capture_output=True, text=True, timeout=60)
                self._json({"ok": p.returncode == 0, "message": (p.stdout or p.stderr or "已执行").strip()[:200]}, 200)
            except Exception as e:
                self._json({"ok": False, "message": "执行失败: %s" % e}, 200)
            return
        self._json({"ok": False, "message": "当前运行模式不支持直接启停内核"}, 400)


def _ensure_provider_in_config():
    """确保 config.yaml 里存在 custom rule-provider 与 RULE-SET 行（幂等）。"""
    if not os.path.isfile(CONFIG_PATH):
        return False
    try:
        with open(CONFIG_PATH, encoding="utf-8", errors="replace") as f:
            data = f.read()
        new = inject_custom_rules(data)
        if new != data:
            atomic_write(CONFIG_PATH, new)
        return True
    except Exception:
        return False


def _split(path):
    u = urllib.parse.urlparse(path)
    q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
    return u.path, q


def _consteq(a, b):
    try:
        import hmac
        return hmac.compare_digest(str(a), str(b))
    except Exception:
        return str(a) == str(b)


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def handle_error(self, request, client_address):
        import errno
        exc = sys.exc_info()[1]
        if isinstance(exc, (BrokenPipeError, ConnectionResetError)) or \
                getattr(exc, "errno", None) in (errno.EPIPE, errno.ECONNRESET, errno.ECONNABORTED):
            return
        # 其余异常不打印到 stdout（fnOS 会当成错误），仅记日志
        try:
            with open(LOG_PATH, "a", encoding="utf-8") as f:
                f.write("[%s] status_server handler error: %r\n" % (time.strftime("%F %T"), exc))
        except Exception:
            pass


def bootstrap_panel():
    """启动时把面板挂上：装入随包文件 → 缺 external-ui 就注入 → 注入成功则重启一次。

    只在「配置确实有改动」时重启，避免每次启动都中断代理；任何失败都不影响
    状态页启动（面板可以点「面板版本」手动装）。
    """
    notes = []
    try:
        if not panel_installed():
            copied, msg = seed_panel_files()
            if copied:
                notes.append(msg)
    except Exception as e:
        notes.append("装入随包面板异常: %s" % e)
    try:
        # 浮钮单独补一次：覆盖「面板早就装好、这次升级才带注入逻辑」的存量安装
        changed_btn, msg_btn = ensure_panel_home_button()
        if changed_btn:
            notes.append(msg_btn)
    except Exception as e:
        notes.append("注入状态页浮钮异常: %s" % e)
    try:
        if not os.path.isfile(CONFIG_PATH):
            notes.append("config.yaml 尚不存在，external-ui 将在配置生成时写入")
            return "；".join(notes) if notes else None
        changed, ok, msg = ensure_external_ui()
    except Exception as e:
        return "注入 external-ui 异常: %s" % e
    if not changed:
        return "；".join(notes) if notes else None
    if not ok:
        notes.append(msg)
        return "；".join(notes)
    notes.append("已注入 external-ui")
    if not _core_alive():
        notes.append("内核未运行，启动后生效")
        return "；".join(notes)
    api_ok, ui_ok, hint = _restart_core_and_wait(seconds=30)
    notes.append(hint if api_ok else hint)
    if not ui_ok:
        notes.append("/ui 尚未就绪")
    else:
        notes.append("面板挂载于 %s%s" % (CLASH_API, PANEL_PATH))
    return "；".join(notes)


def bootstrap_managed_core():
    """在独立托管模式（Desktop / Docker / Linux Server）下初始化资产并拉起 mihomo 内核。"""
    global CORE_MANAGER
    core_manager.preseed_geo_files(APP_DIR, DATA_DIR)
    if not panel_installed():
        try:
            seed_panel_files()
        except Exception as e:
            _log("seed_panel_files error: %s" % e)
    try:
        ensure_panel_home_button()
    except Exception as e:
        _log("ensure_panel_home_button error: %s" % e)

    _name, sub_url = read_subscription_url()
    if sub_url and not os.path.isfile(CONFIG_PATH):
        res = do_update_subscription()
        _log("managed startup sub update: %s" % res.get("message", ""))

    if not os.path.isfile(CONFIG_PATH):
        bind = "0.0.0.0" if ALLOW_LAN else "127.0.0.1"
        cfg_txt = core_manager.minimal_config_yaml(
            PROXY_PORT, API_PORT, bind_host=bind, allow_lan=ALLOW_LAN,
            panel_url=panel_download_url()
        )
        atomic_write(CONFIG_PATH, cfg_txt)
        _log("seeded minimal config.yaml (allow_lan=%s)" % ALLOW_LAN)

    CORE_MANAGER = core_manager.CoreManager(
        get_core_bin=lambda: CORE_BIN,
        data_dir=DATA_DIR,
        config_path=CONFIG_PATH,
        log_path=LOG_PATH,
        api_url=CLASH_API,
        on_log=_log,
    )
    ok, msg = CORE_MANAGER.start(wait_seconds=15)
    _log("managed core start: ok=%s %s" % (ok, msg))


def main(argv=None):
    global MANAGE_CORE, _HTTPD_REF
    args = list(sys.argv[1:] if argv is None else argv)
    if "--manage-core" in args:
        MANAGE_CORE = True

    os.makedirs(DATA_DIR, exist_ok=True)
    if MANAGE_CORE:
        bootstrap_managed_core()
    note = bootstrap_panel()
    if note:
        try:
            with open(LOG_PATH, "a", encoding="utf-8") as f:
                f.write("[%s] panel bootstrap: %s\n" % (time.strftime("%F %T"), note))
        except Exception:
            pass
    httpd = Server((BIND_HOST, PORT), Handler)
    _HTTPD_REF = httpd

    import signal

    def _handle_sig(_signum, _frame):
        threading.Thread(target=httpd.shutdown, daemon=True).start()

    for sig_name in ("SIGTERM", "SIGINT"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _handle_sig)
            except Exception:
                pass

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if CORE_MANAGER is not None:
            CORE_MANAGER.stop()
        _HTTPD_REF = None
        try:
            httpd.server_close()
        except Exception:
            pass


if __name__ == "__main__":
    main()
