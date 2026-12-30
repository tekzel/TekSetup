"""Unit tests for ubuntu-drivers install fix and staged KDE Plasma 6 theme autostart."""

from __future__ import annotations

import os
import tarfile
import tempfile
import unittest
from unittest import mock

from teksetup.catalog import TASK_BY_ID
from teksetup.runner import CommandRunner
from teksetup.system_info import PlasmaAptInfo, SystemInfo
from teksetup.tasks.desktop import (
    _install_theme_archive,
    _parse_skipped_login_theme_cmd,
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


class TestProgressBarAndSddmElevation(unittest.TestCase):
    def test_apply_plasma_theme_needs_sudo(self) -> None:
        self.assertTrue(TASK_BY_ID["apply_plasma_theme"].needs_sudo)

    def test_progress_bar_percentage_hidden_until_started_and_reset_on_clear(self) -> None:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from teksetup.gui import TekSetupWindow
        from teksetup.qt_compat import QtWidgets

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        with mock.patch.object(TekSetupWindow, "_refresh_statuses"):
            win = TekSetupWindow(_make_mint_sysinfo(), skip_update_check=True)
            self.assertEqual(win.progress_bar.format(), "%p%")
            self.assertFalse(win.progress_bar.isTextVisible())

            # Simulate start of a 2-task run
            win.progress_bar.setRange(0, 2)
            win.progress_bar.setValue(0)
            win.progress_bar.setFormat("%p%")
            win.progress_bar.setTextVisible(True)
            self.assertTrue(win.progress_bar.isTextVisible())
            self.assertEqual(win.progress_bar.text(), "0%")

            win._on_task_finished("update_system", True, "Done")
            self.assertEqual(win.progress_bar.text(), "50%")
            win._on_task_finished("enable_flathub", True, "Done")
            self.assertEqual(win.progress_bar.text(), "100%")

            # Clearing log while idle resets bar value and hides text
            win._clear_log()
            self.assertEqual(win.progress_bar.value(), 0)
            self.assertFalse(win.progress_bar.isTextVisible())
            win.close()
        _ = app

    def test_parse_skipped_login_theme_cmd(self) -> None:
        sddm_lines = [
            "Detected SDDM (sddm.service). Installing SDDM login screen theme (requires sudo)...",
            "sudo: A terminal is required to authenticate",
            "Skipped SDDM login screen install. Run later with: sudo /home/u/.local/share/sddm/themes/Demo/install-sddm.sh",
        ]
        self.assertEqual(
            _parse_skipped_login_theme_cmd(sddm_lines),
            ("sddm", "/home/u/.local/share/sddm/themes/Demo/install-sddm.sh", ""),
        )

        pl_lines = [
            "Successfully set the wallpaper for all desktops to the image /home/u/.local/share/wallpapers/Demo/bg.png",
            "Skipped Plasma Login Manager setup. Run later with: sudo /home/u/.local/share/plasmalogin/themes/Demo/install-plasmalogin.sh",
        ]
        self.assertEqual(
            _parse_skipped_login_theme_cmd(pl_lines),
            (
                "plasmalogin",
                "/home/u/.local/share/plasmalogin/themes/Demo/install-plasmalogin.sh",
                "/home/u/.local/share/wallpapers/Demo/bg.png",
            ),
        )

        ok_lines = [
            "Installed and activated SDDM login theme 'Demo' at /usr/share/sddm/themes/Demo",
            "Done! 'Demo' is installed and applied.",
        ]
        self.assertIsNone(_parse_skipped_login_theme_cmd(ok_lines))

    def _build_mock_theme_archive(self, tmpdir: str, install_sh_body: str) -> str:
        src_dir = os.path.join(tmpdir, "DemoTheme")
        os.makedirs(src_dir, exist_ok=True)
        install_sh = os.path.join(src_dir, "install.sh")
        with open(install_sh, "w", encoding="utf-8") as fh:
            fh.write(install_sh_body)
        os.chmod(install_sh, 0o755)
        archive_path = os.path.join(tmpdir, "DemoTheme.tar.gz")
        with tarfile.open(archive_path, "w:gz") as tf:
            tf.add(src_dir, arcname="DemoTheme")
        return archive_path

    def test_install_theme_archive_elevates_skipped_sddm_via_sudo_and_pkexec(self) -> None:
        with tempfile.TemporaryDirectory(prefix="teksetup-sddm-elev-") as tmp:
            helper_path = os.path.join(tmp, "install-sddm.sh")
            with open(helper_path, "w", encoding="utf-8") as fh:
                fh.write("#!/usr/bin/env bash\nexit 0\n")
            os.chmod(helper_path, 0o755)

            archive_path = self._build_mock_theme_archive(
                tmp,
                f"#!/usr/bin/env bash\n"
                f"echo 'Skipped SDDM login screen install. Run later with: sudo {helper_path}'\n",
            )

            # 1. Cached sudo -> runs directly with sudo=True
            recorded_sudo: list[tuple] = []

            class MockSudoRunner(CommandRunner):
                def run(self, cmd, *, sudo=False, shell=False, check=True, env=None, cwd=None):
                    recorded_sudo.append((cmd, sudo))
                    if cmd[0] == "bash" and os.path.basename(cmd[1]) == "install.sh":
                        self.log(
                            f"Skipped SDDM login screen install. Run later with: sudo {helper_path}"
                        )
                    return 0

            runner = MockSudoRunner(log_cb=lambda _: None, dry_run=False)
            orig_cb = runner.log_cb
            with mock.patch("teksetup.tasks.desktop.CommandRunner.has_cached_sudo", return_value=True):
                _install_theme_archive(archive_path, runner)
            self.assertIs(runner.log_cb, orig_cb)
            self.assertIn((["bash", helper_path], True), recorded_sudo)

            # 2. No cached sudo + pkexec available -> falls back to pkexec
            recorded_pkexec: list[tuple] = []

            class MockPkexecRunner(CommandRunner):
                def run(self, cmd, *, sudo=False, shell=False, check=True, env=None, cwd=None):
                    recorded_pkexec.append((cmd, sudo))
                    if cmd[0] == "bash" and os.path.basename(cmd[1]) == "install.sh":
                        self.log(
                            f"Skipped SDDM login screen install. Run later with: sudo {helper_path}"
                        )
                    return 0

            pk_runner = MockPkexecRunner(log_cb=lambda _: None, dry_run=False)
            with (
                mock.patch("teksetup.tasks.desktop.CommandRunner.has_cached_sudo", return_value=False),
                mock.patch("teksetup.tasks.desktop.shutil.which", return_value="/usr/bin/pkexec"),
            ):
                _install_theme_archive(archive_path, pk_runner)
            self.assertIn((["pkexec", "bash", helper_path], False), recorded_pkexec)

            # 3. install.sh succeeded -> helper is NOT re-run
            recorded_ok: list[tuple] = []

            class MockOkRunner(CommandRunner):
                def run(self, cmd, *, sudo=False, shell=False, check=True, env=None, cwd=None):
                    recorded_ok.append((cmd, sudo))
                    self.log("Done! 'Demo' is installed and applied.")
                    return 0

            ok_runner = MockOkRunner(log_cb=lambda _: None, dry_run=False)
            with mock.patch("teksetup.tasks.desktop.CommandRunner.has_cached_sudo", return_value=True):
                _install_theme_archive(archive_path, ok_runner)
            self.assertEqual(len(recorded_ok), 1)

    def test_install_theme_archive_elevates_skipped_plasmalogin_with_wallpaper(self) -> None:
        with tempfile.TemporaryDirectory(prefix="teksetup-pl-elev-") as tmp:
            helper_path = os.path.join(tmp, "install-plasmalogin.sh")
            with open(helper_path, "w", encoding="utf-8") as fh:
                fh.write("#!/usr/bin/env bash\nexit 0\n")
            os.chmod(helper_path, 0o755)
            wall_path = os.path.join(tmp, "bg.png")
            with open(wall_path, "wb") as fh:
                fh.write(b"png")

            archive_path = self._build_mock_theme_archive(
                tmp,
                f"#!/usr/bin/env bash\n"
                f"echo 'Successfully set the wallpaper for all desktops to the image {wall_path}'\n"
                f"echo 'Skipped Plasma Login Manager setup. Run later with: sudo {helper_path}'\n",
            )

            recorded: list[tuple] = []

            class MockPlRunner(CommandRunner):
                def run(self, cmd, *, sudo=False, shell=False, check=True, env=None, cwd=None):
                    recorded.append((cmd, sudo))
                    if cmd[0] == "bash" and os.path.basename(cmd[1]) == "install.sh":
                        self.log(
                            f"Successfully set the wallpaper for all desktops to the image {wall_path}"
                        )
                        self.log(
                            f"Skipped Plasma Login Manager setup. Run later with: sudo {helper_path}"
                        )
                    return 0

            runner = MockPlRunner(log_cb=lambda _: None, dry_run=False)
            with (
                mock.patch("teksetup.tasks.desktop.CommandRunner.has_cached_sudo", return_value=True),
                mock.patch.dict(os.environ, {"XDG_DATA_HOME": "/tmp/xdg-share"}),
            ):
                _install_theme_archive(archive_path, runner)

            self.assertIn(
                (
                    ["bash", helper_path, "--share-dir", "/tmp/xdg-share", "--wallpaper-file", wall_path],
                    True,
                ),
                recorded,
            )


if __name__ == "__main__":
    unittest.main()
