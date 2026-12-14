# Mihomo Core

[![GitHub release](https://img.shields.io/github/v/release/techysy/mihomo-core?label=Latest&color=blue)](https://github.com/techysy/mihomo-core/releases)
[![CI](https://img.shields.io/github/actions/workflow/status/techysy/mihomo-core/tests.yml?branch=master&label=CI)](https://github.com/techysy/mihomo-core/actions/workflows/tests.yml)
[![PyPI](https://img.shields.io/pypi/v/mihomo-core?label=PyPI&color=3776ab)](https://pypi.org/project/mihomo-core/)
[![Docker](https://img.shields.io/badge/Docker-ghcr.io%2Ftechysy%2Fmihomo--core-blue?logo=docker)](https://github.com/techysy/mihomo-core/pkgs/container/mihomo-core)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](https://github.com/techysy/mihomo-core/blob/master/LICENSE)
[![mihomo: GPLv3](https://img.shields.io/badge/mihomo-GPLv3-blueviolet.svg)](https://github.com/MetaCubeX/mihomo)

Cross-platform **mihomo (Clash Meta) core manager** with a lightweight system tray, built-in **MetaCubeXD** panel (same-origin `/ui/` & `/_api/` proxy), web status page, subscription validation, and core hot-update — supporting **Windows / macOS Desktop**, **Linux Server**, **Docker**, **PyPI / Homebrew / winget**, and **fnOS (`.fpk`)**.

- Mixed proxy port: `7890`
- Clash API + built-in panel: `9090` (panel at `/ui/`)
- Status page (maintenance entry): `9092`

---

## Features

- ✅ Standalone mihomo core, auto-starts with fnOS
- ✅ Service + built-in status page (core online / version / proxies / rules)
- ✅ **MetaCubeXD panel built in**: served by the core itself via `external-ui` at `http://<NAS-IP>:9090/ui/` — same origin as the API, opens already connected, no separate panel app to install (any other Clash client still works)
- ✅ Subscription config: fill URL in App Center app settings; auto-pull with hot-reload, forces `allow-lan: true`
- ✅ **Core hot update**: click the core version on the status page to upgrade to the latest GitHub release — no repackaging needed (v1.1.2+)
- ✅ **Panel update**: click the panel version to install/update it from the upstream `compressed-dist.tgz` (safe extraction, atomic directory swap, no core restart)
- ✅ Preseeded geoip data (avoids public-network download failure on first start)
- ✅ Respects mihomo's GPLv3 license

## Architecture

<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/architecture.svg">
  <img src="docs/architecture-light.svg" width="860" alt="Mihomo Core Architecture">
</picture>

</div>

- **mihomo-core**: cross-platform core supervisor + web status/setup server (`:9092`), serving mixed proxy (`:7890`), Clash API & built-in MetaCubeXD (`:9090` + same-origin `/ui/` & `/_api/` proxy), plus lightweight desktop tray (Win/macOS) and standalone `mihomoctl` CLI.

## Ports

| Port | Purpose |
|------|---------|
| `7890` | Mixed proxy (HTTP/SOCKS5 system proxy) |
| `9090` | Clash API **and** the built-in MetaCubeXD panel at `/ui/` |
| `9092` | Status page (maintenance: updates / subscription / rules) |

## Install

- **Windows / macOS Desktop (Tray)**: download `MihomoCore-Win-Setup-<ver>-x64.exe` / `MihomoCore-Win-Portable-<ver>-x64.exe` / `MihomoCore-Mac-Setup-<ver>-{arm64,x64}.dmg` from [Releases](https://github.com/techysy/mihomo-core/releases/latest), or install via `winget install techysy.MihomoCore` / `brew install techysy/tap/mihomo-core`.
- **Docker**: `docker run -d -p 7890:7890 -p 9090:9090 -p 9092:9092 -v ~/.mihomo-core:/data ghcr.io/techysy/mihomo-core:latest`
- **Linux Server / PyPI**: extract `MihomoCore-Server-<ver>-linux-{amd64,arm64}.tar.gz` and run `./start.sh start`, or `pipx install "mihomo-core[tray]"`.
- **fnOS**: download `mihomo-core-<ver>-{x86,arm}.fpk` (or `-iframe-`) from [Releases](https://github.com/techysy/mihomo-core/releases) and install manually in App Center.

> ⚠️ Use the **NAS LAN IP** (e.g. `192.168.31.101:9090`), not `127.0.0.1` (that's the user's own device).

## Port in use / leftover process

If you get `port in use` (9090 / 7890 / 9092) after uninstall/reinstall, a process is leftover. SSH into the NAS and run:

**Try the app's own cleanup first** (v1.1.6+ only kills its own processes, safest):

```bash
/vol*/@appcenter/mihomo-core/cmd/main stop     # or: mihomoctl doctor — it says who holds the port
```

If still occupied, **locate the PID with `lsof` instead of `pkill -f mihomo`** — that would also kill any *other* mihomo / Clash instance on the NAS (other apps, containers):

```bash
lsof -i :9090 -i :7890 -i :9092
ps -p <PID> -o args=          # confirm it belongs to this app before killing
kill -9 <PID>

ss -tln | grep -E ':9090|:7890|:9092'   # should output nothing
```

> 💡 The app cleans up on uninstall; if a port is still taken it's usually leftover from manual testing, or another app owns it (`mihomoctl doctor` tells you which).

## Config & Subscription Initialization

- **Web Onboarding (`/setup` or `/`)**: On first launch without a subscription, opening `http://127.0.0.1:9092/` (Desktop auto-opens `/setup`) displays an inline **Initialize Subscription** guide tailored to your runtime (`Desktop 127.0.0.1`, `Docker`, `Linux Server`, `fnOS`).
- **Modify / Switch Anytime**: Click the **Subscription** row on the status page or visit `/setup` to update or clear your subscription. Custom rules (`custom-rules.txt`) are preserved automatically, and `mihomo -t` validates before swapping `config.yaml`.
- **fnOS App Settings**: Still supported in **App Center → App Settings** and stays in sync with `subscription_url`.
- **Isolated Data Directory**: Windows `%APPDATA%\mihomo-core`, macOS/Linux `~/.mihomo-core`, Docker `/data`, fnOS `/volN/@appdata/mihomo-core`.

## CLI & Agent Integration (`mihomoctl`)

`mihomoctl` (zero third-party dependencies, Python stdlib only) is retained across all platforms for both terminal maintenance and **autonomous AI Agent / script orchestration**:

| Platform | Binary / Command |
| --- | --- |
| PyPI / pipx / Homebrew | `mihomoctl` (or `mihomo-core ctl`) |
| Windows Desktop | `%LOCALAPPDATA%\Programs\Mihomo Core\mihomoctl.exe` (or `MihomoCore.exe ctl`) |
| macOS Desktop | `/Applications/MihomoCore.app/Contents/MacOS/mihomoctl` |
| Docker / Linux Server / fnOS | `docker exec mihomo-core mihomoctl` / `./mihomoctl` |
| Remote control | `mihomoctl --remote http://<HOST>:9092 --key <KEY> ...` |

```bash
mihomoctl doctor --json            # full diagnostics JSON
mihomoctl status --json            # runtime snapshot JSON
mihomoctl sub set "https://example.com/sub" "Main" --restart --json
mihomoctl rules add openai.com     # append rule + auto hot-reload
mihomoctl sysproxy on --json       # toggle desktop OS proxy
mihomoctl core update --yes        # non-interactive update (exit code 4 if --yes missing)
```

Exit codes: `0` ok · `1` failed · `2` usage error · `3` unreachable · `4` needs `--yes`.

## Build from source

### Files to prepare

Large files are gitignored; prepare after clone:

| File | Description | Source |
|------|-------------|--------|
| `app/mihomo` | mihomo core binary (x86-64) | [MetaCubeX/mihomo](https://github.com/MetaCubeX/mihomo) Releases |
| `app/geoip.metadb` | MaxMind GeoIP database | mihomo/Clash geoip source |

### Build

```bash
cd /vol1/1000/fnOS\ App/build/mihomo-core-fnos/
fnpack build
# outputs mihomo-core.fpk
```

## License

- **mihomo core**: GPLv3 (see `GPL-3.0.txt`), from [MetaCubeX/mihomo](https://github.com/MetaCubeX/mihomo)
- **This app** (packaging scripts / status page / config): MIT (see `LICENSE`)

## Docs

- [User guide (中文)](docs/USER-GUIDE.md) — subscription config, core hot update, FAQ
- [v1.1.2 test report](docs/TEST-REPORT-v1.1.2.md) — full 7-item test record
- [v1.1.2 feasibility report](docs/FEASIBILITY-v1.1.2.md) — requirement analysis & live-path verification
- [Release process](docs/RELEASE.md) — versioning & release steps

## Related

- [mihomo](https://github.com/MetaCubeX/mihomo) — core (GPLv3); its `external-ui` serves the built-in panel
- [MetaCubeXD upstream](https://github.com/MetaCubeX/metacubexd) — panel frontend (MIT); its release asset `compressed-dist.tgz` is the built-in panel
- [metacubexd-fnos](https://github.com/techysy/metacubexd-fnos) — the old standalone panel app (not needed since v1.2.0; safe to uninstall — since v1.2.3 the desktop icon opens the built-in panel directly, and the panel carries its own "← status page" button)
