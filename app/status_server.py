#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""mihomo-core 状态页 — 零依赖（仅 Python 标准库），监听 9092。

提供三块能力：
  1. 状态页：内核 / 面板 / 订阅状态，所有交互使用页面内嵌的自定义模态对话框
     （确认 → 分步进度 → 结果），不再使用浏览器原生 confirm / alert。
  2. 局域网 JSON API：状态、订阅更新、内核热更新、面板更新、自定义规则、
     配置校验、日志尾部、任务进度。
  3. 稳健性：原子写盘、写入前 `mihomo -t` 校验、失败回滚、超时 + 重试 + 体积上限、
     任务互斥（同一时刻只允许一个更新）、可选 API 密钥。
"""
import gzip
import http.server
import json
import os
import platform
import re
import shutil
import socket
import socketserver
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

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
CLASH_API = os.environ.get("MIHOMO_CLASH_API", "http://127.0.0.1:%s" % API_PORT)
PANEL_API = os.environ.get("MIHOMO_PANEL_API", "http://127.0.0.1:9091")
APP_VERSION = os.environ.get("MIHOMO_APP_VERSION", "1.1.7")
# 可选：设置后所有「会改状态」的接口需要 X-Api-Key 请求头或 ?key= 查询参数
API_KEY = os.environ.get("MIHOMO_STATUS_KEY", "").strip()
# 跳过 `mihomo -t` 配置校验（校验本身不可用时逃生用，默认不跳过）
SKIP_CONFIG_TEST = os.environ.get("MIHOMO_SKIP_CONFIG_TEST", "") == "1"
CORE_ASSET_ARCH = os.environ.get("MIHOMO_CORE_ARCH", "").strip()

MIHOMO_REPO = os.environ.get("MIHOMO_REPO", "MetaCubeX/mihomo")
# GitHub 地址可覆盖：内网 / 直连困难时可指向镜像（与自测离线模式使用同一入口）
GH_API = os.environ.get("MIHOMO_GITHUB_API", "https://api.github.com").rstrip("/")
GH_BASE = os.environ.get("MIHOMO_GITHUB_BASE", "https://github.com").rstrip("/")
UA = "mihomo-core/" + APP_VERSION

# 体积上限：订阅 8MB，内核 64MB（防止超大响应打爆内存）
MAX_SUB_BYTES = 8 * 1024 * 1024
MAX_CORE_BYTES = 64 * 1024 * 1024
MAX_BODY_BYTES = 64 * 1024


def _default_data_dir():
    """从 status_server.py 所在位置推导数据目录（避免硬编码存储卷路径）。

    脚本位置: <vol>/@appcenter/<app>[/target]/status_server.py
    数据目录: <vol>/@appdata/<app>
    """
    script = os.path.abspath(__file__)
    parts = script.split(os.sep)
    if "@appcenter" in parts:
        idx = parts.index("@appcenter")
        if idx + 1 < len(parts):
            vol = os.sep.join(parts[:idx])
            app = parts[idx + 1]
            if vol and app:
                return os.path.join(vol, "@appdata", app)
    # 兜底: 从当前目录向上找 @appdata/<app>
    d = os.path.dirname(script)
    for _ in range(4):
        if os.path.basename(os.path.dirname(d)) == "@appdata":
            return os.path.dirname(d)
        d = os.path.dirname(d)
    return os.path.join(os.path.dirname(script), "@appdata")


DATA_DIR = os.environ.get("MIHOMO_DATA_DIR") or _default_data_dir()
CONFIG_PATH = os.path.join(DATA_DIR, "config.yaml")
CUSTOM_RULES_PATH = os.path.join(DATA_DIR, "custom-rules.txt")
SUBSCRIPTION_PATH = os.path.join(DATA_DIR, "subscription_url")
LOG_PATH = os.path.join(DATA_DIR, "mihomo.log")

BRAND = "#ff6a00"  # 橙色主题


def find_core_binary():
    """定位内核二进制（兼容 fnOS 的 target/ 布局）。"""
    app_dir = os.path.dirname(os.path.abspath(__file__))
    for cand in (os.path.join(app_dir, "mihomo"),
                 os.path.join(app_dir, "target", "mihomo")):
        if os.path.isfile(cand):
            return cand
    return None


CORE_BIN = find_core_binary()
APP_DIR = os.path.dirname(CORE_BIN) if CORE_BIN else os.path.dirname(os.path.abspath(__file__))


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
    """获取本机局域网 IP（非 loopback），用于提示面板连接地址。"""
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


ARCH_MAP = {
    "x86_64": ["amd64"], "amd64": ["amd64"],
    "aarch64": ["arm64"], "arm64": ["arm64"],
    "i386": ["386"], "i686": ["386"],
    "armv8l": ["arm64", "armv7"], "armv7l": ["armv7", "armv6"],
    "armv6l": ["armv6", "armv5"], "armv5": ["armv5"],
    "ppc64le": ["ppc64le"], "riscv64": ["riscv64"], "s390x": ["s390x"],
    "loongarch64": ["loong64-abi1", "loong64-abi2"],
    "mips64": ["mips64"], "mips64l": ["mips64le"], "mips": ["mips-hardfloat"],
    "mipsel": ["mipsle-hardfloat", "mipsle-softfloat"],
}


def core_arch_candidates():
    """当前平台可尝试的资产架构名（按优先级）。"""
    if CORE_ASSET_ARCH:
        return [CORE_ASSET_ARCH]
    m = (platform.machine() or "").lower()
    return ARCH_MAP.get(m) or [m or "amd64"]


def core_arch():
    return core_arch_candidates()[0]


def clash_api(path, method="GET", payload=None, timeout=4, retries=0):
    """调 Clash API；失败返回 None（读接口用）。"""
    body = None
    hdr = {"User-Agent": UA, "Accept": "application/json"}
    if payload is not None:
        body = json.dumps(payload).encode()
        hdr["Content-Type"] = "application/json"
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
    body = None
    hdr = {"User-Agent": UA, "Accept": "application/json"}
    if payload is not None:
        body = json.dumps(payload).encode()
        hdr["Content-Type"] = "application/json"
    try:
        req = urllib.request.Request(CLASH_API + path, data=body, headers=hdr, method=method)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status in (200, 201, 204):
                return (True, "ok")
            return (False, "HTTP %s" % resp.status)
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", "replace")[:200]
        except Exception:
            pass
        return (False, "HTTP %s %s" % (e.code, detail or e.reason or ""))
    except Exception as e:
        return (False, "%s: %s" % (type(e).__name__, e))


def core_version(timeout=10):
    """读内核二进制自身版本（不依赖 API）。"""
    if not CORE_BIN:
        return ""
    try:
        out = subprocess.run([CORE_BIN, "-v"], capture_output=True, text=True, timeout=timeout).stdout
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
    "panel": TaskState("panel", ["请求面板更新", "等待面板完成", "回读面板版本"]),
}


# ─────────────────────────────────────────────────────────────────
# 订阅 / 规则 处理逻辑（不依赖 HTTP 层，CLI 与状态页共用）
# ─────────────────────────────────────────────────────────────────
SUB_PORT_KEYS = {
    "mixed-port": "mixed-port: %s" % PROXY_PORT,
    "port": "port: %s" % PROXY_PORT,
    "socks-port": "socks-port: %s" % PROXY_PORT,
    "external-controller": "external-controller: '0.0.0.0:%s'" % API_PORT,
    "allow-lan": "allow-lan: true",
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
        rule = "DOMAIN-SUFFIX," + rule
    elif len(parts) > 1:
        rule = first + "," + parts[1]      # 类型统一大写，参数原样保留
    else:
        rule = first
    return (rule, None)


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
    """强制本应用端口 + allow-lan（改写缺失即补），并注入 custom rule-provider。"""
    for key, line in SUB_PORT_KEYS.items():
        data = _force_top_key(data, key, line)
    return inject_custom_rules(data)


CUSTOM_RULE_LINE = "  - RULE-SET,custom,💬 Ai平台"


def _yaml_path(value):
    """YAML 单引号标量：内部单引号翻倍，反斜杠按字面处理（不像双引号那样转义）。"""
    return "'" + str(value).replace("'", "''") + "'"


def _rules_block_range(lines):
    """定位顶层 rules: 块的 [start, end) 行号；找不到返回 (None, None)。"""
    start = None
    for i, ln in enumerate(lines):
        if re.match(r"^rules\s*:", ln):
            start = i + 1
            break
    if start is None:
        return (None, None)
    end = len(lines)
    for j in range(start, len(lines)):
        ln = lines[j]
        if ln.strip() == "" or ln.lstrip().startswith("#"):
            continue
        if ln[0] not in (" ", "\t"):      # 顶格 = 下一个顶层键
            end = j
            break
    return (start, end)


def inject_custom_rules(data):
    """把 custom-rules.txt 作为 type: file 的 rule-provider 注入配置文本（幂等）。

    只在 YAML 结构允许的位置插入列表项：
      - 有 rules: 块 → 插到块内 MATCH 兜底之前（没有 MATCH 就插到块尾）
      - 没有 rules: 块 → 新建一个 rules: 块
    否则会产生「没有父键的列表项」，配置直接加载失败。
    """
    if not os.path.isfile(CUSTOM_RULES_PATH) or os.path.getsize(CUSTOM_RULES_PATH) == 0:
        return data
    try:
        lines = data.split("\n")
        if "RULE-SET,custom" not in data:
            start, end = _rules_block_range(lines)
            if start is None:
                # 没有 rules: 段：连键一起建，避免悬空列表项
                while lines and lines[-1].strip() == "":
                    lines.pop()
                lines.append("rules:")
                lines.append(CUSTOM_RULE_LINE)
            else:
                pos = end
                for j in range(start, end):
                    if lines[j].strip().startswith("- ") and "MATCH" in lines[j]:
                        pos = j
                        break
                lines.insert(pos, CUSTOM_RULE_LINE)
            data = "\n".join(lines)
        has_provider = ("rule-providers:" in data and
                        re.search(r"(?m)^  custom:", data))
        if not has_provider:
            block = ("\n  custom:\n    type: file\n    behavior: classical\n"
                     "    format: text\n    path: %s\n" % _yaml_path(CUSTOM_RULES_PATH))
            if re.search(r"(?m)^rule-providers\s*:", data):
                # 用函数替换：路径里的反斜杠不能被当成转义（Windows / 手工测试时）
                data = re.sub(r"(?m)^rule-providers[ \t]*$",
                              lambda m: m.group(0) + block.rstrip("\n"), data, count=1)
                if not data.endswith("\n"):
                    data += "\n"
            else:
                data = data.rstrip("\n") + "\nrule-providers:" + block
        return data if data.endswith("\n") else data + "\n"
    except Exception:
        return data


def looks_like_clash_config(data):
    """粗校验订阅内容确实是 Clash/mihomo YAML（有顶层键且有节点来源）。"""
    if not re.search(r"(?m)^[A-Za-z_][\w-]*:", data):
        return False
    return bool(re.search(r"(?m)^(proxies|proxy-providers|proxy-groups):", data))


def count_nodes(data):
    """统计顶层 proxies: 段里的节点数（不含 proxy-groups）。"""
    in_block = False
    n = 0
    for ln in data.splitlines():
        if ln.startswith("proxies:"):
            in_block = True
            continue
        if in_block:
            if ln and not ln[0].isspace() and not ln.lstrip().startswith("#"):
                break
            if re.match(r"^\s*-\s*name:", ln):
                n += 1
    return n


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
    msg = "订阅更新成功（%d 个节点）" % nodes
    if name:
        msg = "%s：%s" % (name, msg)
    return {"ok": True, "message": msg, "nodes": nodes, "reloaded": True}


def _core_alive():
    """PID 文件里的内核进程是否存活。"""
    try:
        with open(os.path.join(DATA_DIR, "mihomo.pid")) as f:
            pid = int(f.read().strip())
        os.kill(pid, 0)
        return True
    except Exception:
        return False


def latest_release():
    """查询 mihomo 最新 release（失败抛 HttpError）。

    按平台候选架构依次匹配 release 资产；全部落空时给出明确原因，
    而不是拿着一个不存在的 URL 去下载然后报「下载失败」。
    """
    info = http_get_json("%s/repos/%s/releases/latest" % (GH_API, MIHOMO_REPO),
                         timeout=15, retries=2)
    tag = (info.get("tag_name") or "").strip()
    if not tag:
        raise HttpError("未获取到最新版本号")
    assets = {a.get("name"): a for a in (info.get("assets") or []) if a.get("name")}
    cands = core_arch_candidates()
    machine = (platform.machine() or "?")
    for arch in cands:
        exact = "mihomo-linux-%s-%s.gz" % (arch, tag)
        a = assets.get(exact)
        if a:
            url = a.get("browser_download_url") or ""
            if url and GH_BASE not in url:
                # 镜像场景：换成配置的域，保留其余路径
                url = GH_BASE + urllib.parse.urlparse(url).path
            return {"tag": tag, "version": tag.lstrip("v"), "arch": arch,
                    "asset": exact, "url": url, "size": a.get("size") or 0,
                    "name": info.get("name") or tag, "machine": machine}
    if not assets:
        # 拿不到资产清单（限流 / 镜像 API 精简）：按命名规则拼 URL，失败再说
        arch = cands[0]
        exact = "mihomo-linux-%s-%s.gz" % (arch, tag)
        return {"tag": tag, "version": tag.lstrip("v"), "arch": arch, "asset": exact,
                "url": "%s/%s/releases/download/%s/%s" % (GH_BASE, MIHOMO_REPO, tag, exact),
                "size": 0, "name": info.get("name") or tag, "machine": machine}
    raise HttpError("上游 release %s 没有适配本机 %s 的内核（已尝试 %s）"
                    % (tag, machine, "/".join(cands)))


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

    下载源固定由服务端向 GitHub（或 MIHOMO_GITHUB_BASE 指定的镜像）查询得到，
    不接受客户端传入 URL —— 否则局域网内可诱导 NAS 下载并执行任意二进制。
    """
    def step(i, detail=""):
        if task:
            task.goto(i, detail)

    if not CORE_BIN:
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
    tmp_gz = os.path.join(DATA_DIR, "mihomo.new.gz")
    tmp_bin = os.path.join(DATA_DIR, "mihomo.new")
    cleanup_tmp(tmp_gz, tmp_bin)

    step(1, "下载 %s…" % rel["asset"])
    try:
        nbytes = http_download(url, tmp_gz, timeout=300, max_bytes=MAX_CORE_BYTES)
    except Exception as e:
        cleanup_tmp(tmp_gz, tmp_bin)
        return {"ok": False, "message": "下载失败: %s" % e}

    step(2, "解压并校验…")
    try:
        with gzip.open(tmp_gz, "rb") as fin, open(tmp_bin, "wb") as fout:
            shutil.copyfileobj(fin, fout)
        os.chmod(tmp_bin, 0o755)
        out = subprocess.run([tmp_bin, "-v"], capture_output=True, text=True, timeout=15).stdout or ""
        if new_ver not in out:
            raise RuntimeError("解压后版本校验失败：%s" % out.strip()[:120])
    except Exception as e:
        cleanup_tmp(tmp_gz, tmp_bin)
        return {"ok": False, "message": "解压/校验失败: %s" % e}

    step(3, "原子替换二进制…")
    backup = CORE_BIN + ".bak"
    try:
        cleanup_tmp(backup)
        os.rename(CORE_BIN, backup)
        try:
            shutil.move(tmp_bin, CORE_BIN)
            os.chmod(CORE_BIN, 0o755)
        except Exception:
            os.rename(backup, CORE_BIN)  # 回滚
            raise
    except Exception as e:
        cleanup_tmp(tmp_gz, tmp_bin)
        if os.path.isfile(backup) and not os.path.isfile(CORE_BIN):
            try:
                os.rename(backup, CORE_BIN)
            except OSError:
                pass
        return {"ok": False, "message": "替换失败: %s" % e}

    # 校验新内核可执行；不行就回滚
    verify = core_version()
    if verify != new_ver:
        try:
            cleanup_tmp(CORE_BIN)
            os.rename(backup, CORE_BIN)
        except OSError:
            pass
        cleanup_tmp(tmp_gz)
        return {"ok": False, "message": "新内核无法运行（检测到 v%s），已回滚到原内核" % (verify or "?")}
    cleanup_tmp(backup, tmp_gz, tmp_bin)

    step(4, "重启内核进程…")
    main_sh = find_main_script()
    hint = ""
    if main_sh:
        try:
            subprocess.Popen(["bash", main_sh, "restart"],
                             stdout=open(os.path.join(DATA_DIR, "mihomo.log"), "a"),
                             stderr=subprocess.STDOUT, cwd=APP_DIR)
            hint = "内核已重启"
            if not _wait_core_ready(new_ver, 45):
                hint = "内核已重启，但状态 API 尚未就绪（稍后刷新状态页）"
        except Exception as e:
            hint = "已替换二进制，但自动重启失败（%s），请在应用中心重启" % e
    else:
        hint = "已替换二进制，请在应用中心重启应用后生效"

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


def do_update_panel(task=None):
    """触发 MetaCubeXD 面板自更新（面板自己写自己的 www）。"""
    def step(i, detail=""):
        if task:
            task.goto(i, detail)

    step(0, "请求面板 %s/upgrade …" % PANEL_API)
    try:
        req = urllib.request.Request(PANEL_API + "/upgrade", data=b"", method="POST",
                                    headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=180) as r:
            raw = r.read().decode("utf-8", "replace")
    except Exception as e:
        return {"ok": False, "message": "面板不可达或更新失败: %s" % e}
    step(1, "面板已返回，回读版本…")
    try:
        d = json.loads(raw) if raw.strip() else {}
    except Exception:
        d = {"ok": True, "message": "面板已执行更新（返回非 JSON）", "raw": raw[:200]}
    ver = panel_version()
    step(2, "面板版本 %s" % (ver or "未知"))
    if isinstance(d, dict):
        d.setdefault("panel", PANEL_API)
        d["panel_version"] = ver
        if d.get("ok") and not d.get("message"):
            d["message"] = "面板已更新%s" % ("（v%s）" % ver if ver else "")
        return d
    return {"ok": True, "message": "面板已更新", "panel_version": ver}


def panel_version():
    try:
        raw = http_get(PANEL_API + "/__version", timeout=5, retries=0)
        d = json.loads(raw.decode("utf-8", "replace"))
        return normalize_version(d.get("version", ""))
    except Exception:
        return ""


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
        for it in items:
            r, err = normalize_rule(it)
            if err:
                return ({"ok": False, "message": err, "input": it}, 400)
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
                text = f.read()
            in_proxies = False
            for ln in text.splitlines():
                if ln.startswith("proxies:"):
                    in_proxies = True
                    continue
                if in_proxies and ln.startswith("proxy-groups:"):
                    break
                if in_proxies and re.match(r"^\s*-\s*name:", ln):
                    sub_proxies += 1
        except Exception:
            pass

    tasks = {}
    for k, t in TASKS.items():
        tasks[k] = {"state": t.state, "step": t.step, "detail": t.detail,
                    "running": t._running, "message": t.message}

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
        "panel_version": panel_version(),
        "custom_rules": len(read_rules()),
        "core_binary": CORE_BIN or "",
        "arch": core_arch(),
        "data_dir": DATA_DIR,
        "proxy_port": int(PROXY_PORT),
        "api_port": int(API_PORT),
        "status_port": int(PORT),
        "config_test_skipped": SKIP_CONFIG_TEST,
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
<title>Mihomo Core</title>
<style>
  *{box-sizing:border-box;margin:0;padding:0}
  body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'PingFang SC','Microsoft YaHei',sans-serif;background:#f5f6f8;color:#1a1a1a;padding:24px;display:flex;justify-content:center;align-items:center;min-height:100vh}
  .wrap{width:45%;max-width:1200px;transform:translateY(-5%)}
  .brand{font-size:22px;font-weight:700;color:#1a1a1a;margin-bottom:4px}
  .brand span{color:@@BRAND@@}
  .brand .ver{font-size:12px;color:#888;font-weight:600;margin-left:6px}
  .sub{color:#888;font-size:13px;margin-bottom:20px}
  .card{background:#fff;border-radius:14px;box-shadow:0 2px 10px rgba(0,0,0,.06);padding:20px;margin-bottom:16px}
  .row{display:flex;justify-content:space-between;padding:8px 0;border-bottom:1px solid #f0f0f0}
  .row:last-child{border-bottom:none}
  .k{color:#888;font-size:14px}
  .v{font-weight:600;font-size:14px}
  .click{cursor:pointer}
  .pill{display:inline-block;padding:2px 10px;border-radius:20px;font-size:12px;font-weight:600}
  .ok{background:#e6f6ec;color:#1a9e4e}
  .down{background:#fdeaea;color:#d93025}
  .h{font-size:14px;font-weight:700;margin-bottom:10px}
  .meta-short{display:none}
  /* ── 自定义模态对话框 ───────────────────────────── */
  .mask{position:fixed;inset:0;background:rgba(15,17,20,.45);display:flex;align-items:center;justify-content:center;padding:20px;z-index:50;opacity:0;pointer-events:none;transition:opacity .18s ease}
  .mask.on{opacity:1;pointer-events:auto}
  .modal{width:min(94vw,430px);background:#fff;border-radius:16px;box-shadow:0 20px 55px rgba(0,0,0,.25);padding:20px;opacity:0;transform:translateY(10px) scale(.97);transition:opacity .18s ease,transform .18s ease}
  .mask.on .modal{opacity:1;transform:none}
  .m-head{display:flex;align-items:center;gap:10px;margin-bottom:10px}
  .m-ic{width:30px;height:30px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-size:15px;font-weight:700;flex:0 0 auto;background:#fff1e6;color:@@BRAND@@}
  .m-ic.q{background:#fff1e6;color:@@BRAND@@}
  .m-ic.run{background:transparent}
  .m-ic.good{background:#e6f6ec;color:#1a9e4e}
  .m-ic.bad{background:#fdeaea;color:#d93025}
  .m-title{font-size:15px;font-weight:700;line-height:1.4}
  .m-body{font-size:13px;color:#555;line-height:1.7;word-break:break-word}
  .m-body b{color:#1a1a1a}
  .m-body code{background:#f4f5f7;border-radius:4px;padding:1px 5px;font-size:12px;word-break:break-all}
  .m-note{margin-top:8px;font-size:12px;color:#999;line-height:1.6}
  .steps{list-style:none;margin:12px 0 2px}
  .steps li{display:flex;align-items:center;gap:9px;padding:5px 0;font-size:13px;color:#a2a2a2}
  .steps li .dot{width:15px;height:15px;border-radius:50%;border:2px solid #dcdfe3;flex:0 0 auto;display:flex;align-items:center;justify-content:center;font-size:9px;color:#fff}
  .steps li.doing{color:#1a1a1a;font-weight:600}
  .steps li.doing .dot{border-color:@@BRAND@@;border-top-color:transparent;animation:spin .7s linear infinite}
  .steps li.done{color:#1a1a1a}
  .steps li.done .dot{background:#e6f6ec;border-color:#1a9e4e;color:#1a9e4e}
  .steps li.fail .dot{background:#fdeaea;border-color:#d93025;color:#d93025}
  .steps li .det{margin-left:auto;color:#9a9a9a;font-size:11.5px;font-weight:400;text-align:right;max-width:56%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  .spin{width:26px;height:26px;border:3px solid #ffe0c7;border-top-color:@@BRAND@@;border-radius:50%;animation:spin .7s linear infinite}
  @keyframes spin{to{transform:rotate(360deg)}}
  .m-foot{display:flex;gap:10px;justify-content:flex-end;margin-top:18px}
  .btn{appearance:none;border:none;border-radius:9px;padding:8px 16px;font-size:13px;font-weight:600;cursor:pointer;background:#f2f3f5;color:#3d4149;transition:filter .15s,transform .05s}
  .btn:hover{filter:brightness(.96)}
  .btn:active{transform:translateY(1px)}
  .btn.primary{background:@@BRAND@@;color:#fff}
  .btn.danger{background:#d93025;color:#fff}
  .btn:focus-visible{outline:2px solid @@BRAND@@;outline-offset:2px}
  @media (max-width:600px){
    body{padding:16px}
    .wrap{width:90%;transform:translateY(-13%)}
    .brand{font-size:19px}
    .card{padding:14px}
    .row{padding:7px 0}
    .k,.v{font-size:13px}
    .card .meta-tip{font-size:12px;line-height:1.6}
    .modal{padding:16px}
    .m-foot{flex-direction:row-reverse}
    .btn{flex:1;padding:10px 12px}
    .meta-full{display:none}
    .meta-short{display:block}
  }
</style></head><body>
<div class="wrap">
  <div class="brand">Mihomo <span>Core</span> <span class="ver" id="appVer">v@@APP_VERSION@@</span></div>
  <div class="sub">mihomo 内核代理服务 · mixed @@PROXY_PORT@@ · Clash API @@API_PORT@@</div>
  <div class="card">
    <div class="h">内核状态</div>
    <div class="row"><span class="k">Clash API (:@@API_PORT@@)</span><span id="api" class="pill down">检测中…</span></div>
    <div class="row"><span class="k">内核版本</span><span id="ver" class="v click" style="color:@@BRAND@@" title="点击检查并更新内核">—</span></div>
    <div class="row"><span class="k">面板版本</span><span id="panelVer" class="v click" style="color:@@BRAND@@" title="点击更新 MetaCubeXD 面板（不中断代理）">—</span></div>
    <div class="row"><span class="k">模式</span><span id="mode" class="v">—</span></div>
    <div class="row"><span class="k">节点数</span><span id="nodes" class="v">—</span></div>
    <div class="row"><span class="k">规则数</span><span id="rules" class="v">—</span></div>
    <div class="row"><span class="k">订阅</span><span id="subs" class="v click" title="点击手动获取订阅">未配置</span></div>
    <div class="row"><span class="k">混合代理端口</span><span class="v">@@PROXY_PORT@@</span></div>
  </div>
  <div class="card meta-tip" style="text-align:center;color:#888;font-size:13px;line-height:1.7">
    <span class="meta-full"><a href="https://github.com/techysy/metacubexd-fnos" target="_blank" rel="noopener" style="color:@@BRAND@@;font-weight:600;text-decoration:none">MetaCubeXD</a> 面板用于控制节点 若未安装，可点击橙色文字下载<br>
    已安装则在面板中填 API 地址 <a href="javascript:void(0)" onclick="copyApi()" title="点击复制" style="color:@@BRAND@@;font-weight:600;text-decoration:none;cursor:pointer">http://@@HOST@@:@@API_PORT@@</a> <span id="copiedTip" style="color:#1a9e4e;font-size:12px"></span></span>
    <span class="meta-short"><a href="https://github.com/techysy/metacubexd-fnos" target="_blank" rel="noopener" style="color:@@BRAND@@;font-weight:600;text-decoration:none">MetaCubeXD</a> 面板用于控制节点<br>
    API 地址 <a href="javascript:void(0)" onclick="copyApi()" title="点击复制" style="color:@@BRAND@@;font-weight:600;text-decoration:none;cursor:pointer">http://@@HOST@@:@@API_PORT@@</a> <span id="copiedTip2" style="color:#1a9e4e;font-size:12px"></span></span>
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
var PANEL_API = '@@PANEL@@';
var BRAND_COLOR = '@@BRAND@@';
var API_KEY = new URLSearchParams(location.search).get('key') || '';

/* ── 模态对话框核心 ───────────────────────────────
   Modal.show({kind, title, body, steps, buttons, dismissible})
     kind: 'confirm' | 'progress' | 'result'
   返回句柄：{ result: Promise, setStep(i, detail), fail(i), swap(opts), close(v) }
*/
var Modal = (function(){
  var mask = document.getElementById('mask'),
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
    mask.classList.add('on');
    mask.setAttribute('aria-hidden','false');
    paint(handle);
    return handle;
  }

  document.addEventListener('keydown', function(e){
    if(!mask.classList.contains('on') || !cur) return;
    if(e.key === 'Escape'){ if(cur.dismissible) close(null); }
    else if(e.key === 'Enter'){
      if(e.target && e.target.tagName === 'BUTTON') return;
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

async function api(path, method, payload){
  var opt = {method: method || 'GET', headers: {'Accept':'application/json'}};
  if(API_KEY) opt.headers['X-Api-Key'] = API_KEY;
  if(payload != null){
    opt.method = method || 'POST';
    opt.headers['Content-Type'] = 'application/json';
    opt.body = JSON.stringify(payload);
  }
  var r = await fetch(path, opt);
  var d;
  try{ d = await r.json(); }
  catch(e){ d = {ok:false, message:'服务返回异常（HTTP ' + r.status + '）'}; }
  if(r.status === 401) d.message = d.message || '需要 API 密钥：在地址后加 ?key=你的密钥 重新打开状态页';
  return d;
}

/* ── 复制 API 地址 ─────────────────────────────── */
function copyApi(){
  var url = 'http://' + HOST + ':' + API_PORT;
  var tips = [document.getElementById('copiedTip'), document.getElementById('copiedTip2')];
  function hit(){ tips.forEach(function(t){ if(t){ t.textContent = '已复制 ✓'; setTimeout(function(){ t.textContent=''; }, 2000); } }); }
  if(navigator.clipboard && navigator.clipboard.writeText){
    navigator.clipboard.writeText(url).then(hit, function(){ fallbackCopy(url) && hit(); });
  } else { if(fallbackCopy(url)) hit(); }
}
function fallbackCopy(text){
  var ta = document.createElement('textarea');
  ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
  document.body.appendChild(ta); ta.select();
  var done = false;
  try{ done = document.execCommand('copy'); }catch(e){}
  document.body.removeChild(ta);
  return done;
}

/* ── 三个可点击操作 ─────────────────────────────── */
async function updateCore(){
  if(BUSY.core) return;
  var el = document.getElementById('ver');
  var cur = el.textContent || '';
  el.style.color = '#888';
  el.textContent = '检查中…';
  var chk;
  try{ chk = await api('/api/core_check'); }
  catch(e){ chk = {ok:false, message:'检查失败：' + e}; }
  el.style.color = BRAND_COLOR;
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

function updatePanel(){
  runTask({
    task: 'panel',
    title: '更新 MetaCubeXD 面板',
    steps: ['请求面板更新','等待面板完成','回读面板版本'],
    confirmTitle: '更新 MetaCubeXD 面板？',
    confirmBody: '<div>将请面板拉取上游最新版并替换自身静态文件。</div>' +
      '<div class="m-note">只影响面板页面，代理与内核不重启，通常十几秒完成。</div>',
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

async function load(){
  try{
    var d = await api('/api/status');
    var apiEl = document.getElementById('api');
    if(d.ok){ apiEl.textContent = '在线'; apiEl.className = 'pill ok'; }
    else { apiEl.textContent = '离线'; apiEl.className = 'pill down'; }

    var tasks = d.tasks || {};

    var ver = document.getElementById('ver');
    if(!BUSY.core && !(tasks.core && tasks.core.running)){
      ver.textContent = d.version ? 'v' + d.version : '—';
      ver.style.color = '@@BRAND@@';
      ver.onclick = updateCore;
      ver.title = '点击检查并更新内核';
    } else { ver.textContent = '更新中…'; ver.onclick = null; }

    var pv = document.getElementById('panelVer');
    if(!BUSY.panel && !(tasks.panel && tasks.panel.running)){
      if(d.panel_version){
        pv.textContent = 'v' + d.panel_version;
        pv.onclick = updatePanel;
        pv.style.color = '@@BRAND@@';
        pv.title = '点击更新 MetaCubeXD 面板（不中断代理）';
      } else {
        pv.textContent = '未检测到';
        pv.onclick = null;
        pv.style.color = '#999';
        pv.title = '未检测到 MetaCubeXD 面板（' + PANEL_API + ' 无响应）：' +
          '面板是独立应用（metacubexd-fnos），需单独安装；若已装请确认其版本 ≥ v1.271.0 并在运行';
      }
    } else { pv.textContent = '更新中…'; pv.onclick = null; }

    document.getElementById('mode').textContent = d.mode || '—';
    document.getElementById('nodes').textContent = d.proxies == null ? '—' : d.proxies;
    document.getElementById('rules').textContent = d.rules == null ? '—' : d.rules;
    var av = document.getElementById('appVer');
    if(av && d.app_version) av.textContent = 'v' + d.app_version;

    // 订阅：未配置灰 / 有节点绿 / 无节点灰（可点击重试，首次自动获取）
    var subsEl = document.getElementById('subs');
    if(BUSY.subscription || (tasks.subscription && tasks.subscription.running)){
      subsEl.textContent = '获取中…'; subsEl.onclick = null;
    } else {
      subsEl.style.cursor = 'pointer';
      subsEl.onclick = updateSub;
      subsEl.title = '点击手动获取订阅';
      if(d.subscription_configured){
        var nm = d.subscription_name || '订阅配置', n = d.sub_proxies || 0;
        if(n > 0){
          subsEl.innerHTML = '<span style="color:#1a9e4e">' + esc(nm) + ' · 已启用</span>';
          window._subAuto = true;
        } else {
          subsEl.innerHTML = '<span style="color:#999">' + esc(nm) + ' · 未获取到节点</span>';
          if(!window._subAuto){ window._subAuto = true; setTimeout(updateSub, 400); }
        }
      } else {
        subsEl.innerHTML = '<span style="color:#999">未配置</span>';
        window._subAuto = true;
      }
    }
  }catch(e){}
}
load(); setInterval(load, 5000);
</script></body></html>
"""


def render_page():
    out = (PAGE
           .replace("@@HOST@@", LAN_IP)
           .replace("@@BRAND@@", BRAND)
           .replace("@@APP_VERSION@@", APP_VERSION)
           .replace("@@PROXY_PORT@@", str(PROXY_PORT))
           .replace("@@API_PORT@@", str(API_PORT))
           .replace("@@PANEL@@", PANEL_API))
    return out


# ─────────────────────────────────────────────────────────────────
# HTTP 层
# ─────────────────────────────────────────────────────────────────
MUTATING = {"/api/update_subscription", "/api/update_core", "/api/update_panel",
            "/api/custom_rules", "/api/config_test"}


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
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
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
            self._safe(lambda: {"ok": True, "app_version": APP_VERSION,
                               "core_version": api_version(), "panel_version": panel_version(),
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
        elif path == "/api/custom_rules":
            rules = read_rules()
            self._json({"ok": True, "rules": rules, "count": len(rules),
                        "path": CUSTOM_RULES_PATH})
        elif path == "/api/panel_version":
            ver = panel_version()
            if ver:
                self._json({"ok": True, "version": ver, "panel": PANEL_API})
            else:
                self._json({"ok": False, "message": "面板不可达（%s）" % PANEL_API})
        elif path == "/api/logs":
            try:
                n = max(1, min(2000, int(query.get("tail", "200"))))
            except ValueError:
                n = 200
            self._safe(lambda: tail_log(n))
        elif path in ("/", "/index.html"):
            self._send(200, render_page(), "text/html; charset=utf-8")
        else:
            self._send(200, render_page(), "text/html; charset=utf-8")

    def _safe(self, fn):
        try:
            self._json(fn())
        except Exception as e:
            self._json({"ok": False, "message": "内部错误 %s: %s" % (type(e).__name__, e)}, 500)

    # ── POST ────────────────────────────────────
    def do_POST(self):  # noqa: N802
        path, _query = _split(self.path)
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
        else:
            self._json({"ok": False, "message": "not found"}, 404)

    def do_DELETE(self):  # noqa: N802
        path, _query = _split(self.path)
        if path == "/api/custom_rules":
            if not self._authorized():
                self._json({"ok": False, "message": "未授权：需要 API 密钥"}, 401)
                return
            self._custom_rules({"action": "remove", "rule": _query.get("rule", "")})
        else:
            self._json({"ok": False, "message": "not found"}, 404)

    # ── 自定义规则增删 ───────────────────────────
    def _custom_rules(self, payload):
        action = (payload.get("action") or "add").strip().lower()
        items = payload.get("rules")
        if items is None:
            items = payload.get("rule") or ""
        result, code = apply_custom_rules(action, items)
        self._json(result, code)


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


def main():
    os.makedirs(DATA_DIR, exist_ok=True)
    httpd = Server(("0.0.0.0", PORT), Handler)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            httpd.server_close()
        except Exception:
            pass


if __name__ == "__main__":
    main()
