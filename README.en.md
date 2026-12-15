<div align="center">

# Mihomo Core

**Cross-platform Mihomo (Clash Meta) core manager: lightweight tray + Web status/setup page + built-in MetaCubeXD same-origin proxy + subscription validation & core hot-update**

[![GitHub release](https://img.shields.io/github/v/release/techysy/mihomo-core?label=Latest&color=blue)](https://github.com/techysy/mihomo-core/releases/latest)
[![CI](https://img.shields.io/github/actions/workflow/status/techysy/mihomo-core/tests.yml?branch=master&label=CI)](https://github.com/techysy/mihomo-core/actions/workflows/tests.yml)
[![Downloads](https://img.shields.io/github/downloads/techysy/mihomo-core/total?label=Downloads&color=16a34a)](https://github.com/techysy/mihomo-core/releases)
[![Docker](https://img.shields.io/badge/Docker-ghcr.io%2Ftechysy%2Fmihomo--core-blue?logo=docker)](https://github.com/techysy/mihomo-core/pkgs/container/mihomo-core)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![mihomo: GPLv3](https://img.shields.io/badge/mihomo-GPLv3-blueviolet.svg)](https://github.com/MetaCubeX/mihomo)

[Install](#install) · [Architecture](#architecture) · [Quick Start](#quick-start) · [CLI & API](docs/CLI-AND-API.md) · [User Guide (中文)](docs/USER-GUIDE.md) · [Changelog](CHANGELOG.md) · [中文](README.md)

<img src="https://github.com/user-attachments/assets/c46ff9d2-d7df-4b34-a07f-e85866b48aaa" width="860" alt="Mihomo Core Status Page">

</div>

Cross-platform **mihomo (Clash Meta)** service and lightweight tray manager supporting **Windows / macOS Desktop**, **Linux Standalone Server**, **Docker (GHCR)**, **PyPI / Homebrew / winget**, and **fnOS (`.fpk`)**. Ships with the **MetaCubeXD** panel built in and exposes a same-origin `/ui/` & `/_api/` reverse proxy (HTTP + WebSocket) on `:9092` so both LAN HTTP and remote HTTPS work out of the box.

| Port | Purpose |
| --- | --- |
| `7890` | Mixed proxy (HTTP / SOCKS5) |
| `9090` | Clash API & built-in MetaCubeXD panel (`/ui/`) |
| `9092` | Web status & `/setup` onboarding + same-origin `/ui/` & `/_api/` proxy |

## Architecture

<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/architecture.svg">
  <img src="docs/architecture-light.svg" width="860" alt="Mihomo Core Architecture">
</picture>

</div>

- **Cross-platform Supervisor (`core_manager.py` / `cmd/main`)**: Manages and supervises `mihomo` with isolated per-OS data directories, scoped process cleanup (never kills unrelated Clash instances), preseeded `geoip.metadb` / `geosite.dat`, and atomic `.zip`/`.gz` core hot-updates.
- **Status Server & Same-origin Proxy (`status_server.py` `:9092`)**: Python stdlib-only service providing runtime status, `/setup` subscription onboarding, in-page progress modals, `mihomo -t` validation gate with automatic rollback, and `/ui/*` + `/_api/*` reverse proxying.
- **Built-in MetaCubeXD**: Bundled panel static files with a theme-aware "← Status" floating button — accessible directly on `:9090/ui/` or via same-origin `:9092/ui/`.
- **Desktop Tray & `mihomoctl` CLI**: `pystray` tray app for Windows/macOS (defaults to `127.0.0.1`, one-click system proxy & LAN toggle), plus zero-dependency `mihomoctl` CLI (`--json`, `--yes`, `--remote`) for terminal maintenance and AI Agent automation.

## Install

Download installers/archives from [**Releases**](https://github.com/techysy/mihomo-core/releases/latest) or use a container / package manager:

| Platform | Artifact / Command | Notes |
| --- | --- | --- |
| Windows (Setup / Portable) | `MihomoCore-Win-Setup-<ver>-x64.exe` / `...-Portable-...` | Lightweight tray, auto-start & system proxy (`127.0.0.1` by default) |
| macOS (Apple Silicon / Intel) | `MihomoCore-Mac-Setup-<ver>-{arm64,x64}.dmg` | Menu bar tray (ad-hoc signed) |
| Linux Standalone | `MihomoCore-Server-<ver>-linux-{amd64,arm64}.tar.gz` | Includes `start.sh` & `systemd` unit |
| Docker (amd64 / arm64) | `ghcr.io/techysy/mihomo-core:latest` | Multi-arch image, mount `/data` |
| PyPI | `pipx install "mihomo-core[tray]"` | Cross-platform CLI & tray |
| Homebrew | `brew install techysy/tap/mihomo-core` | Supports `brew services start mihomo-core` |
| winget | `winget install techysy.MihomoCore` | Tracks Windows Setup releases |
| fnOS (x86 / ARM) | `mihomo-core-<ver>-{x86,arm}.fpk` / `...-iframe-...fpk` | Preserves fnOS upgrade path |

## Quick Start

- **Windows / macOS Desktop**: Launch the app — first run without a subscription auto-opens `http://127.0.0.1:9092/setup`. Save your Clash YAML subscription, then enable **System Proxy** or open **MetaCubeXD** from the tray menu.
- **Docker**:
  ```bash
  docker run -d --name mihomo-core --restart unless-stopped \
    -p 7890:7890 -p 9090:9090 -p 9092:9092 \
    -v ~/.mihomo-core:/data ghcr.io/techysy/mihomo-core:latest
  ```
  Visit `http://<HOST-IP>:9092/` to initialize your subscription or open `/ui/` (see `docker-compose.yml`).
- **Linux Server / PyPI**: Extract the tarball and run `./start.sh start`, or install via `pipx install "mihomo-core[tray]"` and run `mihomo-core` / `mihomo-core tray`.
- **fnOS**: Install the `.fpk` manually in App Center, configure your subscription in **App Settings** or `:9092/setup`, and point LAN devices to `<NAS-IP>:7890`.

## CLI & Agent Quick Peek (`mihomoctl`)

```bash
mihomoctl doctor --json                             # Full diagnostics (ports, config, geo, panel)
mihomoctl status --json                             # Runtime snapshot
mihomoctl sub set "https://example.com/sub" "Main" --restart --json
mihomoctl rules add openai.com anthropic.com        # Append rule + hot-reload
mihomoctl sysproxy on --json                        # Toggle desktop OS proxy
mihomoctl core update --yes                         # Non-interactive hot-update (exit 4 if omitted)
```

## Docs & License

- [CLI (`mihomoctl`) & Status API Reference](docs/CLI-AND-API.md)
- [User Guide (中文)](docs/USER-GUIDE.md) · [Release & Build Guide (中文)](docs/RELEASE.md) · [Changelog](CHANGELOG.md)
- **License**: **MIT** for this project ([LICENSE](LICENSE)); **GPLv3** for the bundled [MetaCubeX/mihomo](https://github.com/MetaCubeX/mihomo) core ([`app/GPL-3.0.txt`](app/GPL-3.0.txt)).
