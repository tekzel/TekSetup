"""Detect Linux distribution, desktop environment, architecture, and tooling."""

from __future__ import annotations

from dataclasses import dataclass, field
import os
import platform
import re
import shutil
import subprocess
from typing import Callable, Optional

MIN_PLASMA_VERSION: tuple[int, int, int] = (6, 6, 0)

PLASMA_SESSION_DIRS: tuple[str, ...] = (
    "/usr/share/wayland-sessions",
    "/usr/share/xsessions",
)

PLASMA_PROBE_PACKAGES: list[str] = [
    "plasma-desktop",
    "plasma-login-manager",
    "plasmalogin",
    "sddm",
    "sddm-theme-breeze",
    "sddm-theme-debian-breeze",
    "kde-config-sddm",
    "plasma-session-x11",
    "kwin-x11",
]

_VERSION_NUM_RE = re.compile(r"^(\d+)\.(\d+)(?:\.(\d+))?")


@dataclass
class PlasmaAptInfo:
    """Result of probing APT repositories for native KDE Plasma 6.6+ availability."""

    supported: bool = False
    candidate_raw: str = ""
    candidate_version: tuple[int, int, int] | tuple[()] = ()
    reason: str = ""
    plasmalogin_pkg: str = ""
    has_sddm: bool = False
    sddm_theme_pkg: str = ""
    has_kde_config_sddm: bool = False
    login_manager_pkg: str = ""
    login_manager_label: str = ""
    has_x11_session: bool = False
    x11_packages: tuple[str, ...] = ()

    @property
    def major_minor(self) -> str:
        if len(self.candidate_version) >= 2:
            return f"{self.candidate_version[0]}.{self.candidate_version[1]}"
        return ""

    @property
    def version_str(self) -> str:
        if len(self.candidate_version) >= 3:
            return (
                f"{self.candidate_version[0]}."
                f"{self.candidate_version[1]}."
                f"{self.candidate_version[2]}"
            )
        return self.major_minor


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
    is_running_kde: bool = False
    installed_plasma_version: str = ""
    plasma_apt: Optional[PlasmaAptInfo] = None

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
        return self.is_running_kde or "kde" in de or "plasma" in de or self.has_plasma6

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


def parse_apt_version(raw: Optional[str]) -> Optional[tuple[int, int, int]]:
    """Parse an APT/Debian version string (e.g. '4:6.6.4-0ubuntu1') into (major, minor, patch)."""
    if not raw:
        return None
    cleaned = raw.strip()
    if not cleaned or cleaned.lower() == "(none)":
        return None
    if ":" in cleaned:
        _, cleaned = cleaned.split(":", 1)
    match = _VERSION_NUM_RE.match(cleaned.strip())
    if not match:
        return None
    major = int(match.group(1))
    minor = int(match.group(2))
    patch = int(match.group(3)) if match.group(3) is not None else 0
    return (major, minor, patch)


def parse_apt_policy_output(output: str) -> dict[str, Optional[str]]:
    """Parse single- or multi-package `apt-cache policy` output into {pkg: candidate_or_none}."""
    candidates: dict[str, Optional[str]] = {}
    current_pkg: Optional[str] = None
    for raw_line in output.splitlines():
        if not raw_line.strip():
            continue
        if not raw_line[0].isspace():
            stripped = raw_line.strip()
            if stripped.startswith(("N:", "W:", "E:")):
                current_pkg = None
                continue
            if stripped.endswith(":"):
                current_pkg = stripped[:-1].strip()
                candidates.setdefault(current_pkg, None)
            else:
                current_pkg = None
        elif current_pkg is not None:
            stripped = raw_line.strip()
            if stripped.startswith("Candidate:"):
                val = stripped.split(":", 1)[1].strip()
                candidates[current_pkg] = None if (not val or val.lower() == "(none)") else val
    return candidates


def apt_cache_candidates(packages: list[str], timeout: int = 8) -> dict[str, Optional[str]]:
    """Batch-probe APT candidate versions for the given package names."""
    unique_pkgs = list(dict.fromkeys(packages))
    result: dict[str, Optional[str]] = {pkg: None for pkg in unique_pkgs}
    if not unique_pkgs or not shutil.which("apt-cache"):
        return result

    env = os.environ.copy()
    env["LC_ALL"] = "C"
    try:
        proc = subprocess.run(
            ["apt-cache", "policy", *unique_pkgs],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
            env=env,
        )
        parsed = parse_apt_policy_output(proc.stdout)
        for pkg in unique_pkgs:
            if pkg in parsed:
                result[pkg] = parsed[pkg]
    except Exception:
        pass
    return result


def probe_plasma_apt_availability(
    sysinfo: Optional[SystemInfo] = None,
    *,
    candidates_fn: Optional[Callable[[list[str]], dict[str, Optional[str]]]] = None,
) -> PlasmaAptInfo:
    """Probe APT repositories for native KDE Plasma 6.6+, login managers, and X11 session packages."""
    if sysinfo is not None and not (sysinfo.has_apt and sysinfo.is_debian_based):
        return PlasmaAptInfo(supported=False, reason="APT required")
    if sysinfo is None and candidates_fn is None and not shutil.which("apt-cache"):
        return PlasmaAptInfo(supported=False, reason="APT required")

    probe = candidates_fn or apt_cache_candidates
    candidates = probe(list(PLASMA_PROBE_PACKAGES))

    cand_raw = candidates.get("plasma-desktop") or ""
    cand_ver = parse_apt_version(cand_raw)
    if cand_ver is None:
        return PlasmaAptInfo(
            supported=False,
            candidate_raw=cand_raw,
            reason="plasma-desktop not available in APT",
        )

    if cand_ver < MIN_PLASMA_VERSION:
        return PlasmaAptInfo(
            supported=False,
            candidate_raw=cand_raw,
            candidate_version=cand_ver,
            reason=f"Repo has Plasma {cand_ver[0]}.{cand_ver[1]}; requires 6.6+",
        )

    plasmalogin_pkg = ""
    if candidates.get("plasma-login-manager"):
        plasmalogin_pkg = "plasma-login-manager"
    elif candidates.get("plasmalogin"):
        plasmalogin_pkg = "plasmalogin"

    has_sddm = bool(candidates.get("sddm"))
    sddm_theme_pkg = ""
    if candidates.get("sddm-theme-breeze"):
        sddm_theme_pkg = "sddm-theme-breeze"
    elif candidates.get("sddm-theme-debian-breeze"):
        sddm_theme_pkg = "sddm-theme-debian-breeze"
    has_kde_config_sddm = bool(candidates.get("kde-config-sddm"))

    if plasmalogin_pkg:
        login_manager_pkg = plasmalogin_pkg
        login_manager_label = "Plasma Login Manager"
    elif has_sddm:
        login_manager_pkg = "sddm"
        login_manager_label = "SDDM"
    else:
        login_manager_pkg = ""
        login_manager_label = ""

    # Require BOTH plasma-session-x11 and kwin-x11 so lingering kwin-x11 on Plasma 6.8+ is skipped
    has_x11 = bool(candidates.get("plasma-session-x11")) and bool(candidates.get("kwin-x11"))
    x11_pkgs = ("plasma-session-x11", "kwin-x11") if has_x11 else ()

    return PlasmaAptInfo(
        supported=True,
        candidate_raw=cand_raw,
        candidate_version=cand_ver,
        reason="",
        plasmalogin_pkg=plasmalogin_pkg,
        has_sddm=has_sddm,
        sddm_theme_pkg=sddm_theme_pkg,
        has_kde_config_sddm=has_kde_config_sddm,
        login_manager_pkg=login_manager_pkg,
        login_manager_label=login_manager_label,
        has_x11_session=has_x11,
        x11_packages=x11_pkgs,
    )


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


def find_plasma_session_files(
    session_dirs: tuple[str, ...] = PLASMA_SESSION_DIRS,
) -> list[str]:
    """Return installed Plasma desktop session .desktop files visible to display managers."""
    found: list[str] = []
    for session_dir in session_dirs:
        if not os.path.isdir(session_dir):
            continue
        try:
            entries = sorted(os.listdir(session_dir))
        except OSError:
            continue
        for fname in entries:
            lower = fname.lower()
            if (
                lower.startswith("plasma")
                and lower.endswith(".desktop")
                and not lower.startswith("plasma-mobile")
            ):
                found.append(os.path.join(session_dir, fname))
    return found


def _detect_plasma6() -> tuple[bool, str]:
    """Detect whether KDE Plasma 6 desktop + a login session file are installed on disk."""
    detected_version = ""

    if shutil.which("plasmashell"):
        try:
            out = subprocess.check_output(
                ["plasmashell", "--version"], stderr=subprocess.DEVNULL, text=True, timeout=3
            ).strip()
            parts = out.split()
            ver = parse_apt_version(parts[-1] if parts else "")
            if ver is not None and ver[0] >= 6:
                detected_version = f"{ver[0]}.{ver[1]}.{ver[2]}"
        except Exception:
            pass

    if not detected_version and shutil.which("dpkg-query"):
        try:
            res = subprocess.run(
                ["dpkg-query", "-W", "-f=${Status}\t${Version}", "plasma-desktop"],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=5,
            )
            if res.returncode == 0 and "\t" in res.stdout:
                status, raw_ver = res.stdout.strip().split("\t", 1)
                if "install ok installed" in status:
                    ver = parse_apt_version(raw_ver)
                    if ver is not None and ver[0] >= 6:
                        detected_version = f"{ver[0]}.{ver[1]}.{ver[2]}"
        except Exception:
            pass

    if not detected_version:
        return False, ""

    if not find_plasma_session_files():
        return False, ""

    return True, detected_version


def detect_system() -> SystemInfo:
    osr = _parse_os_release()
    distro_id = osr.get("ID", "unknown").lower()
    id_like = [part.lower() for part in osr.get("ID_LIKE", "").split() if part.strip()]
    desktop_raw = (
        os.environ.get("XDG_CURRENT_DESKTOP")
        or os.environ.get("DESKTOP_SESSION")
        or "unknown"
    )
    has_plasma6, installed_plasma_version = _detect_plasma6()
    upper_de = desktop_raw.upper()
    is_running_kde = "KDE" in upper_de or "PLASMA" in upper_de

    # Normalize common desktop strings while keeping non-KDE sessions distinct from on-disk Plasma
    if is_running_kde or (desktop_raw == "unknown" and has_plasma6):
        desktop_env = "KDE Plasma 6" if has_plasma6 else "KDE Plasma"
    elif "X-CINNAMON" in upper_de or "CINNAMON" in upper_de:
        desktop_env = "Cinnamon"
    elif "MATE" in upper_de:
        desktop_env = "MATE"
    elif "XFCE" in upper_de:
        desktop_env = "XFCE"
    elif "GNOME" in upper_de:
        desktop_env = "GNOME"
    else:
        desktop_env = desktop_raw

    info = SystemInfo(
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
        is_running_kde=is_running_kde,
        installed_plasma_version=installed_plasma_version,
    )
    info.plasma_apt = probe_plasma_apt_availability(info)
    return info
