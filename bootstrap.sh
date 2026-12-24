#!/usr/bin/env bash
set -euo pipefail

# TekSetup single-command bootstrapper for fresh KDE Neon & Linux Mint installs.
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/tekzel/TekSetup/main/bootstrap.sh | bash
# Or pass arguments to main.py:
#   curl -fsSL https://raw.githubusercontent.com/tekzel/TekSetup/main/bootstrap.sh | bash -s -- --cli --dry-run

REPO_URL="${TEKSETUP_REPO:-https://github.com/tekzel/TekSetup}"
BRANCH="${TEKSETUP_BRANCH:-main}"
INSTALL_DIR="${TEKSETUP_DIR:-$HOME/.local/share/teksetup}"

echo "============================================"
echo "  TekSetup Bootstrapper"
echo "============================================"

# Ensure Python 3 and Qt bindings are installed for the Desktop GUI
need_apt=()
command -v python3 >/dev/null 2>&1 || need_apt+=(python3)
command -v curl >/dev/null 2>&1 || need_apt+=(curl)
command -v git >/dev/null 2>&1 || need_apt+=(git)

if ! python3 -c "import PySide6" >/dev/null 2>&1 && ! python3 -c "import PyQt5" >/dev/null 2>&1; then
    need_apt+=(python3-pyqt5)
fi

if [[ ${#need_apt[@]} -gt 0 ]]; then
    echo "Installing bootstrap dependencies: ${need_apt[*]}"
    sudo apt-get update
    sudo apt-get install -y "${need_apt[@]}"
fi

mkdir -p "$(dirname "$INSTALL_DIR")"

if [[ -d "$INSTALL_DIR/.git" ]]; then
    echo "Updating TekSetup in $INSTALL_DIR ..."
    git -C "$INSTALL_DIR" fetch origin "$BRANCH" --depth 1 >/dev/null 2>&1 || true
    git -C "$INSTALL_DIR" reset --hard "origin/$BRANCH" >/dev/null 2>&1 || git -C "$INSTALL_DIR" pull --ff-only || true
else
    rm -rf "$INSTALL_DIR"
    echo "Downloading TekSetup from $REPO_URL ..."
    git clone --depth 1 --branch "$BRANCH" "$REPO_URL.git" "$INSTALL_DIR"
fi

# Pre-authenticate sudo in the terminal if interactive so the GUI doesn't have to ask immediately
if [[ -t 0 ]] && command -v sudo >/dev/null 2>&1; then
    echo "Authenticating sudo for setup tasks..."
    sudo -v || true
fi

echo "Launching TekSetup..."
exec python3 "$INSTALL_DIR/main.py" "$@"
