"""Declarative catalog of setup tasks and distro-aware presets."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Optional

from .runner import CommandRunner
from .system_info import SystemInfo
from .tasks.apps import (
    check_antigravity_app,
    check_antigravity_cli,
    check_artcraft,
    check_eza,
    check_fastfetch,
    check_firefox_removed,
    check_fish,
    check_floorp,
    check_gearlever,
    check_jetbrains_nerd_font,
    check_konsole,
    check_lanpulse,
    check_micro,
    check_pcloud,
    check_plasmadesign,
    check_starship,
    check_superfile,
    check_timeshift,
    task_install_antigravity_app,
    task_install_antigravity_cli,
    task_install_artcraft,
    task_install_eza,
    task_install_fastfetch,
    task_install_fish,
    task_install_floorp,
    task_install_gearlever,
    task_install_jetbrains_nerd_font,
    task_install_konsole,
    task_install_lanpulse,
    task_install_micro,
    task_install_pcloud,
    task_install_plasmadesign,
    task_install_starship,
    task_install_superfile,
    task_install_timeshift,
    task_remove_firefox,
)
from .tasks.desktop import (
    check_bundled_configs,
    check_plasma_theme,
    check_shell_config,
    task_apply_dotfiles,
    task_apply_plasma_theme,
    task_configure_shell,
    task_install_bundled_configs,
)
from .tasks.kde import check_kde_plasma, task_install_kde_plasma
from .tasks.system import (
    check_flathub,
    task_check_drivers,
    task_enable_flathub,
    task_install_essentials_codecs,
    task_update_system,
)

TaskFn = Callable[[CommandRunner, SystemInfo, dict[str, Any]], None]
CheckFn = Callable[[SystemInfo], tuple[bool, str]]


@dataclass(frozen=True)
class SetupTask:
    id: str
    name: str
    category: str
    description: str
    runner: TaskFn
    needs_sudo: bool = False
    kde_only: bool = False
    check_fn: Optional[CheckFn] = None
    badge: str = ""


CATEGORIES = [
    "System Setup",
    "KDE Plasma 6",
    "Applications",
    "Desktop & Customization",
]

TASKS: list[SetupTask] = [
    # --- System Setup ---
    SetupTask(
        id="remove_firefox",
        name="Uninstall Firefox",
        category="System Setup",
        description="Removes Firefox cleanly across APT, Snap, and Flatpak (runs before system updates).",
        runner=task_remove_firefox,
        needs_sudo=True,
        check_fn=check_firefox_removed,
        badge="Remove",
    ),
    SetupTask(
        id="update_system",
        name="Full System Update",
        category="System Setup",
        description="Updates packages cleanly (pkcon on KDE Neon, apt upgrade on Linux Mint/Ubuntu).",
        runner=task_update_system,
        needs_sudo=True,
        badge="Distro-aware",
    ),
    SetupTask(
        id="enable_flathub",
        name="Enable Flathub",
        category="System Setup",
        description="Ensures Flatpak and the Flathub repository are installed and ready.",
        runner=task_enable_flathub,
        needs_sudo=True,
        check_fn=check_flathub,
        badge="Flatpak",
    ),
    SetupTask(
        id="essentials_codecs",
        name="Essentials, FUSE 2 & Codecs",
        category="System Setup",
        description="Installs curl, git, jq, libfuse2 (AppImages), and multimedia codecs.",
        runner=task_install_essentials_codecs,
        needs_sudo=True,
        badge="APT",
    ),
    SetupTask(
        id="check_drivers",
        name="Hardware Drivers Check",
        category="System Setup",
        description="Scans for recommended proprietary drivers (NVIDIA, Wi-Fi); optional auto-install.",
        runner=task_check_drivers,
        needs_sudo=True,
        badge="Hardware",
    ),
    # --- KDE Plasma 6 ---
    SetupTask(
        id="install_kde_plasma",
        name="Install Minimal KDE Plasma 6",
        category="KDE Plasma 6",
        description="Installs minimal KDE Plasma 6.6+ (Wayland, optional X11, Plasma Login Manager/SDDM, Konsole/Dolphin/Kate) from distro APT repos without removing your current desktop.",
        runner=task_install_kde_plasma,
        needs_sudo=True,
        check_fn=check_kde_plasma,
        badge="Desktop • APT",
    ),
    SetupTask(
        id="apply_plasma_theme",
        name="Apply KDE Plasma 6 Theme",
        category="KDE Plasma 6",
        description="Downloads and applies the selected pre-packaged PlasmaDesign theme bundle (or stages it for your first KDE Plasma login when run from another desktop).",
        runner=task_apply_plasma_theme,
        needs_sudo=True,
        kde_only=True,
        check_fn=check_plasma_theme,
        badge="KDE Plasma 6",
    ),
    SetupTask(
        id="install_plasmadesign",
        name="PlasmaDesign",
        category="KDE Plasma 6",
        description="Installs tekzel/PlasmaDesign from latest GitHub Release .deb (falls back to git).",
        runner=task_install_plasmadesign,
        needs_sudo=True,
        kde_only=True,
        check_fn=check_plasmadesign,
        badge="KDE • .deb",
    ),
    # --- Applications ---
    SetupTask(
        id="install_floorp",
        name="Floorp Web Browser",
        category="Applications",
        description="Installs Floorp from Flathub and sets it as the default web browser.",
        runner=task_install_floorp,
        needs_sudo=True,
        check_fn=check_floorp,
        badge="Flatpak",
    ),
    SetupTask(
        id="install_fastfetch",
        name="fastfetch",
        category="Applications",
        description="Installs fastfetch via official PPA (or GitHub Release .deb fallback).",
        runner=task_install_fastfetch,
        needs_sudo=True,
        check_fn=check_fastfetch,
        badge="APT / .deb",
    ),
    SetupTask(
        id="install_superfile",
        name="Superfile (spf TUI File Browser)",
        category="Applications",
        description="Installs the modern Superfile terminal file browser from GitHub Releases into /usr/local/bin/spf.",
        runner=task_install_superfile,
        needs_sudo=True,
        check_fn=check_superfile,
        badge="TUI / Binary",
    ),
    SetupTask(
        id="install_micro",
        name="micro (Terminal Text Editor)",
        category="Applications",
        description="Installs the modern, intuitive micro terminal text editor via APT.",
        runner=task_install_micro,
        needs_sudo=True,
        check_fn=check_micro,
        badge="CLI / APT",
    ),
    SetupTask(
        id="install_eza",
        name="eza (Modern ls with Icons)",
        category="Applications",
        description="Installs eza (with Nerd Font icon support for ls/ll/la aliases in fish) via APT.",
        runner=task_install_eza,
        needs_sudo=True,
        check_fn=check_eza,
        badge="CLI / APT",
    ),
    SetupTask(
        id="install_konsole",
        name="Konsole Terminal",
        category="Applications",
        description="Installs KDE Konsole (and sets it as default terminal on Linux Mint/Cinnamon).",
        runner=task_install_konsole,
        needs_sudo=True,
        check_fn=check_konsole,
        badge="Terminal / APT",
    ),
    SetupTask(
        id="install_pcloud",
        name="pCloud Drive",
        category="Applications",
        description="Downloads latest official pCloud AppImage, verifies SHA-512, and creates app launcher.",
        runner=task_install_pcloud,
        needs_sudo=True,
        check_fn=check_pcloud,
        badge="AppImage",
    ),
    SetupTask(
        id="install_gearlever",
        name="Gear Lever (AppImage Manager)",
        category="Applications",
        description="Installs Gear Lever from Flathub to manage AppImages and updates.",
        runner=task_install_gearlever,
        needs_sudo=True,
        check_fn=check_gearlever,
        badge="Flatpak",
    ),
    SetupTask(
        id="install_artcraft",
        name="ArtCraft Launcher",
        category="Applications",
        description="Adds the official ArtCraft OCI Flatpak repo and installs ArtCraft Launcher.",
        runner=task_install_artcraft,
        needs_sudo=True,
        check_fn=check_artcraft,
        badge="Flatpak OCI",
    ),
    SetupTask(
        id="install_antigravity_app",
        name="Google Antigravity App",
        category="Applications",
        description="Configures Google's official APT repository and installs Antigravity App.",
        runner=task_install_antigravity_app,
        needs_sudo=True,
        check_fn=check_antigravity_app,
        badge="APT Repo",
    ),
    SetupTask(
        id="install_antigravity_cli",
        name="Google Antigravity CLI (agy)",
        category="Applications",
        description="Installs the standalone Google Antigravity CLI into ~/.local/bin/agy.",
        runner=task_install_antigravity_cli,
        needs_sudo=False,
        check_fn=check_antigravity_cli,
        badge="CLI",
    ),
    SetupTask(
        id="install_timeshift",
        name="Timeshift (System Restore)",
        category="Applications",
        description="Installs Timeshift system snapshot & restore utility via APT (preinstalled on Linux Mint).",
        runner=task_install_timeshift,
        needs_sudo=True,
        check_fn=check_timeshift,
        badge="APT",
    ),
    SetupTask(
        id="install_lanpulse",
        name="LanPulse Client",
        category="Applications",
        description="Installs LanPulse in client mode from tekzel.github.io/lp with SSH & RDP detection/enablement, Wake-on-LAN, and tray companion.",
        runner=task_install_lanpulse,
        needs_sudo=True,
        check_fn=check_lanpulse,
        badge="LAN • Client",
    ),
    # --- Desktop & Customization ---
    SetupTask(
        id="install_fish",
        name="Fish Shell (Default Shell)",
        category="Desktop & Customization",
        description="Installs fish shell, sets it as your default login shell, and writes ~/.config/fish/config.fish.",
        runner=task_install_fish,
        needs_sudo=True,
        check_fn=check_fish,
        badge="Shell",
    ),
    SetupTask(
        id="install_starship",
        name="Starship Prompt",
        category="Desktop & Customization",
        description="Installs Starship cross-shell prompt and hooks it into fish and bash.",
        runner=task_install_starship,
        needs_sudo=True,
        check_fn=check_starship,
        badge="Prompt",
    ),
    SetupTask(
        id="install_jetbrains_nerd_font",
        name="JetBrainsMono Nerd Font",
        category="Desktop & Customization",
        description="Downloads and installs JetBrainsMono Nerd Font (for Starship, Superfile, and terminal icons).",
        runner=task_install_jetbrains_nerd_font,
        needs_sudo=False,
        check_fn=check_jetbrains_nerd_font,
        badge="Font",
    ),
    SetupTask(
        id="install_bundled_configs",
        name="Install Bundled Configs (fish, starship, Konsole)",
        category="Desktop & Customization",
        description="Installs TekSetup's curated ~/.config (fish, starship, konsolerc) and Konsole profiles/colorschemes with backups.",
        runner=task_install_bundled_configs,
        needs_sudo=False,
        check_fn=check_bundled_configs,
        badge="Configs",
    ),
    SetupTask(
        id="configure_shell",
        name="Shell & PATH Setup (fish / bash)",
        category="Desktop & Customization",
        description="Adds ~/.local/bin to PATH, hooks Starship, and optionally displays fastfetch on terminal start.",
        runner=task_configure_shell,
        needs_sudo=False,
        check_fn=check_shell_config,
        badge="Shell",
    ),
    SetupTask(
        id="apply_dotfiles",
        name="Apply Custom Dotfiles",
        category="Desktop & Customization",
        description="Clones or copies a custom dotfiles repo/folder specified in Options below.",
        runner=task_apply_dotfiles,
        needs_sudo=False,
        badge="Optional",
    ),
]

TASK_BY_ID: dict[str, SetupTask] = {t.id: t for t in TASKS}

PRESETS: dict[str, dict[str, Any]] = {
    "kde_neon": {
        "label": "KDE Neon (Full Setup)",
        "description": "Everything for a fresh KDE Neon install including PlasmaDesign, theme bundle, Timeshift, Fish, Starship, micro, eza & Superfile.",
        "tasks": [
            "remove_firefox",
            "update_system",
            "enable_flathub",
            "essentials_codecs",
            "install_floorp",
            "install_fastfetch",
            "install_superfile",
            "install_micro",
            "install_eza",
            "install_pcloud",
            "install_gearlever",
            "install_artcraft",
            "install_antigravity_app",
            "install_antigravity_cli",
            "install_timeshift",
            "install_lanpulse",
            "install_plasmadesign",
            "install_fish",
            "install_starship",
            "install_jetbrains_nerd_font",
            "install_bundled_configs",
            "configure_shell",
            "apply_plasma_theme",
        ],
    },
    "linux_mint": {
        "label": "Linux Mint (Full Setup)",
        "description": "Everything for a fresh Linux Mint install including Konsole, micro, eza, Fish, Starship & bundled configs.",
        "tasks": [
            "remove_firefox",
            "update_system",
            "enable_flathub",
            "essentials_codecs",
            "install_floorp",
            "install_fastfetch",
            "install_superfile",
            "install_micro",
            "install_eza",
            "install_konsole",
            "install_pcloud",
            "install_gearlever",
            "install_artcraft",
            "install_antigravity_app",
            "install_antigravity_cli",
            "install_timeshift",
            "install_lanpulse",
            "install_fish",
            "install_starship",
            "install_jetbrains_nerd_font",
            "install_bundled_configs",
            "configure_shell",
        ],
    },
    "apps_only": {
        "label": "Core Apps Only",
        "description": "Swap Firefox -> Floorp and install fastfetch, Superfile, micro, eza, pCloud, ArtCraft, Timeshift, and Antigravity.",
        "tasks": [
            "enable_flathub",
            "remove_firefox",
            "install_floorp",
            "install_fastfetch",
            "install_superfile",
            "install_micro",
            "install_eza",
            "install_pcloud",
            "install_artcraft",
            "install_antigravity_app",
            "install_antigravity_cli",
            "install_timeshift",
            "install_lanpulse",
        ],
    },
    "minimal": {
        "label": "Minimal Essentials",
        "description": "System update, Flathub, codecs, fastfetch, Superfile, micro, eza, Fish, Starship, and Floorp.",
        "tasks": [
            "update_system",
            "enable_flathub",
            "essentials_codecs",
            "install_floorp",
            "install_fastfetch",
            "install_superfile",
            "install_micro",
            "install_eza",
            "install_fish",
            "install_starship",
            "install_jetbrains_nerd_font",
        ],
    },
}


def get_preset_tasks(preset_id: str, sysinfo: SystemInfo) -> list[str]:
    if preset_id == "auto":
        preset_id = sysinfo.recommended_preset
    preset = PRESETS.get(preset_id, PRESETS["minimal"])
    tasks = list(preset["tasks"])

    # Pre-select minimal KDE Plasma 6.6+ on supported non-KDE distros
    if (
        preset_id in ("linux_mint", "minimal")
        and not sysinfo.has_plasma6
        and sysinfo.plasma_apt is not None
        and sysinfo.plasma_apt.supported
        and "install_kde_plasma" not in tasks
    ):
        if "essentials_codecs" in tasks:
            insert_at = tasks.index("essentials_codecs") + 1
        elif "update_system" in tasks:
            insert_at = tasks.index("update_system") + 1
        else:
            insert_at = 0
        tasks.insert(insert_at, "install_kde_plasma")
        # Minimal KDE Plasma 6 already installs Konsole
        if "install_konsole" in tasks:
            tasks.remove("install_konsole")

    return tasks
