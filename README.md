# TekSetup

**TekSetup** is a native Qt desktop setup assistant (with CLI support) built to take a freshly installed **KDE Neon** or **Linux Mint** PC to your ideal workspace in one click.

## Quick Start on a Fresh Linux PC

Open a terminal and run:

```bash
curl -sL tekzel.github.io/s | bash
```

*(Alias: `curl -sL tekzel.github.io/setup | bash`, or directly via `curl -fsSL https://raw.githubusercontent.com/tekzel/TekSetup/main/bootstrap.sh | bash`.)*

The bootstrapper automatically ensures `python3`, `git`, `curl`, and Qt bindings (`python3-pyqt5` if needed) are installed, downloads TekSetup into `~/.local/share/teksetup`, and opens the desktop GUI.

## Features

- **Distro-Aware Presets & Minimal KDE Plasma 6.6+ Detection:** Automatically detects **KDE Neon** vs **Linux Mint** (and desktop environment / session / architecture / APT Plasma version) and pre-selects the right preset:
  - Uses `pkcon` on KDE Neon and `apt` on Linux Mint for system updates.
  - Pre-selects KDE Plasma 6 items (**PlasmaDesign** & pre-packaged Plasma 6 themes) only when KDE Plasma 6 is detected.
  - On non-KDE APT distros whose native repositories ship **KDE Plasma 6.6+** (e.g., Ubuntu 26.04 / Linux Mint 27, Debian Forky/Sid), displays a missing-KDE notice and pre-selects an optional minimal **KDE Plasma 6** install (`--no-install-recommends` Wayland core, conditional X11 session on Plasma 6.6–6.7, automatic Plasma Login Manager / SDDM switching without removing existing desktops, plus Konsole, Dolphin, and Kate). Never installs Plasma 5.x or adds third-party PPAs.
  - Installs `mint-meta-codecs` on Mint or non-interactive GStreamer/FFmpeg codecs on Neon/Ubuntu.
- **Included Applications & System Tasks:**
  - **System Setup:** Full system update, Flathub setup, CLI essentials + FUSE 2 + codecs, optional minimal **KDE Plasma 6.6+** desktop installation, hardware drivers check (with optional auto-install).
  - **Uninstall Firefox:** Cleanly removes Firefox across `apt`, `snap`, and `flatpak`.
  - **Floorp Web Browser:** Installs from Flathub and sets as default browser.
  - **fastfetch:** Official PPA with automatic GitHub Release `.deb` fallback.
  - **Superfile (`spf`):** Modern TUI file browser installed directly from GitHub Releases into `/usr/local/bin/spf`.
  - **micro & eza:** Modern terminal text editor (`micro`) and icon-enabled `ls` replacement (`eza`) via APT.
  - **Konsole:** Installs KDE Konsole (and sets it as the default terminal on Linux Mint/Cinnamon).
  - **pCloud Drive:** Fetches the latest official AppImage via pCloud's release API, verifies its SHA-512 checksum, installs FUSE 2, extracts its icon, and adds a launcher entry.
  - **Gear Lever:** Installs Flathub's AppImage manager.
  - **ArtCraft Launcher:** Configures the official ArtCraft OCI Flatpak repo and installs ArtCraft Launcher.
  - **Google Antigravity App & CLI (`agy`):** Configures Google's official APT repo for Antigravity App and installs the standalone `agy` CLI.
  - **Timeshift:** Installs the Timeshift system snapshot & restore utility via APT.
  - **LanPulse Client:** Installs **LanPulse** from `tekzel.github.io/lp` in enforced **client mode** (`--role client`) with SSH & RDP detection and enablement, Wake-on-LAN, login autostart, and optional pairing password.
  - **PlasmaDesign:** Installs the latest `.deb` from `tekzel/PlasmaDesign` GitHub Releases (automatically falling back to cloning the git repo + `./install-desktop.sh` if no release `.deb` exists yet, or when dev mode is checked).
- **Desktop & Customization:**
  - **Fish Shell:** Installs `fish`, sets it as your default login shell (`chsh`), disables the default greeting, and writes clean marker-guarded config in `~/.config/fish/config.fish`.
  - **Starship Prompt:** Installs Starship via the official installer and wires it into both `fish` and `bash`.
  - **JetBrainsMono Nerd Font:** Downloads the latest Nerd Fonts release into `~/.local/share/fonts/JetBrainsMonoNerdFont` and refreshes `fc-cache`.
  - **Bundled Configs (`configs/`):** Installs curated Fish, Starship, and Konsole configurations with automatic `.teksetup.bak` backups.
  - **KDE Plasma 6 Theme Selector (`themes/catalog.json`):** Choose from pre-packaged PlasmaDesign theme bundles (**Aquamarine**, **Citrine**, **Emerald**, **Ruby**, **Sapphire**) downloaded on demand from GitHub Releases with SHA-256 verification, or pick any custom `.tar.gz` archive.
  - Optional custom dotfiles Git repo or local folder importer.
- **Safe & Transparent:** Automatic startup version check with one-click self-update (pass `--no-update-check` to skip), live installed-status badges, **Dry Run** preview mode, live streaming log console with per-task failure summaries, cancellation support, and single-prompt `sudo` keepalive.

## Running Locally & CLI Mode

```bash
# Launch Desktop GUI
python3 main.py

# List presets, tasks, and live installed status in terminal
python3 main.py --list

# Preview the auto-detected preset without making changes
python3 main.py --cli --preset auto --dry-run

# Run specific tasks via CLI
python3 main.py --cli --tasks install_fastfetch,install_floorp --dry-run

# Preview optional minimal KDE Plasma 6.6+ install (choose DM or skip X11)
python3 main.py --cli --tasks install_kde_plasma --kde-dm auto --dry-run
python3 main.py --cli --tasks install_kde_plasma --kde-dm keep --no-kde-x11 --dry-run
```

## Adding New Apps or Tasks

1. Add a check function and task runner function in `teksetup/tasks/apps.py` (or `system.py` / `desktop.py`).
2. Register a `SetupTask(...)` entry in `teksetup/catalog.py` and include its ID in any relevant `PRESETS`.
