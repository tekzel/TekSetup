"""Minimal KDE Plasma 6.6+ installation task and non-interactive display manager switch."""

from __future__ import annotations

from dataclasses import dataclass, field
import shutil
import subprocess
from typing import Any, Callable, Optional

from ..runner import CommandRunner
from ..system_info import (
    MIN_PLASMA_VERSION,
    PlasmaAptInfo,
    SystemInfo,
    apt_cache_candidates,
    find_plasma_session_files,
    parse_apt_version,
    probe_plasma_apt_availability,
)
from .apps import _dpkg_installed

CORE_WAYLAND_PACKAGES: list[str] = [
    "plasma-desktop",
    "plasma-workspace",
    "kwin-wayland",
    "xwayland",
]

X11_SESSION_PACKAGES: list[str] = [
    "plasma-session-x11",
    "kwin-x11",
]

INTEGRATION_PACKAGES: list[str] = [
    "systemsettings",
    "plasma-nm",
    "plasma-pa",
    "kscreen",
    "powerdevil",
    "polkit-kde-agent-1",
    "xdg-desktop-portal-kde",
    "kio-extras",
    "udisks2",
    "upower",
]

UTILITY_PACKAGES: list[str] = [
    "konsole",
    "dolphin",
    "kate",
]

VALID_DM_MODES = ("auto", "plasmalogin", "sddm", "keep")

CONFLICTING_DM_UNITS: list[str] = [
    "lightdm.service",
    "gdm3.service",
    "gdm.service",
    "sddm.service",
    "plasmalogin.service",
]

DM_BINARY_PATHS: dict[str, str] = {
    "plasmalogin.service": "/usr/bin/plasmalogin",
    "sddm.service": "/usr/bin/sddm",
}

SDDM_HIDPI_CONF_PATH = "/etc/sddm.conf.d/hidpi.conf"
SDDM_HIDPI_CONF_CONTENT = (
    "[General]\n"
    "GreeterEnvironment=QT_SCREEN_SCALE_FACTORS=2,QT_FONT_DPI=96\n"
    "\n"
    "[Wayland]\n"
    "EnableHiDPI=true\n"
    "\n"
    "[X11]\n"
    "EnableHiDPI=true\n"
)


@dataclass(frozen=True)
class KDEInstallPlan:
    plasma_version: str
    packages: list[str]
    target_dm_unit: str = ""
    target_dm_name: str = ""
    target_dm_label: str = "Keep existing"
    include_x11_applied: bool = False
    skipped_optional: list[str] = field(default_factory=list)


def _installed_plasma_desktop_version() -> Optional[tuple[int, int, int]]:
    if not shutil.which("dpkg-query"):
        return None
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
                return parse_apt_version(raw_ver)
    except Exception:
        pass
    return None


def _format_major_minor(version_str: str) -> str:
    parsed = parse_apt_version(version_str)
    if parsed is not None:
        return f"{parsed[0]}.{parsed[1]}"
    return version_str.strip() or "6"


def check_kde_plasma(
    sysinfo: SystemInfo,
    *,
    installed_pkg_version_fn: Optional[Callable[[], Optional[tuple[int, int, int]]]] = None,
    session_files_fn: Optional[Callable[[], list[str]]] = None,
) -> tuple[bool, str]:
    """Return installed / availability status for the minimal KDE Plasma 6.6+ task."""
    if sysinfo.has_plasma6:
        ver_label = _format_major_minor(sysinfo.installed_plasma_version)
        return True, f"Installed (Plasma {ver_label})"

    pkg_ver = (installed_pkg_version_fn or _installed_plasma_desktop_version)()
    if pkg_ver is not None and pkg_ver[0] >= 6:
        sessions = (session_files_fn or find_plasma_session_files)()
        if sessions:
            return True, f"Installed (Plasma {pkg_ver[0]}.{pkg_ver[1]})"

    if not (sysinfo.has_apt and sysinfo.is_debian_based):
        return False, "Unsupported (APT required)"

    apt_info = sysinfo.plasma_apt if sysinfo.plasma_apt is not None else probe_plasma_apt_availability(sysinfo)
    if not apt_info.supported:
        if apt_info.candidate_version:
            return False, f"Unavailable (repo has Plasma {apt_info.major_minor}; requires 6.6+)"
        return False, f"Unavailable ({apt_info.reason or 'requires Plasma 6.6+'})"

    dm_label = apt_info.login_manager_label or "No DM"
    return False, f"Available (Plasma {apt_info.major_minor} • {dm_label})"


def _add_unique(dest: list[str], items: list[str]) -> None:
    seen = set(dest)
    for item in items:
        if item and item not in seen:
            dest.append(item)
            seen.add(item)


def resolve_kde_install_plan(
    sysinfo: SystemInfo,
    options: dict[str, Any],
    *,
    candidates_fn: Optional[Callable[[list[str]], dict[str, Optional[str]]]] = None,
    dpkg_installed_fn: Optional[Callable[[str], bool]] = None,
) -> KDEInstallPlan:
    """Resolve the minimal KDE Plasma 6.6+ APT package list and display manager target."""
    if not (sysinfo.has_apt and sysinfo.is_debian_based):
        raise RuntimeError(
            "Minimal KDE Plasma 6.6+ installation requires an APT-based Debian/Ubuntu/Linux Mint system."
        )

    apt_info: PlasmaAptInfo = (
        sysinfo.plasma_apt
        if sysinfo.plasma_apt is not None
        else probe_plasma_apt_availability(sysinfo, candidates_fn=candidates_fn)
    )
    if not apt_info.supported:
        raise RuntimeError(
            f"Native KDE Plasma 6.6+ is not available in this distro's APT repositories "
            f"({apt_info.reason or 'unsupported'})."
        )

    dm_mode = (options.get("kde_display_manager") or "auto").strip().lower()
    if dm_mode not in VALID_DM_MODES:
        raise RuntimeError(
            f"Invalid kde_display_manager '{dm_mode}'. Expected one of: {', '.join(VALID_DM_MODES)}."
        )
    include_x11 = bool(options.get("kde_include_x11", True))

    probe = candidates_fn or apt_cache_candidates
    is_pkg_installed = dpkg_installed_fn or _dpkg_installed

    optional_probe_list = [
        "plasma-session-wayland",
        "plasma-workspace-wayland",
        *INTEGRATION_PACKAGES,
        *UTILITY_PACKAGES,
        "xserver-xorg",
    ]
    optional_candidates = probe(optional_probe_list)

    packages: list[str] = []
    skipped_optional: list[str] = []

    # 1. Core Wayland Plasma 6 shell (+ Wayland session package when provided separately)
    _add_unique(packages, CORE_WAYLAND_PACKAGES)
    for wayland_session_pkg in ("plasma-session-wayland", "plasma-workspace-wayland"):
        cand = optional_candidates.get(wayland_session_pkg)
        cand_ver = parse_apt_version(cand)
        if cand_ver is not None and cand_ver >= MIN_PLASMA_VERSION:
            _add_unique(packages, [wayland_session_pkg])
            break

    # 2. Conditional X11 session (Plasma 6.6-6.7; absent on 6.8+)
    include_x11_applied = False
    if include_x11 and apt_info.has_x11_session:
        _add_unique(packages, list(apt_info.x11_packages or X11_SESSION_PACKAGES))
        include_x11_applied = True
        if not is_pkg_installed("xserver-xorg") and not is_pkg_installed("xserver-xorg-core"):
            if optional_candidates.get("xserver-xorg"):
                _add_unique(packages, ["xserver-xorg"])

    # 3. Display / Login manager
    target_dm_unit = ""
    target_dm_name = ""
    target_dm_label = "Keep existing"

    def _select_sddm() -> None:
        nonlocal target_dm_unit, target_dm_name, target_dm_label
        if not apt_info.has_sddm:
            raise RuntimeError("SDDM is not available in this distro's APT repositories.")
        dm_pkgs = ["sddm"]
        if apt_info.sddm_theme_pkg:
            dm_pkgs.append(apt_info.sddm_theme_pkg)
        if apt_info.has_kde_config_sddm:
            dm_pkgs.append("kde-config-sddm")
        _add_unique(packages, dm_pkgs)
        target_dm_unit = "sddm.service"
        target_dm_name = "sddm"
        target_dm_label = "SDDM"

    def _select_plasmalogin() -> None:
        nonlocal target_dm_unit, target_dm_name, target_dm_label
        if not apt_info.plasmalogin_pkg:
            raise RuntimeError(
                "Plasma Login Manager (plasma-login-manager / plasmalogin) is not available "
                "in this distro's APT repositories. Choose 'auto', 'sddm', or 'keep'."
            )
        _add_unique(packages, [apt_info.plasmalogin_pkg])
        target_dm_unit = "plasmalogin.service"
        target_dm_name = "plasmalogin"
        target_dm_label = "Plasma Login Manager"

    if dm_mode == "auto":
        if apt_info.plasmalogin_pkg:
            _select_plasmalogin()
        elif apt_info.has_sddm:
            _select_sddm()
        else:
            raise RuntimeError(
                "Neither Plasma Login Manager nor SDDM was found in APT repositories. "
                "Re-run with --kde-dm keep to preserve your current display manager."
            )
    elif dm_mode == "plasmalogin":
        _select_plasmalogin()
    elif dm_mode == "sddm":
        _select_sddm()
    elif dm_mode == "keep":
        pass

    # 4. Essential Plasma desktop integration modules (filtered by APT availability)
    for pkg in INTEGRATION_PACKAGES:
        if optional_candidates.get(pkg):
            _add_unique(packages, [pkg])
        else:
            skipped_optional.append(pkg)

    # 5. Curated basic KDE utilities only
    for pkg in UTILITY_PACKAGES:
        if optional_candidates.get(pkg):
            _add_unique(packages, [pkg])
        else:
            skipped_optional.append(pkg)

    return KDEInstallPlan(
        plasma_version=apt_info.major_minor or apt_info.version_str,
        packages=packages,
        target_dm_unit=target_dm_unit,
        target_dm_name=target_dm_name,
        target_dm_label=target_dm_label,
        include_x11_applied=include_x11_applied,
        skipped_optional=skipped_optional,
    )


def _preseed_sddm_debconf(runner: CommandRunner) -> None:
    if runner.dry_run or shutil.which("debconf-set-selections"):
        runner.run(
            "printf 'sddm shared/default-x-display-manager select sddm\\n' | debconf-set-selections",
            sudo=True,
            shell=True,
            check=False,
        )


def _switch_display_manager(runner: CommandRunner, plan: KDEInstallPlan) -> None:
    """Switch active display manager non-interactively without removing existing DMs/DEs."""
    if not plan.target_dm_unit:
        runner.log("Keeping existing display manager unchanged (kde_display_manager=keep).")
        return

    runner.log(f"Configuring display manager: {plan.target_dm_label} ({plan.target_dm_unit})...")

    if plan.target_dm_name == "sddm":
        _preseed_sddm_debconf(runner)

    for unit in CONFLICTING_DM_UNITS:
        if unit == plan.target_dm_unit:
            continue
        rc, out = runner.capture(["systemctl", "is-enabled", unit])
        if rc == 0 or out.strip().startswith("enabled"):
            runner.log(f"Disabling conflicting display manager unit: {unit}")
            runner.run(["systemctl", "disable", unit], sudo=True, check=False)

    runner.run(["systemctl", "enable", "--force", plan.target_dm_unit], sudo=True, check=False)

    # Ensure display-manager.service symlink points to the target unit even if the distro's
    # service file (e.g. Ubuntu/Debian sddm.service) omits an [Install] Alias section.
    unit = plan.target_dm_unit
    runner.run(
        f"if [ -f /usr/lib/systemd/system/{unit} ]; then "
        f"ln -sfn /usr/lib/systemd/system/{unit} /etc/systemd/system/display-manager.service; "
        f"elif [ -f /lib/systemd/system/{unit} ]; then "
        f"ln -sfn /lib/systemd/system/{unit} /etc/systemd/system/display-manager.service; "
        "fi && systemctl daemon-reload || true",
        sudo=True,
        shell=True,
        check=False,
    )

    dm_bin = DM_BINARY_PATHS.get(plan.target_dm_unit)
    if dm_bin:
        runner.run(
            f"mkdir -p /etc/X11 && printf '%s\\n' '{dm_bin}' > /etc/X11/default-display-manager",
            sudo=True,
            shell=True,
        )


def _configure_sddm_hidpi(runner: CommandRunner) -> None:
    """Write /etc/sddm.conf.d/hidpi.conf to configure SDDM for 2x HiDPI scaling before login."""
    runner.log(f"Configuring SDDM 2x HiDPI scaling ({SDDM_HIDPI_CONF_PATH})...")
    runner.run(
        f"mkdir -p /etc/sddm.conf.d && cat > {SDDM_HIDPI_CONF_PATH} <<'EOF'\n"
        f"{SDDM_HIDPI_CONF_CONTENT}"
        f"EOF\n"
        f"chmod 644 {SDDM_HIDPI_CONF_PATH}",
        sudo=True,
        shell=True,
    )


def task_install_kde_plasma(
    runner: CommandRunner, sysinfo: SystemInfo, options: dict[str, Any]
) -> None:
    """Install a minimal KDE Plasma 6.6+ desktop from distro APT repositories."""
    if sysinfo.has_plasma6:
        ver_label = _format_major_minor(sysinfo.installed_plasma_version)
        if runner.dry_run:
            runner.log(
                f"Note: KDE Plasma {ver_label} is already installed; previewing minimal install plan:"
            )
        else:
            runner.log(
                f"Note: KDE Plasma {ver_label} is already detected; ensuring minimal packages "
                "and display manager configuration..."
            )

    plan = resolve_kde_install_plan(sysinfo, options)

    runner.log(
        f"Planned minimal KDE Plasma {plan.plasma_version} install "
        f"(display manager: {plan.target_dm_label}, "
        f"X11 session: {'included' if plan.include_x11_applied else 'skipped'})"
    )
    runner.log(f"Packages ({len(plan.packages)}): {' '.join(plan.packages)}")
    if plan.skipped_optional:
        runner.log(
            f"Skipped optional packages not present in APT: {', '.join(plan.skipped_optional)}"
        )

    if plan.target_dm_name == "sddm":
        _preseed_sddm_debconf(runner)

    runner.run(["apt-get", "update"], sudo=True)
    runner.run(
        ["apt-get", "install", "-y", "--no-install-recommends", *plan.packages],
        sudo=True,
    )

    _switch_display_manager(runner, plan)
    if plan.target_dm_name == "sddm" and bool(options.get("kde_sddm_hidpi", True)):
        _configure_sddm_hidpi(runner)

    if not runner.dry_run:
        sessions = find_plasma_session_files()
        if not sessions:
            raise RuntimeError(
                "KDE Plasma packages finished installing, but no Plasma session .desktop file "
                "was found in /usr/share/wayland-sessions or /usr/share/xsessions."
            )
        runner.log(f"Verified Plasma login session(s): {', '.join(sessions)}")

    runner.log(
        f"Minimal KDE Plasma {plan.plasma_version} installation complete! "
        "Please reboot or log out and choose the Plasma session on the login screen "
        "before applying live KDE Plasma 6 themes. Your existing desktop environment was not removed."
    )
