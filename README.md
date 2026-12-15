<div align="center">

# Mihomo Core

**全平台 Mihomo（Clash Meta）内核管理器：轻量系统托盘 + Web 状态页 + 内置 MetaCubeXD 同源反代 + 订阅校验与内核热更新**

[![Release](https://img.shields.io/github/v/release/techysy/mihomo-core?label=%E7%89%88%E6%9C%AC&color=2563eb)](https://github.com/techysy/mihomo-core/releases/latest)
[![Tests](https://img.shields.io/github/actions/workflow/status/techysy/mihomo-core/tests.yml?branch=master&label=CI)](https://github.com/techysy/mihomo-core/actions/workflows/tests.yml)
[![Downloads](https://img.shields.io/github/downloads/techysy/mihomo-core/total?label=%E4%B8%8B%E8%BD%BD&color=16a34a)](https://github.com/techysy/mihomo-core/releases)
[![Docker](https://img.shields.io/badge/Docker-ghcr.io%2Ftechysy%2Fmihomo--core-blue?logo=docker)](https://github.com/techysy/mihomo-core/pkgs/container/mihomo-core)
[![Platform](https://img.shields.io/badge/%E5%B9%B3%E5%8F%B0-Windows%20%7C%20macOS%20%7C%20Linux%20%7C%20fnOS%20%7C%20Docker-6b7280)](#下载)
[![License](https://img.shields.io/badge/%E8%AE%B8%E5%8F%AF-MIT%20%2B%20GPLv3%EF%BC%88%E5%86%85%E6%A0%B8%EF%BC%89-f59e0b)](LICENSE)

[下载](#下载) · [架构](#架构) · [快速开始](#快速开始) · [使用指南](docs/USER-GUIDE.md) · [CLI 与 API](docs/CLI-AND-API.md) · [构建与发版](docs/RELEASE.md) · [更新日志](CHANGELOG.md) · [English](README.en.md)

<img src="https://github.com/user-attachments/assets/c46ff9d2-d7df-4b34-a07f-e85866b48aaa" width="860" alt="Mihomo Core 状态页（内置 MetaCubeXD 面板入口）">

</div>

全平台 mihomo 内核服务与轻量托盘管理器：支持 **Windows / macOS 轻量桌面托盘**、**Linux 独立服务端**、**Docker 多架构容器**、**PyPI / Homebrew / winget** 以及 **飞牛 fnOS 原生 `.fpk`**。内置 **MetaCubeXD 面板**，并通过状态页（`9092`）提供 `/ui/` 与 `/_api/` 同源反向代理（HTTP + WebSocket），局域网 HTTP 与外网 HTTPS 打开即连。

| 端口 | 用途 |
| --- | --- |
| `7890` | 混合代理（HTTP / SOCKS5），本机或局域网代理出口 |
| `9090` | Clash API（控制端）+ 内置 MetaCubeXD 面板（`/ui/`） |
| `9092` | Web 状态页 / `/setup` 订阅向导 + `/ui/` 与 `/_api/` 同源反代 |

## 架构

<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/architecture.svg">
  <img src="docs/architecture-light.svg" width="860" alt="Mihomo Core 架构">
</picture>

</div>

- **核心托管与生命周期（`core_manager.py` / `cmd/main`）**：跨平台管理并守护 `mihomo` 内核，统一隔离数据目录与进程清理边界（不误杀同机其他 Clash 实例），内置 `geoip.metadb` / `geosite.dat` 预置与多架构 `.zip` / `.gz` 原子热更新。
- **Web 状态页与同源反代（`status_server.py` `:9092`）**：零第三方依赖提供状态总览、`/setup` 订阅初始化向导、页面内三段式任务进度框、`mihomo -t` 配置校验闸门与失败回滚，并将 `/ui/*` 与 `/_api/*` 同源反代至内核 `:9090`。
- **内置 MetaCubeXD 面板**：静态文件随包分发并在数据目录维护（`ui/`），自带主题跟随「← 状态页」返回浮钮；支持局域网直连 `:9090/ui/` 与外网 HTTPS 同源访问 `:9092/ui/`。
- **轻量化交互层**：桌面端通过 `pystray` 系统托盘控制开关代理、模式与开机自启；自动化与终端运维统一使用零依赖 `mihomoctl` CLI（支持 `--json`、`--yes` 与 `--remote`）。

## 下载

从 [**Releases**](https://github.com/techysy/mihomo-core/releases/latest) 下载对应平台产物，或通过容器 / 包管理器安装：

| 平台 | 产物 / 命令 | 说明 |
| --- | --- | --- |
| Windows（安装版） | `MihomoCore-Win-Setup-<版本>-x64.exe` | 轻量系统托盘 + 开机自启 + 一键系统代理（默认仅听 `127.0.0.1`） |
| Windows（便携版） | `MihomoCore-Win-Portable-<版本>-x64.exe` | 单文件免安装，双击进托盘 |
| macOS（Apple Silicon / Intel） | `MihomoCore-Mac-Setup-<版本>-{arm64,x64}.dmg` | 轻量菜单栏托盘（ad-hoc 签名，首次需右键→打开） |
| Linux Standalone | `MihomoCore-Server-<版本>-linux-{amd64,arm64}.tar.gz` | 独立服务端压缩包（含 `start.sh` 与 `systemd` 示例） |
| Docker（amd64 / arm64） | `ghcr.io/techysy/mihomo-core:latest` | 多架构容器镜像，持久化 `/data` |
| PyPI（pipx / pip） | `pipx install "mihomo-core[tray]"` | 跨平台 CLI 与托盘，首启自动下载适配内核与面板 |
| Homebrew（macOS / Linux） | `brew install techysy/tap/mihomo-core` | 配合 `brew services start mihomo-core` 后台常驻 |
| winget（Windows） | `winget install techysy.MihomoCore` | 对接 Releases Windows 安装包 |
| 飞牛 fnOS（x86 / ARM） | `mihomo-core-<版本>-{x86,arm}.fpk` / `...-iframe-...fpk` | url 版 / iframe 内嵌窗口版，保留原升级路径 |

## 快速开始

- **Windows / macOS 桌面**：运行安装包或便携版后系统托盘出现 **Mihomo Core**，首次无订阅会自动弹出 `http://127.0.0.1:9092/setup` 填写订阅；随后右键托盘开启「系统代理」或打开 MetaCubeXD 面板。
- **Docker**：
  ```bash
  docker run -d --name mihomo-core --restart unless-stopped \
    -p 7890:7890 -p 9090:9090 -p 9092:9092 \
    -v ~/.mihomo-core:/data ghcr.io/techysy/mihomo-core:latest
  ```
  启动后访问 `http://<HOST-IP>:9092/` 初始化订阅或访问 `/ui/` 打开面板（仓库另有 `docker-compose.yml`）。
- **Linux Standalone / PyPI**：解压后执行 `./start.sh start`，或使用 `pipx install "mihomo-core[tray]"` 后运行 `mihomo-core` / `mihomo-core tray`。
- **飞牛 fnOS**：在应用中心手动安装 `.fpk`，在「应用设置」或状态页 `:9092/setup` 填写订阅，点击桌面图标直达内置面板（局域网设备代理指向 `<NAS-IP>:7890`）。

> 订阅校验机制、自定义规则（`custom-rules.txt`）、跨平台数据目录、端口占用排查与常见问题，详见 [**完整使用指南**](docs/USER-GUIDE.md)。

## 命令行与 Agent 调用

`mihomoctl`（纯 Python 标准库）保留并覆盖全平台，既可用于本地排障，也可通过 `--json` / `--yes` / `--remote` 供 AI Agent 与脚本编排：

```bash
mihomoctl doctor --json                             # 全链路体检（端口/配置/订阅/Geo/面板/权限）
mihomoctl status --json                             # 读取运行态、节点数、端口与平台信息
mihomoctl sub set "https://example.com/sub" "主订阅" --restart --json
mihomoctl rules add openai.com anthropic.com        # 幂等追加规则并自动热重载
mihomoctl sysproxy on --json                        # 桌面端开启系统代理
mihomoctl core update --yes                         # 非交互式内核热更新
mihomoctl --remote http://<HOST>:9092 --key "$KEY" status --json
```

> 全部子命令、退出码约定、状态页 HTTP API 与环境变量清单，见 [**CLI 与状态页 API 文档**](docs/CLI-AND-API.md)。

## 项目结构

```
mihomo-core/
├── app/                   核心后端：status_server.py · core_manager.py · mihomoctl · fnOS ui/config
├── desktop/               轻量桌面托盘（pystray + Pillow + PyInstaller + Inno Setup）
├── server/                Linux Standalone Server 启动脚本与 systemd 单元
├── mihomo_core/           PyPI 分发包入口（mihomo-core / mihomoctl）
├── packaging/             Homebrew Formula 与 winget 清单模板
├── cmd/ · config/ · wizard/ · manifest   飞牛 fnOS 原生生命周期与清单
├── scripts/               selftest.py 离线自测 · gen_icon.py · build-pypi.py · render-pkg-manifests.py
└── .github/workflows/     tests · build-fpk · build-desktop-{win,mac} · build-server · docker-publish · publish-pypi · update-pkg-manifests
```

## 文档

- [完整使用指南](docs/USER-GUIDE.md) — 各平台详细上手、订阅配置与保护机制、自定义规则、内核/面板热更新、数据目录、端口排查与已知限制
- [命令行 `mihomoctl` 与状态页 API](docs/CLI-AND-API.md) — 命令行手册、Agent 自动化规范、HTTP API 端点表与环境变量参考
- [源码构建与发版指南](docs/RELEASE.md) — 全平台 CI 流水线、本地构建与 `scripts/selftest.py` 离线自测
- [更新日志](CHANGELOG.md) · [v1.1.2 测试报告](docs/TEST-REPORT-v1.1.2.md) · [v1.1.2 可行性报告](docs/FEASIBILITY-v1.1.2.md)

## 相关项目与许可证

- [MetaCubeX/mihomo](https://github.com/MetaCubeX/mihomo)（内核，**GPLv3**，许可证全文见 [`app/GPL-3.0.txt`](app/GPL-3.0.txt)，本项目不修改内核源码）
- [MetaCubeX/metacubexd](https://github.com/MetaCubeX/metacubexd)（内置面板前端，**MIT**）
- 本项目脚本、状态页、托盘与托管代码采用 **MIT** 协议，详见 [LICENSE](LICENSE)。
