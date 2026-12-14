# Mihomo Core Standalone Server

## Requirements
- Python >= 3.7 (`python3`)

## Quick Start

```bash
tar -xzf mihomo-core-server-*.tar.gz
cd mihomo-core-server
./start.sh start
# or run in foreground:
./start.sh run
```

- Status Page & Built-in MetaCubeXD: `http://127.0.0.1:9092` (`/ui/` for MetaCubeXD)
- Mixed Proxy (HTTP/SOCKS5): `7890`
- Clash API: `9090`
- CLI: `./start.sh ctl status` / `./start.sh ctl doctor`

## systemd Deployment

```bash
sudo mkdir -p /opt/mihomo-core /var/lib/mihomo-core
sudo cp -r . /opt/mihomo-core/
sudo cp mihomo-core.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now mihomo-core
```
