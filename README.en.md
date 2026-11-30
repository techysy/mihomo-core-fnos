# Mihomo Core (mihomo-core-fnos)

[![GitHub release](https://img.shields.io/github/v/release/techysy/mihomo-core-fnos?label=Latest&color=blue)](https://github.com/techysy/mihomo-core-fnos/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](https://github.com/techysy/mihomo-core-fnos/blob/main/LICENSE)
[![mihomo: GPLv3](https://img.shields.io/badge/mihomo-GPLv3-blueviolet.svg)](https://github.com/MetaCubeX/mihomo)
[![fnOS](https://img.shields.io/badge/fnOS-1.1.31xx+-orange.svg)](https://developer.fnnas.com/docs/guide)
[![Arch: x86_64](https://img.shields.io/badge/Arch-x86__64-lightgrey.svg)]()

An fnOS app: **standalone mihomo proxy core** (auto-start) with the **MetaCubeXD** panel **built in**.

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

```
┌──────────────────────── mihomo-core (this app) ────────────────────────┐
│  mihomo core                                                           │
│   mixed 7890 (proxy)   9090 (Clash API + built-in MetaCubeXD at /ui/)  │
│   status page 9092 (maintenance: updates, subscription, rules)         │
└────────────────────────────────────────────────────────────────────────┘
```

## Ports

| Port | Purpose |
|------|---------|
| `7890` | Mixed proxy (HTTP/SOCKS5 system proxy) |
| `9090` | Clash API **and** the built-in MetaCubeXD panel at `/ui/` |
| `9092` | Status page (maintenance: updates / subscription / rules) |

## Install

1. Download `mihomo-core-x.x.x.fpk` from [Releases](https://github.com/techysy/mihomo-core-fnos/releases)
2. Install it manually in fnOS App Center (license agreement shown)
3. Open **Mihomo Core** on the desktop (status page), then click **Open control panel** at the bottom — the panel is served by the core itself at `http://<NAS-IP>:9090/ui/` and connects with no API address to fill in
   (fnOS registers only one desktop icon per app, so the icon goes to the status page; the panel is one click inside it)
4. Add your nodes/subscription — mihomo-core loads them automatically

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

## Config

- Config file: `<data-dir>/config.yaml` (copied from the package on first start)
- **Subscription**: enter your subscription URL in **App Center → App Settings**; it's written into the mihomo config and pulled on restart
- After adding nodes, restart mihomo-core in App Center to apply (or trigger reload in the panel)
- To change proxy `7890` / Clash API `9090`, edit config.yaml and restart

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
