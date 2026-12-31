"""Unit tests for distro-aware KDE Plasma 6.6+ detection, planning, and installation."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

from teksetup.catalog import PRESETS, TASK_BY_ID, TASKS, get_preset_tasks
from teksetup.runner import CommandRunner
from teksetup.system_info import (
    PlasmaAptInfo,
    SystemInfo,
    _detect_plasma6,
    apt_cache_candidates,
    find_plasma_session_files,
    parse_apt_policy_output,
    parse_apt_version,
    probe_plasma_apt_availability,
)
from teksetup.tasks.desktop import task_apply_plasma_theme
from teksetup.tasks.kde import (
    INTEGRATION_PACKAGES,
    UTILITY_PACKAGES,
    check_kde_plasma,
    resolve_kde_install_plan,
    task_install_kde_plasma,
)


def _mock_candidates(available: dict[str, str]):
    """Build a candidates_fn returning versions for packages in `available` and None otherwise."""

    def _fn(packages: list[str]) -> dict[str, str | None]:
        return {pkg: available.get(pkg) for pkg in packages}

    return _fn


def _base_optional_pkgs() -> dict[str, str]:
    pkgs = {pkg: "4:6.6.4-0ubuntu1" for pkg in [*INTEGRATION_PACKAGES, *UTILITY_PACKAGES]}
    pkgs["xserver-xorg"] = "1:7.7+23ubuntu3"
    return pkgs


def _make_sysinfo(**overrides) -> SystemInfo:
    defaults = dict(
        distro_id="linuxmint",
        distro_name="Linux Mint",
        distro_version="27",
        distro_pretty="Linux Mint 27 Adrien",
        id_like=["ubuntu", "debian"],
        desktop_env="Cinnamon",
        session_type="x11",
        arch="x86_64",
        has_apt=True,
        has_pkcon=False,
        has_flatpak=True,
        has_snap=False,
        has_plasma6=False,
        is_running_kde=False,
        installed_plasma_version="",
        plasma_apt=None,
    )
    defaults.update(overrides)
    return SystemInfo(**defaults)


class TestAptVersionParsing(unittest.TestCase):
    def test_parse_apt_version_epochs_and_suffixes(self) -> None:
        self.assertEqual(parse_apt_version("4:6.6.4-0ubuntu1"), (6, 6, 4))
        self.assertEqual(parse_apt_version("4:6.8.4-0zneon+24.04+noble+release+build96"), (6, 8, 4))
        self.assertEqual(parse_apt_version("4:5.27.11-0ubuntu4"), (5, 27, 11))
        self.assertEqual(parse_apt_version("6.7~rc1-1"), (6, 7, 0))
        self.assertEqual(parse_apt_version("6.6"), (6, 6, 0))
        self.assertIsNone(parse_apt_version("(none)"))
        self.assertIsNone(parse_apt_version(""))
        self.assertIsNone(parse_apt_version(None))

    def test_parse_apt_policy_output_mixed(self) -> None:
        sample = """plasma-desktop:
  Installed: (none)
  Candidate: 4:6.6.4-0ubuntu1
  Version table:
     4:6.6.4-0ubuntu1 500
sddm-theme-debian-breeze:
  Installed: (none)
  Candidate: (none)
  Version table:
N: Unable to locate package plasma-login-manager
plasmalogin:
  Installed: (none)
  Candidate: 6.8.4-0zneon+24.04+noble+release+build31
"""
        parsed = parse_apt_policy_output(sample)
        self.assertEqual(parsed["plasma-desktop"], "4:6.6.4-0ubuntu1")
        self.assertIsNone(parsed["sddm-theme-debian-breeze"])
        self.assertEqual(parsed["plasmalogin"], "6.8.4-0zneon+24.04+noble+release+build31")
        self.assertNotIn("plasma-login-manager", parsed)

    def test_apt_cache_candidates_missing_binary(self) -> None:
        with mock.patch("teksetup.system_info.shutil.which", return_value=None):
            res = apt_cache_candidates(["plasma-desktop", "sddm"])
        self.assertEqual(res, {"plasma-desktop": None, "sddm": None})

    def test_detect_plasma6_ignores_kwriteconfig6_and_requires_session_file(self) -> None:
        # kwriteconfig6 alone (pulled in by Konsole on Mint XFCE) must NOT report Plasma 6
        with mock.patch(
            "teksetup.system_info.shutil.which",
            side_effect=lambda cmd: "/usr/bin/kwriteconfig6" if cmd == "kwriteconfig6" else None,
        ):
            self.assertEqual(_detect_plasma6(), (False, ""))

        # plasmashell 6.6.4 without any session .desktop file -> still False
        with (
            mock.patch(
                "teksetup.system_info.shutil.which",
                side_effect=lambda cmd: "/usr/bin/plasmashell" if cmd == "plasmashell" else None,
            ),
            mock.patch("teksetup.system_info.subprocess.check_output", return_value="plasmashell 6.6.4\n"),
            mock.patch("teksetup.system_info.find_plasma_session_files", return_value=[]),
        ):
            self.assertEqual(_detect_plasma6(), (False, ""))

        # plasmashell 6.6.4 + plasma.desktop session file -> True
        with tempfile.TemporaryDirectory() as tmp:
            ws = os.path.join(tmp, "wayland-sessions")
            os.makedirs(ws)
            desktop_path = os.path.join(ws, "plasma.desktop")
            with open(desktop_path, "w") as fh:
                fh.write("[Desktop Entry]\nName=Plasma (Wayland)\n")
            found = find_plasma_session_files((ws,))
            self.assertEqual(found, [desktop_path])

            with (
                mock.patch(
                    "teksetup.system_info.shutil.which",
                    side_effect=lambda cmd: "/usr/bin/plasmashell" if cmd == "plasmashell" else None,
                ),
                mock.patch("teksetup.system_info.subprocess.check_output", return_value="plasmashell 6.6.4\n"),
                mock.patch("teksetup.system_info.find_plasma_session_files", return_value=found),
            ):
                self.assertEqual(_detect_plasma6(), (True, "6.6.4"))


class TestDistroProbingAndPackagePlans(unittest.TestCase):
    def test_ubuntu_2604_mint_27_plasma_66_sddm_with_x11(self) -> None:
        repo = {
            **_base_optional_pkgs(),
            "plasma-desktop": "4:6.6.4-0ubuntu1",
            "plasma-workspace-wayland": "4:6.6.4-0ubuntu1",
            "sddm": "0.21.0-1ubuntu1",
            "sddm-theme-breeze": "4:6.6.4-0ubuntu1",
            "kde-config-sddm": "4:6.6.4-0ubuntu1",
            "plasma-session-x11": "4:6.6.4-0ubuntu1",
            "kwin-x11": "4:6.6.4-0ubuntu1",
        }
        cand_fn = _mock_candidates(repo)
        sysinfo = _make_sysinfo()
        sysinfo.plasma_apt = probe_plasma_apt_availability(sysinfo, candidates_fn=cand_fn)

        self.assertTrue(sysinfo.plasma_apt.supported)
        self.assertEqual(sysinfo.plasma_apt.candidate_version, (6, 6, 4))
        self.assertEqual(sysinfo.plasma_apt.login_manager_pkg, "sddm")
        self.assertEqual(sysinfo.plasma_apt.login_manager_label, "SDDM")
        self.assertTrue(sysinfo.plasma_apt.has_x11_session)

        installed, status = check_kde_plasma(sysinfo, installed_pkg_version_fn=lambda: None)
        self.assertFalse(installed)
        self.assertEqual(status, "Available (Plasma 6.6 • SDDM)")

        plan = resolve_kde_install_plan(
            sysinfo,
            {"kde_display_manager": "auto", "kde_include_x11": True},
            candidates_fn=cand_fn,
            dpkg_installed_fn=lambda pkg: pkg == "xserver-xorg-core",
        )
        self.assertEqual(plan.target_dm_unit, "sddm.service")
        self.assertTrue(plan.include_x11_applied)
        for expected in (
            "plasma-desktop",
            "plasma-workspace",
            "plasma-workspace-wayland",
            "kwin-wayland",
            "xwayland",
            "plasma-session-x11",
            "kwin-x11",
            "sddm",
            "sddm-theme-breeze",
            "kde-config-sddm",
            "systemsettings",
            "konsole",
            "dolphin",
            "kate",
        ):
            self.assertIn(expected, plan.packages)
        # xserver-xorg-core already installed -> should not pull xserver-xorg
        self.assertNotIn("xserver-xorg", plan.packages)
        # Never install metapackages
        for forbidden in ("kde-standard", "kde-full", "kubuntu-desktop"):
            self.assertNotIn(forbidden, plan.packages)

    def test_debian_forky_plasma_67_plasma_login_manager_with_x11(self) -> None:
        repo = {
            **_base_optional_pkgs(),
            "plasma-desktop": "4:6.7.2-1",
            "plasma-login-manager": "6.7.2-1",
            "sddm": "0.21.0-5",
            "sddm-theme-debian-breeze": "4:6.7.2-1",
            "plasma-session-x11": "4:6.7.2-1",
            "kwin-x11": "4:6.7.2-1",
        }
        cand_fn = _mock_candidates(repo)
        sysinfo = _make_sysinfo(
            distro_id="debian",
            distro_name="Debian GNU/Linux",
            distro_pretty="Debian GNU/Linux forky/sid",
            id_like=[],
            desktop_env="GNOME",
        )
        sysinfo.plasma_apt = probe_plasma_apt_availability(sysinfo, candidates_fn=cand_fn)

        self.assertTrue(sysinfo.plasma_apt.supported)
        self.assertEqual(sysinfo.plasma_apt.login_manager_pkg, "plasma-login-manager")
        self.assertEqual(sysinfo.plasma_apt.login_manager_label, "Plasma Login Manager")
        self.assertTrue(sysinfo.plasma_apt.has_x11_session)

        installed, status = check_kde_plasma(sysinfo, installed_pkg_version_fn=lambda: None)
        self.assertFalse(installed)
        self.assertEqual(status, "Available (Plasma 6.7 • Plasma Login Manager)")

        plan = resolve_kde_install_plan(
            sysinfo,
            {"kde_display_manager": "auto", "kde_include_x11": True},
            candidates_fn=cand_fn,
            dpkg_installed_fn=lambda pkg: False,
        )
        self.assertEqual(plan.target_dm_unit, "plasmalogin.service")
        self.assertIn("plasma-login-manager", plan.packages)
        self.assertNotIn("sddm", plan.packages)
        self.assertIn("plasma-session-x11", plan.packages)
        self.assertIn("kwin-x11", plan.packages)
        # Neither xserver-xorg nor xserver-xorg-core installed -> adds xserver-xorg
        self.assertIn("xserver-xorg", plan.packages)

    def test_plasma_68_skips_x11_even_if_kwin_x11_lingers(self) -> None:
        repo = {
            **_base_optional_pkgs(),
            "plasma-desktop": "4:6.8.4-0zneon+24.04+noble+release+build96",
            "plasmalogin": "6.8.4-0zneon+24.04+noble+release+build31",
            "sddm": "0.21.0-6",
            "kwin-x11": "4:6.7.5-0zneon+24.04+noble+release+build55",
            # plasma-session-x11 absent on Plasma 6.8+
        }
        cand_fn = _mock_candidates(repo)
        sysinfo = _make_sysinfo()
        sysinfo.plasma_apt = probe_plasma_apt_availability(sysinfo, candidates_fn=cand_fn)

        self.assertTrue(sysinfo.plasma_apt.supported)
        self.assertEqual(sysinfo.plasma_apt.login_manager_pkg, "plasmalogin")
        self.assertFalse(sysinfo.plasma_apt.has_x11_session)

        plan = resolve_kde_install_plan(
            sysinfo,
            {"kde_display_manager": "auto", "kde_include_x11": True},
            candidates_fn=cand_fn,
            dpkg_installed_fn=lambda pkg: False,
        )
        self.assertEqual(plan.target_dm_unit, "plasmalogin.service")
        self.assertIn("plasmalogin", plan.packages)
        self.assertFalse(plan.include_x11_applied)
        self.assertNotIn("plasma-session-x11", plan.packages)
        self.assertNotIn("kwin-x11", plan.packages)
        self.assertNotIn("xserver-xorg", plan.packages)

    def test_mint_22_ubuntu_2404_plasma_527_rejected(self) -> None:
        repo = {
            "plasma-desktop": "4:5.27.11-0ubuntu4",
            "sddm": "0.20.0-2ubuntu4",
        }
        cand_fn = _mock_candidates(repo)
        sysinfo = _make_sysinfo(
            distro_version="22.1",
            distro_pretty="Linux Mint 22.1 Xia",
        )
        sysinfo.plasma_apt = probe_plasma_apt_availability(sysinfo, candidates_fn=cand_fn)

        self.assertFalse(sysinfo.plasma_apt.supported)
        self.assertIn("5.27", sysinfo.plasma_apt.reason)
        self.assertIn("6.6+", sysinfo.plasma_apt.reason)

        installed, status = check_kde_plasma(sysinfo, installed_pkg_version_fn=lambda: None)
        self.assertFalse(installed)
        self.assertEqual(status, "Unavailable (repo has Plasma 5.27; requires 6.6+)")

        with self.assertRaises(RuntimeError) as ctx:
            resolve_kde_install_plan(sysinfo, {}, candidates_fn=cand_fn)
        self.assertIn("5.27", str(ctx.exception))

    def test_non_apt_distro_unsupported(self) -> None:
        sysinfo = _make_sysinfo(
            distro_id="fedora",
            distro_name="Fedora Linux",
            distro_pretty="Fedora Linux 43",
            id_like=[],
            has_apt=False,
        )
        sysinfo.plasma_apt = probe_plasma_apt_availability(sysinfo)
        self.assertFalse(sysinfo.plasma_apt.supported)
        installed, status = check_kde_plasma(sysinfo, installed_pkg_version_fn=lambda: None)
        self.assertFalse(installed)
        self.assertEqual(status, "Unsupported (APT required)")

    def test_kde_dm_keep_and_no_x11_options(self) -> None:
        repo = {
            **_base_optional_pkgs(),
            "plasma-desktop": "4:6.6.4-0ubuntu1",
            "plasma-login-manager": "6.6.4-0ubuntu1",
            "sddm": "0.21.0-1",
            "plasma-session-x11": "4:6.6.4-0ubuntu1",
            "kwin-x11": "4:6.6.4-0ubuntu1",
        }
        cand_fn = _mock_candidates(repo)
        sysinfo = _make_sysinfo()
        sysinfo.plasma_apt = probe_plasma_apt_availability(sysinfo, candidates_fn=cand_fn)

        plan = resolve_kde_install_plan(
            sysinfo,
            {"kde_display_manager": "keep", "kde_include_x11": False},
            candidates_fn=cand_fn,
            dpkg_installed_fn=lambda pkg: False,
        )
        self.assertEqual(plan.target_dm_unit, "")
        self.assertFalse(plan.include_x11_applied)
        for dm_or_x11 in ("plasma-login-manager", "plasmalogin", "sddm", "plasma-session-x11", "kwin-x11"):
            self.assertNotIn(dm_or_x11, plan.packages)

    def test_explicit_plasmalogin_errors_when_unavailable(self) -> None:
        repo = {
            **_base_optional_pkgs(),
            "plasma-desktop": "4:6.6.4-0ubuntu1",
            "sddm": "0.21.0-1",
        }
        cand_fn = _mock_candidates(repo)
        sysinfo = _make_sysinfo()
        sysinfo.plasma_apt = probe_plasma_apt_availability(sysinfo, candidates_fn=cand_fn)

        with self.assertRaises(RuntimeError) as ctx:
            resolve_kde_install_plan(
                sysinfo,
                {"kde_display_manager": "plasmalogin"},
                candidates_fn=cand_fn,
                dpkg_installed_fn=lambda pkg: True,
            )
        self.assertIn("Plasma Login Manager", str(ctx.exception))


class TestDisplayManagerSwitchingAndExecution(unittest.TestCase):
    def _build_supported_sysinfo(self, *, has_plasmalogin: bool) -> tuple[SystemInfo, dict[str, str]]:
        repo = {
            **_base_optional_pkgs(),
            "plasma-desktop": "4:6.6.4-0ubuntu1",
            "sddm": "0.21.0-1",
            "sddm-theme-breeze": "4:6.6.4-0ubuntu1",
            "kde-config-sddm": "4:6.6.4-0ubuntu1",
        }
        if has_plasmalogin:
            repo["plasma-login-manager"] = "6.6.4-0ubuntu1"
        sysinfo = _make_sysinfo()
        sysinfo.plasma_apt = probe_plasma_apt_availability(sysinfo, candidates_fn=_mock_candidates(repo))
        return sysinfo, repo

    def test_keep_dm_runs_no_systemctl_commands(self) -> None:
        sysinfo, repo = self._build_supported_sysinfo(has_plasmalogin=True)
        logs: list[str] = []
        runner = CommandRunner(log_cb=logs.append, dry_run=True)

        with mock.patch("teksetup.tasks.kde.apt_cache_candidates", side_effect=_mock_candidates(repo)):
            task_install_kde_plasma(
                runner, sysinfo, {"kde_display_manager": "keep", "kde_include_x11": False}
            )

        joined = "\n".join(logs)
        self.assertIn("--no-install-recommends", joined)
        self.assertNotIn("systemctl", joined)
        self.assertNotIn("default-display-manager", joined)
        self.assertIn("reboot or log out", joined.lower())

    def test_sddm_switch_disables_lightdm_and_sets_default(self) -> None:
        sysinfo, repo = self._build_supported_sysinfo(has_plasmalogin=False)
        logs: list[str] = []
        recorded_runs: list[tuple] = []

        class RecordingRunner(CommandRunner):
            def run(self, cmd, *, sudo=False, shell=False, check=True, env=None, cwd=None):
                recorded_runs.append((cmd, sudo, shell))
                return 0

            def capture(self, cmd, timeout=10):
                if cmd == ["systemctl", "is-enabled", "lightdm.service"]:
                    return 0, "enabled"
                return 1, "disabled"

        runner = RecordingRunner(log_cb=logs.append, dry_run=False)
        with (
            mock.patch("teksetup.tasks.kde.apt_cache_candidates", side_effect=_mock_candidates(repo)),
            mock.patch("teksetup.tasks.kde._dpkg_installed", return_value=True),
            mock.patch("teksetup.tasks.kde.shutil.which", return_value="/usr/bin/debconf-set-selections"),
            mock.patch(
                "teksetup.tasks.kde.find_plasma_session_files",
                return_value=["/usr/share/wayland-sessions/plasma.desktop"],
            ),
        ):
            task_install_kde_plasma(
                runner, sysinfo, {"kde_display_manager": "auto", "kde_include_x11": False}
            )

        cmds = [c[0] for c in recorded_runs]
        self.assertIn(["apt-get", "update"], cmds)
        self.assertTrue(any(isinstance(c, list) and "--no-install-recommends" in c for c in cmds))
        self.assertTrue(any(isinstance(c, str) and "debconf-set-selections" in c for c in cmds))
        self.assertIn(["systemctl", "disable", "lightdm.service"], cmds)
        self.assertIn(["systemctl", "enable", "--force", "sddm.service"], cmds)
        self.assertTrue(
            any(isinstance(c, str) and "display-manager.service" in c and "sddm.service" in c for c in cmds)
        )
        self.assertTrue(
            any(isinstance(c, str) and "/usr/bin/sddm" in c and "default-display-manager" in c for c in cmds)
        )
        self.assertTrue(
            any(
                isinstance(c, str)
                and "/etc/sddm.conf.d/hidpi.conf" in c
                and "QT_SCREEN_SCALE_FACTORS=2,QT_FONT_DPI=96" in c
                for c in cmds
            )
        )
        # Never purge/remove lightdm or cinnamon
        self.assertFalse(any("purge" in str(c) or "remove" in str(c) for c in cmds))
        self.assertTrue(any("Verified Plasma login session(s)" in line for line in logs))

    def test_sddm_hidpi_skipped_when_disabled(self) -> None:
        sysinfo, repo = self._build_supported_sysinfo(has_plasmalogin=False)
        logs: list[str] = []
        recorded_runs: list[tuple] = []

        class RecordingRunner(CommandRunner):
            def run(self, cmd, *, sudo=False, shell=False, check=True, env=None, cwd=None):
                recorded_runs.append((cmd, sudo, shell))
                return 0

            def capture(self, cmd, timeout=10):
                return 1, "disabled"

        runner = RecordingRunner(log_cb=logs.append, dry_run=False)
        with (
            mock.patch("teksetup.tasks.kde.apt_cache_candidates", side_effect=_mock_candidates(repo)),
            mock.patch("teksetup.tasks.kde._dpkg_installed", return_value=True),
            mock.patch("teksetup.tasks.kde.shutil.which", return_value="/usr/bin/debconf-set-selections"),
            mock.patch(
                "teksetup.tasks.kde.find_plasma_session_files",
                return_value=["/usr/share/wayland-sessions/plasma.desktop"],
            ),
        ):
            task_install_kde_plasma(
                runner,
                sysinfo,
                {"kde_display_manager": "auto", "kde_include_x11": False, "kde_sddm_hidpi": False},
            )

        cmds = [c[0] for c in recorded_runs]
        self.assertFalse(any("/etc/sddm.conf.d/hidpi.conf" in str(c) for c in cmds))

    def test_install_raises_if_no_session_desktop_file_found_after_install(self) -> None:
        sysinfo, repo = self._build_supported_sysinfo(has_plasmalogin=False)
        logs: list[str] = []

        class NoOpRunner(CommandRunner):
            def run(self, cmd, *, sudo=False, shell=False, check=True, env=None, cwd=None):
                return 0

            def capture(self, cmd, timeout=10):
                return 1, "disabled"

        runner = NoOpRunner(log_cb=logs.append, dry_run=False)
        with (
            mock.patch("teksetup.tasks.kde.apt_cache_candidates", side_effect=_mock_candidates(repo)),
            mock.patch("teksetup.tasks.kde._dpkg_installed", return_value=True),
            mock.patch("teksetup.tasks.kde.find_plasma_session_files", return_value=[]),
        ):
            with self.assertRaises(RuntimeError) as ctx:
                task_install_kde_plasma(
                    runner, sysinfo, {"kde_display_manager": "keep", "kde_include_x11": False}
                )
            self.assertIn("no Plasma session .desktop file", str(ctx.exception))


class TestCatalogPresetsAndThemeSafety(unittest.TestCase):
    def test_task_registered_in_catalog(self) -> None:
        self.assertIn("install_kde_plasma", TASK_BY_ID)
        task = TASK_BY_ID["install_kde_plasma"]
        self.assertEqual(task.category, "KDE Plasma 6")
        self.assertTrue(task.needs_sudo)
        kde_tasks = [t.id for t in TASKS if t.category == "KDE Plasma 6"]
        self.assertEqual(
            kde_tasks,
            ["install_kde_plasma", "apply_plasma_theme", "install_plasmadesign"],
        )
        self.assertEqual(TASK_BY_ID["install_konsole"].category, "Applications")

    def test_remove_firefox_precedes_update_system(self) -> None:
        task_ids = [t.id for t in TASKS]
        self.assertLess(task_ids.index("remove_firefox"), task_ids.index("update_system"))
        self.assertEqual(TASK_BY_ID["remove_firefox"].category, "System Setup")
        for preset_name in ("kde_neon", "linux_mint"):
            ptasks = PRESETS[preset_name]["tasks"]
            self.assertLess(ptasks.index("remove_firefox"), ptasks.index("update_system"))

    def test_preset_includes_kde_only_when_missing_and_supported(self) -> None:
        supported_mint = _make_sysinfo(
            has_plasma6=False,
            plasma_apt=PlasmaAptInfo(supported=True, candidate_version=(6, 6, 4), login_manager_label="SDDM"),
        )
        mint_tasks = get_preset_tasks("linux_mint", supported_mint)
        self.assertIn("install_kde_plasma", mint_tasks)
        self.assertNotIn("install_konsole", mint_tasks)
        self.assertIn("install_kde_plasma", get_preset_tasks("auto", supported_mint))
        self.assertIn("install_kde_plasma", get_preset_tasks("minimal", supported_mint))

        unsupported_mint = _make_sysinfo(
            has_plasma6=False,
            plasma_apt=PlasmaAptInfo(
                supported=False,
                candidate_version=(5, 27, 11),
                reason="Repo has Plasma 5.27; requires 6.6+",
            ),
        )
        unsupported_tasks = get_preset_tasks("linux_mint", unsupported_mint)
        self.assertNotIn("install_kde_plasma", unsupported_tasks)
        self.assertIn("install_konsole", unsupported_tasks)
        self.assertNotIn("install_kde_plasma", get_preset_tasks("auto", unsupported_mint))

        existing_kde = _make_sysinfo(
            distro_id="neon",
            desktop_env="KDE Plasma 6",
            has_plasma6=True,
            is_running_kde=True,
            installed_plasma_version="6.8.4",
            plasma_apt=PlasmaAptInfo(supported=True, candidate_version=(6, 8, 4)),
        )
        self.assertNotIn("install_kde_plasma", get_preset_tasks("auto", existing_kde))

    def test_apply_plasma_theme_skips_when_kde_not_installed(self) -> None:
        sysinfo = _make_sysinfo(
            desktop_env="Cinnamon",
            has_plasma6=False,
            is_running_kde=False,
            installed_plasma_version="",
        )
        logs: list[str] = []
        runner = CommandRunner(log_cb=logs.append, dry_run=False)
        with mock.patch("teksetup.tasks.desktop.find_plasma_session_files", return_value=[]):
            task_apply_plasma_theme(runner, sysinfo, {"selected_theme_id": "aquamarine"})
        output = "\n".join(logs)
        self.assertIn("Skipping KDE Plasma 6 theme", output)
        self.assertIn("not installed", output)


class TestGuiKdeBannerAndOptions(unittest.TestCase):
    def test_gui_states_supported_unsupported_and_installed(self) -> None:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from teksetup.gui import TekSetupWindow
        from teksetup.qt_compat import QtWidgets

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

        # 1. Supported non-KDE distro: banner shown, task checked by default
        supported_sys = _make_sysinfo(
            has_plasma6=False,
            plasma_apt=PlasmaAptInfo(
                supported=True,
                candidate_version=(6, 6, 4),
                login_manager_pkg="sddm",
                login_manager_label="SDDM",
                has_sddm=True,
                has_x11_session=True,
            ),
        )
        with mock.patch.object(TekSetupWindow, "_refresh_statuses"):
            w1 = TekSetupWindow(supported_sys, skip_update_check=True)
            self.assertIsNotNone(w1.kde_banner)
            self.assertEqual(w1.kde_banner.objectName(), "kdeBannerInfo")
            self.assertTrue(w1.checkboxes["install_kde_plasma"].isChecked())
            self.assertTrue(w1.checkboxes["install_kde_plasma"].isEnabled())
            opts = w1._collect_options()
            self.assertEqual(opts["kde_display_manager"], "auto")
            self.assertTrue(opts["kde_include_x11"])
            self.assertTrue(w1.opt_sddm_hidpi.isChecked())
            self.assertTrue(w1.opt_sddm_hidpi.isEnabled())
            self.assertTrue(opts["kde_sddm_hidpi"])
            # On Mint 27 / Ubuntu 26.04 (SDDM only), Auto shows SDDM and Plasma Login Manager is disabled
            self.assertEqual(w1.opt_kde_dm.itemText(0), "Auto (SDDM)")
            self.assertIn("not in this distro", w1.opt_kde_dm.itemText(1))
            dm_model = w1.opt_kde_dm.model()
            self.assertFalse(dm_model.item(1).isEnabled())
            self.assertTrue(dm_model.item(2).isEnabled())
            self.assertTrue(dm_model.item(3).isEnabled())
            self.assertTrue(w1.opt_kde_x11.isEnabled())
            # Switching Login Manager to 'keep' disables SDDM HiDPI checkbox
            w1.opt_kde_dm.setCurrentIndex(3)
            self.assertFalse(w1.opt_sddm_hidpi.isEnabled())
            w1.opt_kde_dm.setCurrentIndex(0)
            self.assertTrue(w1.opt_sddm_hidpi.isEnabled())
            # Standalone Konsole is automatically deselected and disabled while KDE install is checked
            self.assertFalse(w1.checkboxes["install_konsole"].isChecked())
            self.assertFalse(w1.checkboxes["install_konsole"].isEnabled())
            w1._set_all_checked(True)
            self.assertFalse(w1.checkboxes["install_konsole"].isChecked())
            self.assertFalse(w1.checkboxes["install_konsole"].isEnabled())
            # Unchecking KDE install re-enables standalone Konsole and grays out inline KDE options
            w1.checkboxes["install_kde_plasma"].setChecked(False)
            self.assertTrue(w1.checkboxes["install_konsole"].isEnabled())
            self.assertFalse(w1.opt_kde_dm.isEnabled())
            self.assertFalse(w1.opt_kde_x11.isEnabled())
            self.assertFalse(w1.opt_sddm_hidpi.isEnabled())
            # Re-checking re-enables inline KDE options and grays out standalone Konsole
            w1.checkboxes["install_kde_plasma"].setChecked(True)
            self.assertTrue(w1.opt_kde_dm.isEnabled())
            self.assertTrue(w1.opt_kde_x11.isEnabled())
            self.assertTrue(w1.opt_sddm_hidpi.isEnabled())
            self.assertFalse(w1.checkboxes["install_konsole"].isEnabled())
            w1.close()

        # 1b. Debian Forky (both Plasma Login Manager and SDDM available)
        debian_sys = _make_sysinfo(
            distro_id="debian",
            distro_pretty="Debian GNU/Linux forky/sid",
            has_plasma6=False,
            plasma_apt=PlasmaAptInfo(
                supported=True,
                candidate_version=(6, 7, 2),
                plasmalogin_pkg="plasma-login-manager",
                login_manager_pkg="plasma-login-manager",
                login_manager_label="Plasma Login Manager",
                has_sddm=True,
                has_x11_session=False,
            ),
        )
        with mock.patch.object(TekSetupWindow, "_refresh_statuses"):
            w1b = TekSetupWindow(debian_sys, skip_update_check=True)
            self.assertEqual(w1b.opt_kde_dm.itemText(0), "Auto (Plasma Login Manager)")
            dm_model_b = w1b.opt_kde_dm.model()
            self.assertTrue(dm_model_b.item(1).isEnabled())
            self.assertTrue(dm_model_b.item(2).isEnabled())
            # X11 unavailable -> checkbox unchecked and disabled even after running toggle
            self.assertFalse(w1b.opt_kde_x11.isChecked())
            self.assertFalse(w1b.opt_kde_x11.isEnabled())
            # Auto selects Plasma Login Manager -> SDDM HiDPI disabled until SDDM is picked
            self.assertFalse(w1b.opt_sddm_hidpi.isEnabled())
            w1b.opt_kde_dm.setCurrentIndex(2)
            self.assertTrue(w1b.opt_sddm_hidpi.isEnabled())
            w1b.opt_kde_dm.setCurrentIndex(0)
            self.assertFalse(w1b.opt_sddm_hidpi.isEnabled())
            w1b._set_controls_running(False)
            self.assertFalse(w1b.opt_kde_x11.isEnabled())
            w1b.close()

        # 2. Unsupported distro (Plasma 5.27): muted banner, checkbox disabled even after All
        unsupported_sys = _make_sysinfo(
            has_plasma6=False,
            plasma_apt=PlasmaAptInfo(
                supported=False,
                candidate_version=(5, 27, 11),
                reason="Repo has Plasma 5.27; requires 6.6+",
            ),
        )
        with mock.patch.object(TekSetupWindow, "_refresh_statuses"):
            w2 = TekSetupWindow(unsupported_sys, skip_update_check=True)
            self.assertIsNotNone(w2.kde_banner)
            self.assertEqual(w2.kde_banner.objectName(), "kdeBannerMuted")
            self.assertFalse(w2.checkboxes["install_kde_plasma"].isChecked())
            self.assertFalse(w2.checkboxes["install_kde_plasma"].isEnabled())
            w2._set_all_checked(True)
            self.assertFalse(w2.checkboxes["install_kde_plasma"].isChecked())
            w2.close()

        # 3. Existing KDE Plasma 6: no missing-KDE banner; theme picker tracks apply_plasma_theme checkbox
        kde_sys = _make_sysinfo(
            distro_id="neon",
            desktop_env="KDE Plasma 6",
            has_plasma6=True,
            is_running_kde=True,
            installed_plasma_version="6.8.4",
            plasma_apt=PlasmaAptInfo(supported=True, candidate_version=(6, 8, 4)),
        )
        with mock.patch.object(TekSetupWindow, "_refresh_statuses"):
            w3 = TekSetupWindow(kde_sys, skip_update_check=True)
            self.assertIsNone(w3.kde_banner)
            self.assertIsNotNone(w3.theme_picker_container)
            self.assertTrue(w3.checkboxes["apply_plasma_theme"].isChecked())
            self.assertTrue(w3.theme_picker_container.isEnabled())
            self.assertTrue(w3.opt_theme_combo.isEnabled())
            # Unchecking apply_plasma_theme grays out the theme selector dropdown
            w3.checkboxes["apply_plasma_theme"].setChecked(False)
            self.assertFalse(w3.theme_picker_container.isEnabled())
            self.assertFalse(w3.opt_theme_combo.isEnabled())
            # Re-checking re-enables it
            w3.checkboxes["apply_plasma_theme"].setChecked(True)
            self.assertTrue(w3.theme_picker_container.isEnabled())
            self.assertTrue(w3.opt_theme_combo.isEnabled())
            w3.close()
        _ = app


if __name__ == "__main__":
    unittest.main()
