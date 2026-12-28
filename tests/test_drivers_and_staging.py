"""Unit tests for ubuntu-drivers install fix and staged KDE Plasma 6 theme autostart."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

from teksetup.runner import CommandRunner
from teksetup.system_info import PlasmaAptInfo, SystemInfo
from teksetup.tasks.desktop import (
    check_plasma_theme,
    clear_pending_plasma_theme,
    load_pending_plasma_theme,
    stage_pending_plasma_theme,
    task_apply_plasma_theme,
)
from teksetup.tasks.system import _detect_ubuntu_drivers_install_cmd, task_check_drivers


def _make_mint_sysinfo(**overrides) -> SystemInfo:
    defaults = dict(
        distro_id="linuxmint",
        distro_name="Linux Mint",
        distro_version="27",
        distro_pretty="Linux Mint 27 Adrien",
        id_like=["ubuntu", "debian"],
        desktop_env="XFCE",
        session_type="x11",
        arch="x86_64",
        has_apt=True,
        has_plasma6=False,
        is_running_kde=False,
        plasma_apt=PlasmaAptInfo(
            supported=True,
            candidate_version=(6, 6, 4),
            login_manager_pkg="sddm",
            login_manager_label="SDDM",
            has_sddm=True,
            has_x11_session=True,
        ),
    )
    defaults.update(overrides)
    return SystemInfo(**defaults)


class TestUbuntuDriversInstallFix(unittest.TestCase):
    def _run_with_help(self, help_text: str) -> list[tuple]:
        recorded: list[tuple] = []

        class MockRunner(CommandRunner):
            def run(self, cmd, *, sudo=False, shell=False, check=True, env=None, cwd=None):
                recorded.append((cmd, sudo))
                return 0

            def capture(self, cmd, timeout=10):
                if cmd == ["ubuntu-drivers", "--help"]:
                    return 0, help_text
                return 0, ""

        runner = MockRunner(log_cb=lambda _: None, dry_run=False)
        with mock.patch("teksetup.tasks.system.shutil.which", return_value="/usr/bin/ubuntu-drivers"):
            task_check_drivers(runner, _make_mint_sysinfo(), {"auto_install_drivers": True})
        return recorded

    def test_ubuntu_2604_mint_27_uses_install(self) -> None:
        help_2604 = (
            "Usage: ubuntu-drivers [OPTIONS] COMMAND [ARGS]...\n\n"
            "Commands:\n"
            "  devices  Show all devices\n"
            "  install  Install a driver\n"
            "  list     Show all driver packages\n"
        )
        recorded = self._run_with_help(help_2604)
        self.assertIn((["ubuntu-drivers", "install"], True), recorded)
        self.assertNotIn((["ubuntu-drivers", "autoinstall"], True), recorded)

    def test_ubuntu_2404_prefers_install_over_deprecated_autoinstall(self) -> None:
        help_2404 = (
            "Commands:\n"
            "  autoinstall  Deprecated, please use \"install\" instead\n"
            "  devices      Show all devices\n"
            "  install      Install a driver\n"
        )
        recorded = self._run_with_help(help_2404)
        self.assertIn((["ubuntu-drivers", "install"], True), recorded)

    def test_legacy_ubuntu_drivers_falls_back_to_autoinstall(self) -> None:
        help_legacy = (
            "Commands:\n"
            "  autoinstall  Install drivers that are appropriate\n"
            "  devices      Show all devices\n"
        )
        recorded = self._run_with_help(help_legacy)
        self.assertIn((["ubuntu-drivers", "autoinstall"], True), recorded)

    def test_dry_run_defaults_to_install(self) -> None:
        runner = CommandRunner(log_cb=lambda _: None, dry_run=True)
        self.assertEqual(_detect_ubuntu_drivers_install_cmd(runner), "install")


class TestStagedPlasmaThemeAutostart(unittest.TestCase):
    def test_stage_load_and_clear_pending_theme(self) -> None:
        with tempfile.TemporaryDirectory(prefix="teksetup-stage-") as tmp:
            state_path = os.path.join(tmp, "pending_theme.json")
            autostart_path = os.path.join(tmp, "org.tekzel.teksetup-pending-theme.desktop")
            archive_path = os.path.join(tmp, "Aquamarine.tar.gz")
            with open(archive_path, "wb") as fh:
                fh.write(b"dummy")

            runner = CommandRunner(log_cb=lambda _: None, dry_run=False)
            stage_pending_plasma_theme(
                "aquamarine",
                "Aquamarine",
                archive_path,
                runner,
                state_path=state_path,
                autostart_path=autostart_path,
            )

            self.assertTrue(os.path.isfile(state_path))
            self.assertTrue(os.path.isfile(autostart_path))

            loaded = load_pending_plasma_theme(state_path=state_path)
            self.assertEqual(
                loaded,
                {
                    "theme_id": "aquamarine",
                    "theme_name": "Aquamarine",
                    "archive_path": archive_path,
                },
            )

            with open(autostart_path, "r", encoding="utf-8") as fh:
                desktop_txt = fh.read()
            self.assertIn("OnlyShowIn=KDE;", desktop_txt)
            self.assertIn("X-KDE-Autostart-Phase=2", desktop_txt)
            self.assertIn("--apply-pending-theme", desktop_txt)

            ok, status = check_plasma_theme(_make_mint_sysinfo(), state_path=state_path)
            self.assertFalse(ok)
            self.assertEqual(status, "Staged (Aquamarine)")

            clear_pending_plasma_theme(state_path=state_path, autostart_path=autostart_path)
            self.assertIsNone(load_pending_plasma_theme(state_path=state_path))
            self.assertFalse(os.path.exists(autostart_path))

    def test_check_plasma_theme_non_kde_supported_status(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing_state = os.path.join(tmp, "none.json")
            ok, status = check_plasma_theme(_make_mint_sysinfo(), state_path=missing_state)
            self.assertFalse(ok)
            self.assertIn("stages for Plasma login", status)

    def test_task_apply_plasma_theme_stages_when_kde_installed_on_disk_but_not_running(self) -> None:
        with tempfile.TemporaryDirectory(prefix="teksetup-stage-task-") as tmp:
            archive_path = os.path.join(tmp, "Sapphire.tar.gz")
            with open(archive_path, "wb") as fh:
                fh.write(b"fake-tar")
            state_path = os.path.join(tmp, "pending_theme.json")
            autostart_path = os.path.join(tmp, "autostart.desktop")

            sysinfo = _make_mint_sysinfo(has_plasma6=False, is_running_kde=False)
            logs: list[str] = []
            runner = CommandRunner(log_cb=logs.append, dry_run=False)

            with (
                mock.patch(
                    "teksetup.tasks.desktop.find_plasma_session_files",
                    return_value=["/usr/share/wayland-sessions/plasma.desktop"],
                ),
                mock.patch("teksetup.tasks.desktop.PENDING_THEME_STATE_PATH", state_path),
                mock.patch("teksetup.tasks.desktop.PENDING_THEME_AUTOSTART_PATH", autostart_path),
                mock.patch(
                    "teksetup.tasks.desktop._resolve_and_prepare_theme_archive",
                    return_value=("sapphire", "Sapphire", archive_path),
                ),
                mock.patch(
                    "teksetup.tasks.desktop.stage_pending_plasma_theme",
                    wraps=lambda tid, tname, apath, r: stage_pending_plasma_theme(
                        tid, tname, apath, r, state_path=state_path, autostart_path=autostart_path
                    ),
                ),
            ):
                task_apply_plasma_theme(runner, sysinfo, {"selected_theme_id": "sapphire"})

            loaded = load_pending_plasma_theme(state_path=state_path)
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded["theme_id"], "sapphire")
            self.assertTrue(os.path.isfile(autostart_path))
            self.assertTrue(any("Staged KDE Plasma 6 theme 'Sapphire'" in ln for ln in logs))

    def test_gui_pending_theme_preselects_only_apply_plasma_theme(self) -> None:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from teksetup.gui import TekSetupWindow
        from teksetup.qt_compat import QtWidgets

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        kde_sys = _make_mint_sysinfo(
            distro_id="neon",
            desktop_env="KDE Plasma 6",
            has_plasma6=True,
            is_running_kde=True,
            installed_plasma_version="6.8.4",
        )
        pending = {"theme_id": "ruby", "theme_name": "Ruby", "archive_path": "/tmp/ruby.tar.gz"}
        with (
            mock.patch.object(TekSetupWindow, "_refresh_statuses"),
            mock.patch("teksetup.gui.QtCore.QTimer.singleShot"),
        ):
            win = TekSetupWindow(kde_sys, skip_update_check=True, pending_theme=pending)
            checked = [tid for tid, cb in win.checkboxes.items() if cb.isChecked()]
            self.assertEqual(checked, ["apply_plasma_theme"])
            self.assertEqual(win.opt_theme_combo.currentData(), "ruby")
            self.assertTrue(win.theme_picker_container.isEnabled())
            win.close()
        _ = app


if __name__ == "__main__":
    unittest.main()
