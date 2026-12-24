"""Detect Linux distribution, desktop environment, architecture, and tooling."""

from __future__ import annotations

from dataclasses import dataclass, field
import os
import platform
import shutil
import subprocess


@dataclass
class SystemInfo:
    distro_id: str = "unknown"
    distro_name: str = "Linux"
    distro_version: str = ""
    distro_pretty: str = "Linux"
    ubuntu_codename: str = ""
    id_like: list[str] = field(default_factory=list)
    desktop_env: str = "unknown"
    session_type: str = "unknown"
    arch: str = "x86_64"
    has_apt: bool = False
    has_pkcon: bool = False
    has_flatpak: bool = False
    has_snap: bool = False
    has_plasma6: bool = False

    @property
    def is_neon(self) -> bool:
        return self.distro_id == "neon"

    @property
    def is_mint(self) -> bool:
        return self.distro_id == "linuxmint"

    @property
    def is_debian_based(self) -> bool:
        return (
            self.distro_id in ("ubuntu", "debian", "neon", "linuxmint", "pop")
            or "debian" in self.id_like
            or "ubuntu" in self.id_like
        )

    @property
    def is_kde(self) -> bool:
        de = self.desktop_env.lower()
        return "kde" in de or "plasma" in de or self.has_plasma6

    @property
    def recommended_preset(self) -> str:
        if self.is_neon or self.is_kde:
            return "kde_neon"
        if self.is_mint:
            return "linux_mint"
        return "minimal"

    @property
    def deb_arch(self) -> str:
        mapping = {
            "x86_64": "amd64",
            "amd64": "amd64",
            "aarch64": "arm64",
            "arm64": "arm64",
        }
        return mapping.get(self.arch.lower(), self.arch.lower())

    @property
    def summary_line(self) -> str:
        parts = [self.distro_pretty]
        if self.desktop_env and self.desktop_env != "unknown":
            parts.append(self.desktop_env)
        if self.session_type and self.session_type != "unknown":
            parts.append(self.session_type.capitalize())
        parts.append(self.arch)
        return " • ".join(parts)


def _parse_os_release(path: str = "/etc/os-release") -> dict[str, str]:
    data: dict[str, str] = {}
    if not os.path.isfile(path):
        return data
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            val = val.strip().strip('"').strip("'")
            data[key.strip()] = val
    return data


def _detect_plasma6() -> bool:
    for tool in ("kwriteconfig6", "plasmashell", "plasma-apply-colorscheme"):
        if shutil.which(tool):
            if tool == "kwriteconfig6":
                return True
            try:
                out = subprocess.check_output(
                    [tool, "--version"], stderr=subprocess.DEVNULL, text=True, timeout=3
                )
                if " 6." in out:
                    return True
            except Exception:
                pass
    return False


def detect_system() -> SystemInfo:
    osr = _parse_os_release()
    distro_id = osr.get("ID", "unknown").lower()
    id_like = [part.lower() for part in osr.get("ID_LIKE", "").split() if part.strip()]
    desktop_raw = (
        os.environ.get("XDG_CURRENT_DESKTOP")
        or os.environ.get("DESKTOP_SESSION")
        or "unknown"
    )
    has_plasma6 = _detect_plasma6()
    # Normalize common desktop strings
    if "KDE" in desktop_raw.upper() or (desktop_raw == "unknown" and has_plasma6):
        desktop_env = "KDE Plasma 6" if has_plasma6 else "KDE Plasma"
    elif "X-CINNAMON" in desktop_raw.upper() or "CINNAMON" in desktop_raw.upper():
        desktop_env = "Cinnamon"
    elif "MATE" in desktop_raw.upper():
        desktop_env = "MATE"
    elif "XFCE" in desktop_raw.upper():
        desktop_env = "XFCE"
    elif "GNOME" in desktop_raw.upper():
        desktop_env = "GNOME"
    else:
        desktop_env = desktop_raw

    return SystemInfo(
        distro_id=distro_id,
        distro_name=osr.get("NAME", "Linux"),
        distro_version=osr.get("VERSION_ID", ""),
        distro_pretty=osr.get("PRETTY_NAME", osr.get("NAME", "Linux")),
        ubuntu_codename=osr.get("UBUNTU_CODENAME", osr.get("VERSION_CODENAME", "")),
        id_like=id_like,
        desktop_env=desktop_env,
        session_type=os.environ.get("XDG_SESSION_TYPE", "unknown"),
        arch=platform.machine(),
        has_apt=bool(shutil.which("apt-get")),
        has_pkcon=bool(shutil.which("pkcon")),
        has_flatpak=bool(shutil.which("flatpak")),
        has_snap=bool(shutil.which("snap")),
        has_plasma6=has_plasma6,
    )
