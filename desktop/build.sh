#!/usr/bin/env bash
# Mihomo Core 桌面版一键构建 (macOS)
# 产物：desktop/dist/MihomoCore-Mac-Setup-<ver>-<arch>.dmg (ad-hoc 签名)
set -euo pipefail

DESKTOP_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_DIR="$(dirname "$DESKTOP_DIR")"
VERSION="${1:-$(grep -E '^version[[:space:]]*=' "$REPO_DIR/manifest" | head -1 | sed 's/.*=//;s/[[:space:]]//g')}"
MACH="$(uname -m)"
ARCH="amd64"
DMG_ARCH="x64"
if [ "$MACH" = "arm64" ] || [ "$MACH" = "aarch64" ]; then
  ARCH="arm64"
  DMG_ARCH="arm64"
fi

echo "== Mihomo Core macOS Desktop Build (v${VERSION}, ${DMG_ARCH}) =="

STAGE="${DESKTOP_DIR}/staging"
rm -rf "$STAGE" && mkdir -p "$STAGE/panel-dist"

resolve_tag() {
  curl -fsSLI -o /dev/null -w '%{url_effective}' "https://github.com/$1/releases/latest" | sed 's#.*/tag/##'
}

MTAG="$(resolve_tag MetaCubeX/mihomo)"
RTAG="$(resolve_tag MetaCubeX/meta-rules-dat)"
PTAG="$(resolve_tag MetaCubeX/metacubexd)"

curl -fL --retry 3 -o "$STAGE/mihomo.gz" "https://github.com/MetaCubeX/mihomo/releases/download/${MTAG}/mihomo-darwin-${ARCH}-${MTAG}.gz"
gunzip -f "$STAGE/mihomo.gz"
chmod +x "$STAGE/mihomo"

curl -fL --retry 3 -o "$STAGE/geoip.metadb" "https://github.com/MetaCubeX/meta-rules-dat/releases/download/${RTAG}/geoip.metadb"
curl -fL --retry 3 -o "$STAGE/geosite.dat" "https://github.com/MetaCubeX/meta-rules-dat/releases/download/${RTAG}/geosite.dat"

curl -fL --retry 3 -o "$STAGE/panel.tgz" "https://github.com/MetaCubeX/metacubexd/releases/download/${PTAG}/compressed-dist.tgz"
tar -xzf "$STAGE/panel.tgz" -C "$STAGE/panel-dist"
if [ ! -f "$STAGE/panel-dist/index.html" ]; then
  inner="$(find "$STAGE/panel-dist" -mindepth 1 -maxdepth 1 -type d | head -1)"
  [ -n "$inner" ] && [ -f "$inner/index.html" ]
  mv "$inner"/* "$STAGE/panel-dist/" && rmdir "$inner"
fi
echo "$PTAG" > "$STAGE/panel-dist/.panel-version"
rm -f "$STAGE/panel.tgz"

cp "$REPO_DIR/app/mihomoctl" "$STAGE/mihomoctl.py"

cd "$DESKTOP_DIR"
python3 gen_desktop_icons.py

pyinstaller --noconfirm --clean --windowed --onedir \
  --name "MihomoCore" \
  --icon "icon.icns" \
  --osx-bundle-identifier "com.techysy.mihomo-core" \
  --paths "$REPO_DIR/app" \
  --paths "$DESKTOP_DIR" \
  --hidden-import status_server \
  --hidden-import core_manager \
  --hidden-import tray_core \
  --add-data "icon.png:." \
  --add-data "icon-template.png:." \
  --add-data "icon-tray-on.png:." \
  --add-data "icon-tray-off.png:." \
  --add-data "$STAGE/mihomo:." \
  --add-data "$STAGE/geoip.metadb:." \
  --add-data "$STAGE/geosite.dat:." \
  --add-data "$STAGE/panel-dist:panel-dist" \
  tray_app.py

pyinstaller --noconfirm --clean --console --onefile \
  --name "mihomoctl" \
  --paths "$REPO_DIR/app" \
  --paths "$STAGE" \
  --paths "$DESKTOP_DIR" \
  --hidden-import status_server \
  --hidden-import core_manager \
  --hidden-import mihomoctl \
  ctl_entry.py

APP_PATH="dist/MihomoCore.app"
cp "dist/mihomoctl" "$APP_PATH/Contents/MacOS/mihomoctl"
chmod +x "$APP_PATH/Contents/MacOS/mihomoctl"
codesign --force --deep --sign - "$APP_PATH"
codesign --verify --deep --strict --verbose=2 "$APP_PATH"

DMG_OUT="dist/MihomoCore-Mac-Setup-${VERSION}-${DMG_ARCH}.dmg"
rm -f "$DMG_OUT"
DMG_STAGE="dist/dmg-stage"
rm -rf "$DMG_STAGE" && mkdir -p "$DMG_STAGE"
cp -R "$APP_PATH" "$DMG_STAGE/"
ln -s /Applications "$DMG_STAGE/Applications"
hdiutil create -volname "Mihomo Core" -srcfolder "$DMG_STAGE" -ov -format UDZO "$DMG_OUT"
rm -rf "$DMG_STAGE"
ls -lh "$DMG_OUT"
