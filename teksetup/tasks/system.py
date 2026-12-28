"""System-level setup tasks (updates, Flathub, codecs, drivers)."""

from __future__ import annotations

import re
import shutil
from typing import Any

from ..runner import CommandRunner
from ..system_info import SystemInfo


def check_flathub(sysinfo: SystemInfo) -> tuple[bool, str]:
    if not shutil.which("flatpak"):
        return False, "Flatpak not installed"
    import subprocess

    try:
        out = subprocess.check_output(
            ["flatpak", "remotes", "--columns=name"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        )
        if "flathub" in [line.strip().lower() for line in out.splitlines()]:
            return True, "Enabled"
    except Exception:
        pass
    return False, "Not configured"


def task_update_system(
    runner: CommandRunner, sysinfo: SystemInfo, options: dict[str, Any]
) -> None:
    if sysinfo.is_neon and sysinfo.has_pkcon:
        runner.log("Detected KDE Neon — using pkcon (PackageKit) for safe Plasma updates.")
        runner.run(["pkcon", "refresh"], check=False)
        runner.run(["pkcon", "update", "-y"])
    elif sysinfo.is_neon and sysinfo.has_apt:
        runner.log("Detected KDE Neon — using apt-get full-upgrade for Plasma updates.")
        runner.run(["apt-get", "update"], sudo=True)
        runner.run(["apt-get", "full-upgrade", "-y"], sudo=True)
    elif sysinfo.has_apt:
        runner.run(["apt-get", "update"], sudo=True)
        runner.run(["apt-get", "upgrade", "-y"], sudo=True)
    else:
        raise RuntimeError("No supported system package manager (apt/pkcon) found.")


def task_enable_flathub(
    runner: CommandRunner, sysinfo: SystemInfo, options: dict[str, Any]
) -> None:
    if not shutil.which("flatpak"):
        pkgs = ["flatpak"]
        if sysinfo.is_kde:
            pkgs.append("plasma-discover-backend-flatpak")
        runner.run(["apt-get", "update"], sudo=True)
        runner.run(["apt-get", "install", "-y", *pkgs], sudo=True)

    runner.run(
        [
            "flatpak",
            "remote-add",
            "--if-not-exists",
            "flathub",
            "https://dl.flathub.org/repo/flathub.flatpakrepo",
        ],
        sudo=True,
    )
    runner.log("Flathub repository is enabled.")


def ensure_libfuse2(runner: CommandRunner) -> None:
    """Install libfuse2t64 (Ubuntu 24.04+) or fallback to libfuse2 (older releases)."""
    rc, _ = runner.capture(["dpkg", "-s", "libfuse2t64"])
    if rc == 0:
        return
    rc2, _ = runner.capture(["dpkg", "-s", "libfuse2"])
    if rc2 == 0:
        return

    runner.log("Installing FUSE 2 runtime for AppImage support...")
    runner.run(["apt-get", "update"], sudo=True)
    # Try Ubuntu 24.04 name first, fall back to libfuse2
    rc_try = runner.run(["apt-get", "install", "-y", "libfuse2t64"], sudo=True, check=False)
    if rc_try != 0:
        runner.run(["apt-get", "install", "-y", "libfuse2"], sudo=True)


def task_install_essentials_codecs(
    runner: CommandRunner, sysinfo: SystemInfo, options: dict[str, Any]
) -> None:
    base_pkgs = [
        "curl",
        "wget",
        "git",
        "jq",
        "ca-certificates",
        "gnupg",
        "unzip",
        "apt-transport-https",
    ]
    runner.run(["apt-get", "update"], sudo=True)
    runner.run(["apt-get", "install", "-y", *base_pkgs], sudo=True)

    ensure_libfuse2(runner)

    if sysinfo.is_mint:
        runner.log("Detected Linux Mint — installing mint-meta-codecs...")
        runner.run(["apt-get", "install", "-y", "mint-meta-codecs"], sudo=True, check=False)
    else:
        runner.log("Installing GStreamer & FFmpeg multimedia codecs (non-interactive)...")
        codec_pkgs = [
            "gstreamer1.0-plugins-good",
            "gstreamer1.0-plugins-bad",
            "gstreamer1.0-plugins-ugly",
            "gstreamer1.0-libav",
            "libavcodec-extra",
        ]
        runner.run(["apt-get", "install", "-y", *codec_pkgs], sudo=True, check=False)


def _detect_ubuntu_drivers_install_cmd(runner: CommandRunner) -> str:
    """Return 'install' (Ubuntu 24.04/26.04/Mint 27) or legacy 'autoinstall' fallback."""
    if runner.dry_run:
        return "install"
    _, out = runner.capture(["ubuntu-drivers", "--help"])
    if re.search(r"^\s+install\b", out, re.MULTILINE):
        return "install"
    if re.search(r"^\s+autoinstall\b", out, re.MULTILINE):
        return "autoinstall"
    return "install"


def task_check_drivers(
    runner: CommandRunner, sysinfo: SystemInfo, options: dict[str, Any]
) -> None:
    auto_install = bool(options.get("auto_install_drivers", False))

    if not shutil.which("ubuntu-drivers"):
        runner.log("Installing ubuntu-drivers-common to scan hardware drivers...")
        runner.run(["apt-get", "update"], sudo=True)
        runner.run(["apt-get", "install", "-y", "ubuntu-drivers-common"], sudo=True, check=False)

    if not shutil.which("ubuntu-drivers"):
        runner.log("ubuntu-drivers is unavailable on this distro; skipping hardware driver check.")
        return

    runner.log("Scanning hardware for recommended proprietary drivers...")
    runner.run(["ubuntu-drivers", "devices"], check=False)

    if auto_install:
        install_cmd = _detect_ubuntu_drivers_install_cmd(runner)
        runner.log(f"Installing recommended hardware drivers (ubuntu-drivers {install_cmd})...")
        runner.run(["ubuntu-drivers", install_cmd], sudo=True)
        runner.log("Driver installation finished. A reboot is recommended once setup completes.")
    else:
        runner.log(
            "Tip: Enable 'Auto-install recommended drivers' in Options (or run "
            "'sudo ubuntu-drivers install') to install any listed drivers."
        )
