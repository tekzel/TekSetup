#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_ID="org.tekzel.teksetup"
DATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}"
ICON_DIR="$DATA_DIR/icons/hicolor/scalable/apps"
APPS_DIR="$DATA_DIR/applications"

mkdir -p "$ICON_DIR" "$APPS_DIR"
cp "$SCRIPT_DIR/assets/teksetup.svg" "$ICON_DIR/${APP_ID}.svg"

cat > "$APPS_DIR/${APP_ID}.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=TekSetup
GenericName=Linux Post-Install Assistant
Comment=Automated setup assistant for KDE Neon and Linux Mint
Exec=python3 "$SCRIPT_DIR/main.py"
Path=$SCRIPT_DIR
Icon=$ICON_DIR/${APP_ID}.svg
Terminal=false
Categories=System;Settings;Qt;
StartupNotify=true
StartupWMClass=${APP_ID}
EOF

chmod 644 "$APPS_DIR/${APP_ID}.desktop"
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
fi

echo "Installed TekSetup desktop launcher: $APPS_DIR/${APP_ID}.desktop"
