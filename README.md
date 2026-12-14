<div align="center">

# Mihomo Core

**全平台 Mihomo（Clash Meta）内核管理器：轻量系统托盘 + Web 状态页 + 内置 MetaCubeXD 同源反代 + 订阅校验与内核热更新**

[![Release](https://img.shields.io/github/v/release/techysy/mihomo-core?label=%E7%89%88%E6%9C%AC&color=2563eb)](https://github.com/techysy/mihomo-core/releases/latest)
[![Tests](https://img.shields.io/github/actions/workflow/status/techysy/mihomo-core/tests.yml?branch=master&label=CI)](https://github.com/techysy/mihomo-core/actions/workflows/tests.yml)
[![Downloads](https://img.shields.io/github/downloads/techysy/mihomo-core/total?label=%E4%B8%8B%E8%BD%BD&color=16a34a)](https://github.com/techysy/mihomo-core/releases)
[![PyPI](https://img.shields.io/pypi/v/mihomo-core?label=PyPI&color=3776ab)](https://pypi.org/project/mihomo-core/)
[![Docker](https://img.shields.io/badge/Docker-ghcr.io%2Ftechysy%2Fmihomo--core-blue?logo=docker)](https://github.com/techysy/mihomo-core/pkgs/container/mihomo-core)
[![Platform](https://img.shields.io/badge/%E5%B9%B3%E5%8F%B0-Windows%20%7C%20macOS%20%7C%20Linux%20%7C%20fnOS%20%7C%20Docker-6b7280)](#下载)
[![License](https://img.shields.io/badge/%E8%AE%B8%E5%8F%AF-MIT%20%2B%20GPLv3%EF%BC%88%E5%86%85%E6%A0%B8%EF%BC%89-f59e0b)](LICENSE)

[下载](#下载) · [架构](#架构) · [功能](#功能) · [快速开始](#快速开始) · [配置与订阅](#配置与订阅) · [命令行与 Agent 调用](#命令行与-agent-调用独立单元) · [状态页 API](#状态页-api) · [更新日志](CHANGELOG.md) · [使用说明](docs/USER-GUIDE.md)

<img src="https://github.com/user-attachments/assets/c46ff9d2-d7df-4b34-a07f-e85866b48aaa" width="860" alt="Mihomo Core 状态页（内置 MetaCubeXD 面板入口）">

</div>

全平台 mihomo 内核服务与托盘管理器：支持 **Windows / macOS 轻量桌面托盘**、**Linux 独立服务端**、**Docker 多架构容器**、**PyPI / Homebrew / winget** 以及 **飞牛 fnOS 原生 `.fpk`**。**MetaCubeXD 面板已内置**，并由状态页（`9092`）提供 `/ui/` 与 `/_api/` 同源反代，局域网 HTTP 与外网 HTTPS 打开即连。

| 端口 | 用途 |
| --- | --- |
| `7890` | 混合代理（HTTP / SOCKS5），设备/局域网代理出口 |
| `9090` | Clash API（控制端）+ 内置 MetaCubeXD 面板（`/ui/`） |
| `9092` | 状态页（订阅配置 / 规则 / 热更新）+ `/ui/` 与 `/_api/` 同源反代 |

## 下载

从 [**Releases**](https://github.com/techysy/mihomo-core/releases/latest) 下载对应平台的安装包，或通过容器 / 包管理器安装：

| 平台 | 产物 / 命令 | 说明 |
| --- | --- | --- |
| Windows（安装版） | `MihomoCore-Win-Setup-<版本>-x64.exe` | 轻量 Python 托盘 + 开机自启 + 一键系统代理（默认仅听 `127.0.0.1`） |
| Windows（便携版） | `MihomoCore-Win-Portable-<版本>-x64.exe` | 单文件免安装，双击进托盘 |
| macOS（Apple Silicon） | `MihomoCore-Mac-Setup-<版本>-arm64.dmg` | M 系列芯片，轻量菜单栏托盘（ad-hoc 签名，首次需右键→打开） |
| macOS（Intel） | `MihomoCore-Mac-Setup-<版本>-x64.dmg` | Intel Mac 轻量菜单栏托盘 |
| Linux Standalone | `MihomoCore-Server-<版本>-linux-{amd64,arm64}.tar.gz` | 独立服务端压缩包（含 `start.sh` 与 `systemd` 示例） |
| Docker（amd64 / arm64） | `ghcr.io/techysy/mihomo-core:latest` | 多架构容器镜像，持久化 `/data` |
| PyPI（pipx / pip） | `pipx install "mihomo-core[tray]"` | 跨平台 CLI 与托盘，首启自动下载适配内核与面板 |
| Homebrew（macOS / Linux） | `brew install techysy/tap/mihomo-core` | 配合 `brew services start mihomo-core` 后台常驻 |
| winget（Windows） | `winget install techysy.MihomoCore` | 对接 Releases Windows 安装包 |
| 飞牛 fnOS x86 | `mihomo-core-<版本>-x86.fpk` / `...-iframe-x86.fpk` | url 版 / iframe 内嵌窗口版 |
| 飞牛 fnOS ARM | `mihomo-core-<版本>-arm.fpk` / `...-iframe-arm.fpk` | url 版 / iframe 内嵌窗口版 |

> fnOS url 版与 iframe 版功能完全相同，保留 `mihomo-core` 包名与原有升级路径；桌面版默认仅监听 `127.0.0.1`（防防火墙弹窗与局域网未鉴权暴露），可在托盘菜单或状态页一键开启「系统代理」或切换「允许局域网」。

## 架构

<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/architecture.svg">
  <img src="docs/architecture-light.svg" width="860" alt="Mihomo Core 架构">
</picture>

</div>

- **mihomo-core**（本应用）：跨平台管理与守护 mihomo 内核，提供混合代理（`7890`）、控制 API 与内置面板（`9090`，`/ui/`），附带 Web 状态页与 `/setup` 订阅初始化页（`9092`），支持轻量桌面托盘、独立服务端、Docker 与飞牛 fnOS
- **MetaCubeXD 面板**（内置）：随包分发静态文件，状态页 `:9092/ui/` 与 `/_api/` 提供同源反向代理，桌面托盘、局域网与外网 HTTPS 打开即连

## 功能

**内核服务**
- **开机自启**：mihomo 内核作为 fnOS 应用服务运行，`cmd/main` 负责启动、停止、状态、重启、体检；启动后轮询确认 API 就绪（超时默认 40 秒，可用 `MIHOMO_START_WAIT` 调整），并能识别「进程起来就退出」的情况
- **启动串行化**：生命周期操作加文件锁（`flock`，无 flock 时用 `mkdir` 原子锁并自动回收脏锁），应用中心并发调用不会重复拉起内核
- **规则数据预置**：安装包自带 `geoip.metadb` 与 `geosite.dat`，启动时复制到数据目录，避免内核首次启动从公网下载失败
- **进程与端口清理**：停止 / 升级 / 卸载时只结束**本应用目录**的进程并释放 7890 / 9090 / 9092 —— 不再 `pkill -f mihomo`，同机跑着其他 mihomo / Clash 实例也不会被误杀；启动时若 9090 确由 mihomo 应答才视为已运行

**订阅**
- **应用设置填订阅**：在应用中心「应用设置」填订阅名称和链接，每次启动时以 `clash.meta` UA 拉取完整 YAML 写入 `config.yaml`（完整配置模式：节点、分组、规则全按订阅内容）；保存后立刻在后台拉取生效，慢订阅源不会卡住保存动作
- **防止订阅断开局域网**：拉取后强制 `mixed-port` / `port` / `socks-port` 为 `7890`、`external-controller` 为 `0.0.0.0:9090`、`allow-lan: true` —— **订阅里缺这几行也会补上**（v1.1.6 前只改写已存在的行）
- **写坏配置不可能**：新配置先落 `config.yaml.new`，用内核 `mihomo -t` **校验通过才替换正式配置**；原子写盘（fsync + rename），热重载失败自动回滚旧配置，中途断电/断网不会留下半份配置
- **内容判定**：订阅返回 HTML（需登录 / 被拦截）、JSON、Base64 节点列表或空响应时，直接给出原因并中止，不会把垃圾写进配置
- **手动获取 + 热重载**：状态页点击「订阅」行即可重新拉取，通过 Clash API `PUT /configs?force=true` 热重载，不重启进程；已配置订阅但还没有节点时，打开状态页会自动获取一次

**自定义规则**（v1.1.4+）
- **订阅更新不覆盖**：自定义规则单独保存在数据目录的 `custom-rules.txt`，每次拉取订阅后以 `type: file` 的 rule-provider 重新注入，并在 `MATCH` 兜底规则之前插入 `RULE-SET,custom,💬 Ai平台`；注入**幂等**（v1.1.6 前重复刷新可能叠加多条）
- **局域网 API 添加**：`POST /api/custom_rules` 追加规则并自动热重载，支持批量与删除（见 [状态页 API](#状态页-api)）

**状态页**（`http://<NAS-IP>:9092`，维护与更新入口）
- **运行状态**：Clash API 在线 / 离线、内核版本、面板版本、模式、节点数、规则数、订阅状态，每 5 秒刷新
- **页面内自定义对话框**（v1.1.6+）：点击「内核版本」「面板版本」「订阅」后，确认、分步进度、结果都在页面内的模态框里完成，样式与页面一致；**不再出现浏览器原生弹窗**（fnOS 桌面里那种带「x.x.x.x:9092 上的嵌入式页面显示」标题的系统框）。支持 Esc 取消 / 回车确认 / 点遮罩关闭，任务进行中不可误关；失败时定位到具体步骤并说明「原配置 / 原内核未被改动」
- **内核热更新**（v1.1.2+）：点击「内核版本」→ 查询 GitHub 最新版 → 下载 → 解压校验 → 原子替换二进制 → 重启内核进程，无需重新发版；任一步失败都保留原内核
- **多架构热更新**（v1.1.6+）：按本机 `platform.machine()` 选择上游资产（x86_64→amd64、aarch64→arm64、armv7l→armv7/armv6、riscv64、loongarch64 等），上游没有适配包时在下载前就明确拒绝；可用 `MIHOMO_CORE_ARCH` 手工指定
- **内置面板与一键更新**：面板静态文件随包分发（`app/panel-dist` → 数据目录 `ui/`），点「面板版本」即检查并更新（下载上游 `compressed-dist.tgz`，安全解压后整目录原子替换，不重启内核、代理不中断）；直连失败自动走本机 7890 兜底
- **统一入口**：桌面图标**直接打开 MetaCubeXD 面板**（`app/ui/config` 的 url 指向 `:9092/ui/`，由状态页同源反代 `/ui/` 与 `/_api/` 到内核，局域网与外网 HTTPS / FN Connect 均可直接使用；面板还没挂载时回落状态页并给一键安装提示，不会白屏）。面板「← 状态页」浮钮返回维护页，因此**不需要独立的面板 fpk**；浏览器访问 `:9092` 仍是状态页，底部高亮文字「**MetaCubeXD**」在当前窗口同源直达面板（v1.2.4 起不再新开窗口）

**命令行 `mihomoctl`**（v1.1.6+，随包附带）
- **不依赖状态页在线**：在 NAS 上直接 import 状态页同一套引擎，也可 `--remote http://<NAS>:9092` 从其他机器操作
- **体检**：`mihomoctl doctor` 一次列清内核 API / 端口 / 配置校验 / 订阅 / 规则依赖的策略组 / geo 数据 / 面板 / 磁盘 / 权限 / 上游版本，每项带修复建议
- **覆盖日常操作**：状态、订阅读写与拉取、内核与面板更新、自定义规则增删、配置校验、日志过滤、生命周期控制、Clash API 直通
- 详见 [命令行 mihomoctl](#命令行-mihomoctl)

**合规**
- 随包附带 mihomo 的 GPLv3 许可证全文，安装时显示协议并需同意

## 快速开始

### 桌面端（Windows / macOS）

1. 从 [Releases](https://github.com/techysy/mihomo-core/releases/latest) 下载对应安装器或便携版并运行，系统托盘出现 **Mihomo Core** 图标
2. **首次无订阅启动会自动弹出初始化页**（`http://127.0.0.1:9092/setup`，也可右键托盘「打开状态页」进入）：在页面顶部的「初始化订阅地址」卡片填入订阅链接并保存拉取；随后右键托盘开启「系统代理」或点击「打开 MetaCubeXD 面板」切换节点
3. 数据目录：`Windows` 为 `%APPDATA%\mihomo-core\`，`macOS` 为 `~/.mihomo-core/`；控制台 CLI `mihomoctl` 已随安装包附带（`%LOCALAPPDATA%\Programs\Mihomo Core\mihomoctl.exe` 或 `MihomoCore.app/Contents/MacOS/mihomoctl`）

### Docker 容器部署

```bash
docker run -d \
  --name mihomo-core \
  --restart unless-stopped \
  -p 7890:7890 -p 9090:9090 -p 9092:9092 \
  -v ~/.mihomo-core:/data \
  ghcr.io/techysy/mihomo-core:latest
```

启动后访问 `http://<HOST-IP>:9092/` 配置订阅或打开 `/ui/` 面板（也可使用仓库根目录的 `docker-compose.yml`）。

### Linux Standalone Server / PyPI

```bash
# 方式 A：Releases 独立压缩包
tar -xzf MihomoCore-Server-*-linux-amd64.tar.gz && cd mihomo-core-server-*
./start.sh start

# 方式 B：PyPI（含可选桌面托盘）
pipx install "mihomo-core[tray]"
mihomo-core            # 前台托管运行；或 mihomo-core tray 启动托盘
```

### 飞牛 fnOS

1. 从 [Releases](https://github.com/techysy/mihomo-core/releases/latest) 下载与架构对应的 fpk，在 fnOS 应用中心**手动安装**（安装时需同意许可协议）
2. 应用中心 → Mihomo Core →「**应用设置**」，填写订阅名称（可留空）与订阅链接并保存；然后重启应用，或打开状态页点击「订阅」行立即拉取
3. 打开桌面 **Mihomo Core** 图标 —— 直接进 MetaCubeXD 面板（`http://<NAS-IP>:9090/ui/`，与 API 同源，打开即连，无需填写地址）；面板右下角「**← 状态页**」浮钮回到状态页，确认「Clash API (:9090)」显示「在线」、节点数正常
   （订阅配置里带 `secret` 时，面板会提示一并填写。fnOS 每个应用只能注册一个桌面图标，v1.2.3 起这个图标给面板，状态页由面板里的浮钮进；浏览器直接访问 `http://<NAS-IP>:9092` 也能到状态页）
4. 局域网设备（手机 / 电脑）把 HTTP 或 SOCKS5 代理指向 `<NAS-IP>:7890`

> API 地址和代理地址请用 **NAS 的局域网 IP**（如 `192.168.31.101`），不要用 `127.0.0.1`（那是访问者自己的设备）。
> v1.1.4 安装包未附带默认 `config.yaml`：不配置订阅时，内核只会生成仅含 `mixed-port: 7890` 的最小配置，9090 不会开放、局域网也无法使用代理，状态页显示「离线」。请先完成第 2 步。

<details>
<summary><b>端口被占用 / 残留进程处理</b></summary>

卸载 / 重装后提示端口被占用（9090 / 7890 / 9092），说明有残留进程。SSH 到 NAS 执行：

**先试应用自己的清理逻辑**（v1.1.6 起只清本应用进程，最安全）：

```bash
/vol*/@appcenter/mihomo-core/cmd/main stop     # 或 mihomoctl doctor 看是谁占着端口
```

仍被占用时，**用 lsof 精确定位，不要用 `pkill -f mihomo`** —— 那会连带结束 NAS 上其他 mihomo / Clash 实例（别的应用、Docker 里的都可能中招）：

```bash
# 看端口被谁占用
lsof -i :9090 -i :7890 -i :9092
# 确认命令行确实是本应用（路径含 @appcenter/mihomo-core）再杀
ps -p <PID> -o args=
kill -9 <PID>

# 确认端口已释放（应无输出）
ss -tln | grep -E ':9090|:7890|:9092'
```

卸载时应用已自动清理进程和端口；仍被占用多半是手动测试的残留，或端口被别的应用占用（`mihomoctl doctor` 会指出是哪一种）。

</details>

## 配置与订阅

**订阅初始化与后续修改**

- **Web 状态页（全平台通用）**：首次未配置订阅访问 `http://<地址>:9092/` 或直接访问 `http://<地址>:9092/setup`（`/init`），页面顶部自动显示 **「首次使用 · 初始化订阅地址」** 引导卡片与当前平台接入提示；配置成功后可随时在状态页点击「订阅」行或重访 `/setup` **修改、更换链接或清除订阅**。
- **fnOS 应用设置**：飞牛 fnOS 还可在「应用中心 → Mihomo Core → 应用设置」填入「订阅名称」与「订阅链接」，与状态页配置共用同一份 `subscription_url`（`名称|链接`），留空保存即清除订阅。
- **修改安全保护**：更换订阅链接后，原有的 `custom-rules.txt` 自定义规则会自动保留并重新注入；新配置必须先通过 `mihomo -t` 校验才会原子替换 `config.yaml`，失败自动回滚。开启 `MIHOMO_STATUS_KEY` 后，未携带 `?key=` 时前端不会泄露或误覆盖已脱敏的链接。

| 字段 | 说明 |
| --- | --- |
| 订阅名称 | 自定义名称（如「机场A」），显示在状态页「订阅」行；可留空 |
| 订阅链接 | 返回 **Clash / mihomo YAML** 的订阅地址；Base64 列表/HTML 登录页会被拦截并报错 |

- 配置了订阅时，**每次启动或拉取都会重新拉取并整份覆盖 `config.yaml`**：手工修改 `config.yaml` 会在下次拉取时覆盖，需要长期保留的规则请写进 `custom-rules.txt`
- 端口与局域网策略按平台自动适配：桌面端默认 `127.0.0.1`（防防火墙弹窗，可切换允许局域网），Docker / Linux Server / fnOS 默认 `allow-lan: true`（`0.0.0.0`）

**自定义规则**：`<数据目录>/custom-rules.txt`，可在状态页点击「自定义规则」弹窗增删，或通过 CLI/API 管理，每行一条规则（走 `💬 Ai平台` 策略组），例如：

```
DOMAIN-SUFFIX,ai
DOMAIN-SUFFIX,example.com
```

**跨平台数据目录**（卸载 / 更新镜像均保留数据）：

- **Windows 桌面**：`%APPDATA%\mihomo-core\`
- **macOS 桌面 / Homebrew / PyPI**：`~/.mihomo-core/`
- **Docker**：容器内 `/data`（建议挂载 `-v ~/.mihomo-core:/data`）
- **Linux Standalone Server**：包内 `data/` 或 `MIHOMO_DATA_DIR`
- **飞牛 fnOS**：`TRIM_PKGVAR`（通常为 `/volN/@appdata/mihomo-core/`）

```
<DATA_DIR>/
├── config.yaml          运行配置（校验通过后原子覆盖；失败保留原配置）
├── subscription_url     订阅配置（名称|链接）
├── custom-rules.txt     自定义规则（订阅更新不覆盖）
├── desktop.json         桌面端偏好（allow_lan / auto_sys_proxy / port）
├── bin/                 只读目录或冻结环境热更新后的 mihomo 二进制
├── geoip.metadb · geosite.dat
├── ui/ · ui.version     内置 MetaCubeXD 面板文件与版本标记
├── cache.db · mihomo.log · mihomo.pid · status.pid
```

更多说明与常见问题见 [使用说明](docs/USER-GUIDE.md)。

## 命令行与 Agent 调用（独立单元）

`mihomoctl` 随全平台分发包保留并提供（仅依赖 Python 标准库），**不依赖状态页在线**：本地模式下直接调用 `status_server` / `core_manager` 同一套引擎（原子写盘、`mihomo -t` 校验、失败回滚），指定 `--remote` 时走状态页 HTTP API。专为个人命令行运维与 **AI Agent / 自动化脚本调用**设计。

### 各平台调用方式

| 平台 | 命令入口 | 说明 |
| --- | --- | --- |
| PyPI / pipx | `mihomoctl …` 或 `mihomo-core ctl …` | 全局 PATH 直接可用 |
| Windows 桌面安装版 | `"%LOCALAPPDATA%\Programs\Mihomo Core\mihomoctl.exe"`（或 `MihomoCore.exe ctl …`） | 随安装器附带原生控制台 CLI |
| macOS 桌面 `.app` | `/Applications/MihomoCore.app/Contents/MacOS/mihomoctl` | 打包在 `.app` 内，可软链至 `/usr/local/bin/mihomoctl` |
| Homebrew | `mihomoctl …`（或 `mihomo-core`） | Formula 自动注册到 Homebrew `bin/` |
| Docker | `docker exec mihomo-core mihomoctl …` | 镜像内已链至 `/usr/local/bin/mihomoctl` |
| Linux Server / fnOS | `./mihomoctl …`（或 `/volN/@appcenter/mihomo-core/mihomoctl`） | 位于安装目录根路径 |
| 任意机器远程调度 | `mihomoctl --remote http://<HOST>:9092 --key <KEY> …` | 跨机控制 NAS / 容器 / 服务器 |

### Agent 自动化调用规范

- **结构化输出**：追加 `--json` 获取标准 JSON（如 `status --json`、`doctor --json`、`sub show --json`、`rules list --json`、`sysproxy status --json`）
- **非交互确认**：涉及重启/停止/热更新的操作传入 `--yes`（否则返回退出码 `4`，不阻塞交互提示）
- **确定性退出码**：`0` 成功 · `1` 执行失败 · `2` 参数或模式用法错误 · `3` 内核/状态页不可达 · `4` 需要 `--yes` 确认
- **鉴权与数据目录隔离**：通过 `--key`（或环境变量 `MIHOMO_STATUS_KEY`）传递 API 密钥，通过 `--data-dir` 指定隔离目录

```bash
# Agent 常用巡检与编排示例
mihomoctl doctor --json                             # 全链路体检（端口/配置/订阅/Geo/面板/权限）
mihomoctl status --json                             # 读取运行态、节点数、端口与平台信息
mihomoctl sub set "https://example.com/sub" "主订阅" --restart --json
mihomoctl rules add openai.com anthropic.com        # 幂等追加规则并自动热重载
mihomoctl sysproxy on --json                        # 桌面端开启系统代理
mihomoctl core update --yes                         # 非交互式内核热更新
mihomoctl --remote http://192.168.31.101:9092 --key "$KEY" status --json
```

| 命令 | 作用 |
| --- | --- |
| `status` | Clash API、内核 / 面板版本、模式、节点与规则数、订阅、平台、数据目录 |
| `doctor` | 体检：进程 / 端口 / 配置校验 / 关键设置 / 订阅 / 规则策略组 / geo 数据 / 面板 / 磁盘与权限 / 上游版本，每项带修复建议 |
| `config test` / `config show` | 用内核 `mihomo -t` 校验 `config.yaml` / 输出配置摘要 |
| `sub show` / `sub set <url> [名称]` / `sub clear` / `sub update` | 订阅查看、写入、清除与热重载拉取（支持 `--json`） |
| `rules list` / `add` / `del` / `set` / `file` | 自定义规则管理（裸域名自动补 `DOMAIN-SUFFIX,`）并自动热重载 |
| `sysproxy [status\|on\|off]` | 查询或切换桌面系统代理（Windows / macOS，支持 `--json`） |
| `core check` / `core update --yes` | 查询上游最新版 / 执行内核热更新 |
| `panel version` / `check` / `update --yes` / `prepare` | 内置 MetaCubeXD 面板查看、更新与预装 |
| `logs [行数] [--grep 正则]` | 日志尾部查询与过滤 |
| `start` / `stop` / `restart` / `status-svc` | 生命周期控制（依次兼容 `cmd/main`、`start.sh` 与 `/api/core/control`） |
| `api <路径> [方法] [JSON]` | 直通 Clash API，如 `api /proxies`、`api /configs PATCH '{"mode":"global"}'` |
| `version` | 版本、二进制路径、数据目录与架构信息 |

## 状态页 API

状态页服务（`app/status_server.py`，仅用 Python 标准库）监听 `0.0.0.0:9092`，除页面本身外提供以下接口，均返回 JSON。

**会改状态的动作推荐用 POST**（v1.1.5 及更早文档里是 GET，GET 入口仍可用，只是响应多带一个 `deprecated` 字段）：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/` · `/setup` · `/init` | 状态页与订阅初始化 / 修改引导页 |
| GET | `/api/status` | 内核在线、版本、模式、节点数、规则数、订阅状态、`panel_version` / `panel_installed` / `panel_served` / `panel_path`、`custom_rules`、`os`、`arch`、`install_channel`、`allow_lan`、`system_proxy_supported`、`data_dir`、端口、`tasks`、`auth` |
| GET / POST | `/api/subscription` | 查询当前订阅（开启密钥未鉴权时脱敏 `masked: true`）/ 保存或清除订阅（`action: set \| clear`） |
| GET / POST | `/api/system_proxy` | 查询或开关桌面系统代理（Windows / macOS） |
| POST | `/api/core/control` | 独立托管模式启停 / 重启内核（`action: start \| stop \| restart`） |
| GET | `/api/health` | 轻量健康检查：应用版本、内核版本、面板版本、架构、是否需要密钥 |
| POST | `/api/update_subscription` | 拉取订阅 → 强制端口与 `allow-lan` → 注入自定义规则 → `mihomo -t` 校验 → 原子写入 → 热重载；失败保留原配置 |
| GET | `/api/core_check` | 只查上游最新版：`{ok, current, latest, tag, arch, asset, url, size, uptodate}` |
| POST | `/api/update_core` | 内核热更新（**忽略请求体**，下载源只能由服务端查询）；已是最新返回 `{ok:true, uptodate:true}` |
| POST | `/api/update_panel` | 安装 / 更新内置面板：查上游 → 下载 `compressed-dist.tgz`（直连失败走 7890 兜底）→ 安全解压（拒绝越界路径）→ 整目录原子替换 → 确保 `external-ui` 已配 → 必要时重启内核挂载 `/ui`；任一步失败保留原面板 |
| GET | `/api/panel_check` | 只查面板最新版：`{ok, current, latest, tag, asset, url, size, uptodate, installed, served}` |
| GET | `/api/task_status?name=core\|subscription\|panel` | 任务分步进度（`state` / `step` / `detail` / `steps`），供页面模态框轮询 |
| GET | `/api/custom_rules` | 列出自定义规则 `{ok, rules[], count, path}` |
| POST | `/api/custom_rules` | `{"rule":"example.ai"}` 或 `{"action":"add\|remove\|set","rules":[…]}`：自动规范化类型、去重、原子写入并热重载 |
| DELETE | `/api/custom_rules?rule=example.ai` | 删除一条规则 |
| GET | `/api/panel_version` | 内置面板状态：`{ok, version, served, path}`；未安装时 `ok:false` 并说明 |
| POST | `/api/config_test` | 用内核校验当前 `config.yaml` |
| GET | `/api/logs?tail=200` | 日志尾部（最多 2000 行 / 256KB） |

**响应约定**：请求被受理就返回 200，业务成败看 JSON 里的 `ok`；只有忙（409）、未授权（401）、入参错误（400）、路径不存在（404）才用非 200，方便 `curl -f` 与监控脚本区分。

**可选鉴权**：设置环境变量 `MIHOMO_STATUS_KEY` 后，所有会改状态的接口需要 `X-Api-Key` 请求头（或 `?key=`，状态页会自动从地址读取并带上）；只读接口保持开放。未授权返回 401，页面也会提示在地址后加 `?key=你的密钥`。

```bash
curl -s -X POST http://<NAS-IP>:9092/api/custom_rules \
  -H "Content-Type: application/json" -d '{"rule":"example.ai"}'
# → {"ok": true, "message": "规则已添加", "applied": ["DOMAIN-SUFFIX,example.ai"], "count": 3, "reloaded": true}

curl -s -X POST http://<NAS-IP>:9092/api/update_subscription | jq
# → {"ok": true, "message": "机场A：订阅更新成功（128 个节点）", "nodes": 128, "reloaded": true}

curl -s http://<NAS-IP>:9092/api/task_status?name=subscription | jq '.state,.step,.detail'
```

## 项目结构

```
mihomo-core/
├── app/                          核心后端与 fnOS app.tgz 载荷
│   ├── status_server.py          状态页 + Web API + /ui/、/_api/ 同源反代（:9092）
│   ├── core_manager.py           跨平台 OS/架构/路径隔离、.zip/.gz 热更新、CoreManager 与系统代理
│   ├── mihomoctl                 零依赖命令行工具（状态 / 体检 / 订阅读写 / 更新 / 规则 / 日志）
│   ├── ui/config                 fnOS 桌面入口（iframe / url，指向 9092）
│   └── GPL-3.0.txt               mihomo 许可证全文
├── desktop/                      轻量 Python 桌面托盘（pystray + Pillow + PyInstaller）
│   ├── tray_app.py · tray_core.py 托盘菜单、开机自启、系统代理与局域网开关
│   ├── gen_desktop_icons.py      生成 Win .ico / macOS .icns / 托盘图标
│   ├── installer.iss             Windows Inno Setup 安装脚本
│   └── build.ps1 · build.sh      Windows / macOS 本地构建脚本
├── server/                       Linux Standalone Server 启动脚本与 systemd 单元
├── mihomo_core/                  PyPI 分发包入口（mihomo-core / mihomoctl）
├── packaging/                    Homebrew Formula 与 winget 清单模板
├── Dockerfile · docker-compose.yml  多架构 Docker 构建与编排
├── cmd/ · config/ · wizard/ · manifest  飞牛 fnOS 原生生命周期与清单（保持兼容）
├── scripts/                      selftest.py · gen_icon.py · build-pypi.py · render-pkg-manifests.py
└── .github/workflows/            tests · build-fpk · build-desktop-{win,mac} · build-server · docker-publish · publish-pypi · update-pkg-manifests
```

<details>
<summary><b>开发者：源码构建与发版</b></summary>

**在线构建（推荐）**

推送 `v*` tag（或在 Actions 页手动运行并填写版本号）会触发 `build-fpk.yml`：

1. 版本号优先取 tag（`v1.1.4` → `1.1.4`），其次手动输入，最后读 `manifest`
2. x86（`ubuntu-24.04`）与 ARM（`ubuntu-24.04-arm`）两路并行：下载 MetaCubeX/mihomo 最新 `mihomo-linux-amd64|arm64-<tag>.gz`、MetaCubeX/meta-rules-dat 最新 `geoip.metadb` / `geosite.dat`、fnpack 1.2.1（校验 SHA256）
3. 用 sed 写入 `manifest` 的 `version` / `arch`（`x86_64` / `aarch64`）/ `platform`（`x86` / `arm`），运行 `scripts/gen_icon.py` 生成图标
4. 分别把 `app/ui/config` 的入口类型改为 `url` 和 `iframe` 各打一次包，产物 `mihomo-core-<版本>-<arch>.fpk` / `mihomo-core-<版本>-iframe-<arch>.fpk`
5. tag 构建时自动上传到对应 Release

**本地构建**

`.gitignore` 排除了大文件，clone 后需自行准备：

| 文件 | 说明 | 来源 |
| --- | --- | --- |
| `app/mihomo` | mihomo 内核二进制（x86 用 `linux-amd64`，ARM 用 `linux-arm64`） | [MetaCubeX/mihomo](https://github.com/MetaCubeX/mihomo) Releases |
| `app/geoip.metadb` · `app/geosite.dat` | GeoIP / GeoSite 数据 | [MetaCubeX/meta-rules-dat](https://github.com/MetaCubeX/meta-rules-dat) Releases |
| `ICON.PNG` · `ICON_256.PNG` | fnpack 必需的图标 | `python3 scripts/gen_icon.py .` |
| `app/config.yaml`（可选） | 首次启动的默认配置，未配置订阅时使用 | 自行编写（v1.1.2 及以前的安装包曾附带，含 `external-controller: 0.0.0.0:9090`、`allow-lan: true`） |

```bash
python3 scripts/gen_icon.py .
# ARM 构建先把 manifest 改为 arch = aarch64、platform = arm
chmod +x cmd/* app/mihomoctl app/status_server.py   # fnpack 原样保留权限位
fnpack build -d .       # 输出 mihomo-core.fpk
```

**自测（提交前跑这个）**

```bash
python3 scripts/selftest.py            # 全部三套
python3 scripts/selftest.py --only engine -v
```

离线运行、不联网、不需要 NAS：用假 GitHub / 假内核 / 假订阅源 / 假 Clash API（含 `/ui` 挂载状态）与自造的面板压缩包，覆盖订阅改写与校验闸门、原子写盘与回滚、规则注入幂等、内核热更新各失败分支、**内置面板全链路**（external-ui 注入与幂等、下载→解压→原子替换、越界包拒绝、单顶层目录布局、体积上限、直连失败走代理兜底、随包面板装配、版本回读）、任务互斥、接口状态码与鉴权、页面不含原生弹窗、桌面入口 `/ui/` 的重定向与回落、CLI 本地与远程模式及退出码。`.github/workflows/tests.yml` 在 x86 与 ARM 两个 runner 上跑同一套检查。

**版本号**

版本号出现在三处：`manifest`（`version`）、`app/status_server.py`（`MIHOMO_APP_VERSION` 默认值）、`cmd/main`（`MIHOMO_APP_VERSION:-` 默认值）。在线构建只改 `manifest`，状态页显示的版本来自后两处，发版前需手动同步。早期在 NAS 上手工打包的流程与部署注意事项见 [docs/RELEASE.md](docs/RELEASE.md)。

**换行符**：`cmd/*` 与 `app/*.py`、`manifest` 必须是 **LF**（`.gitattributes` 已锁定）。Windows 上 `core.autocrlf=true` 检出带 CRLF 会让 NAS 报 `/bin/bash^M: bad interpreter`。

**环境变量**（全部可选，`cmd/main` 会自动传给状态页）

| 变量 | 默认 | 作用 |
| --- | --- | --- |
| `MIHOMO_STATUS_PORT` | `9092` | 状态页端口 |
| `MIHOMO_PROXY_PORT` | `7890` | 混合代理端口（订阅改写按此值强制） |
| `MIHOMO_API_PORT` | `9090` | Clash API 端口 |
| `MIHOMO_CLASH_API` | `http://127.0.0.1:9090` | Clash API 完整地址 |
| `MIHOMO_PANEL_REPO` | `MetaCubeX/metacubexd` | 内置面板的上游仓库 |
| `MIHOMO_PANEL_ASSET` | `compressed-dist.tgz` | 面板 release 资产名 |
| `MIHOMO_PANEL_PROXY` | `http://127.0.0.1:<代理端口>` | 面板直连失败时的兜底代理 |
| `MIHOMO_PANEL_DIST` | 随包 `panel-dist` | 面板静态文件来源目录（打包 / 测试用） |
| `MIHOMO_DATA_DIR` | 由脚本位置推导 | 数据目录（`cmd/main` 传 `TRIM_PKGVAR`） |
| `MIHOMO_APP_VERSION` | `2.0.0` | 状态页显示的应用版本 |
| `MIHOMO_STATUS_KEY` | 空（不鉴权） | 设置后写操作需带 `X-Api-Key` |
| `MIHOMO_SKIP_CONFIG_TEST` | 空 | 设为 `1` 跳过 `mihomo -t` 校验（仅排障逃生用） |
| `MIHOMO_CORE_ARCH` | 按 `platform.machine()` | 手工指定内核热更新的资产架构 |
| `MIHOMO_REPO` | `MetaCubeX/mihomo` | 热更新查询的上游仓库 |
| `MIHOMO_GITHUB_API` / `MIHOMO_GITHUB_BASE` | 官方地址 | 指向 GitHub 镜像 |
| `MIHOMO_CMD_TIMEOUT` / `MIHOMO_START_WAIT` | `8` / `40` | `cmd/main` 单次命令超时 / 就绪等待秒数 |

</details>

## 已知限制

- **v1.1.4 起需要先配置订阅**：安装包未附带默认 `config.yaml`，不配订阅时 9090 不开放、代理只监听本机
- **订阅必须是 Clash / mihomo YAML**：Base64 节点列表、HTML 登录页、JSON 都会被拒绝并给出原因；配置了订阅后每次启动 / 手动获取都会整份重写 `config.yaml`（需要长期保留的规则写 `custom-rules.txt`）
- **端口固定为 7890 / 9090 / 9092**：订阅拉取会强制改写这几项，直接编辑 `config.yaml` 里的端口会在下次更新时被覆盖。确需改端口，用环境变量 `MIHOMO_PROXY_PORT` / `MIHOMO_API_PORT` / `MIHOMO_STATUS_PORT`（`cmd/main` 与状态页都按它们检测），不要改配置文件
- **自定义规则依赖 `💬 Ai平台` 策略组**：订阅里没有同名 proxy-group 时，注入规则后的配置无法加载。v1.1.6 起这类问题会在 `mihomo -t` 校验阶段被拦下并明确报错，**原配置保持不变**（此前是写进去之后内核加载失败）
- **内核热更新需要能访问 GitHub**：查询用 `api.github.com`（偶发 403 限流，稍后重试），下载失败会保留原内核。可用 `MIHOMO_GITHUB_API` / `MIHOMO_GITHUB_BASE` 指向镜像；`MIHOMO_CORE_ARCH` 可手工指定资产架构
- **升级 fpk 会把内核还原为打包时的版本**：热更新适用于两次发版之间跟进上游
- **状态页与局域网 API 默认无鉴权**（监听 `0.0.0.0:9092`，可触发内核更新、添加规则）。v1.1.6 起可设置 `MIHOMO_STATUS_KEY` 要求写操作带密钥（只读接口仍开放，便于监控采集）。Clash API 是否有 `secret` 取决于订阅内容。**无论如何都不要暴露到公网**
- 内核热更新最后一步会重启内核，代理中断几秒（对话框里会先说明）；面板更新只换静态文件、不重启内核
- `external-ui` 路由只在内核**启动**时注册（`PUT /configs` 热重载不会补上），所以首次挂上面板会重启内核一次；之后换面板文件不需要
- 状态页对 `config.yaml` 的解析是文本级的（正则改写顶层键、统计 `- name:`），不是完整 YAML 解析：订阅里把 `proxies` 写在 `proxy-providers` 里、或用 YAML 锚点复用节点时，「节点数」可能偏小，以 MetaCubeXD 面板显示为准
- `mihomoctl` 的订阅写入、规则覆盖、生命周期控制需要**在 NAS 上以应用用户运行**（本地模式）；`--remote` 模式下这些会受 API 密钥约束

## 文档

- [使用说明](docs/USER-GUIDE.md)：订阅配置、内核热更新、状态页各项、常见问题
- [v1.1.2 测试报告](docs/TEST-REPORT-v1.1.2.md)：7 项完整测试记录
- [v1.1.2 可行性报告](docs/FEASIBILITY-v1.1.2.md)：需求分析与实测链路
- [发布流程](docs/RELEASE.md)：版本规则与手工发版步骤
- [更新日志](CHANGELOG.md)

## 相关项目

- [MetaCubeX/mihomo](https://github.com/MetaCubeX/mihomo)：内核（GPLv3），本应用用它的 `external-ui` 托管面板
- [MetaCubeX/metacubexd](https://github.com/MetaCubeX/metacubexd)：面板前端上游（MIT），其 release 资产 `compressed-dist.tgz` 就是内置的面板
- [metacubexd-fnos](https://github.com/techysy/metacubexd-fnos)：旧版独立面板应用（v1.2.0 起不再需要，可卸载；v1.2.3 起面板内置「← 主页」浮钮，连桌面窗口的返回路径也不需要它了）

## 许可证

- **mihomo 内核**：GPLv3（见 [`app/GPL-3.0.txt`](app/GPL-3.0.txt)），源码见 [MetaCubeX/mihomo](https://github.com/MetaCubeX/mihomo)；本项目不修改内核源码
- **本应用**（manifest / cmd / status_server.py / 配置）：MIT

两部分说明均在 [LICENSE](LICENSE) 中。
