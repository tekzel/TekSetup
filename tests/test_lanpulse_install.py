"""Unit tests for LanPulse Client installation, SSH/RDP enforcement, and secret redaction."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from unittest import mock

from teksetup.catalog import PRESETS, TASK_BY_ID
from teksetup.runner import CommandFailedError, CommandRunner
from teksetup.system_info import PlasmaAptInfo, SystemInfo
from teksetup.tasks.apps import (
    LANPULSE_BOOTSTRAP_URL,
    check_lanpulse,
    task_install_lanpulse,
)


def _make_sysinfo(**overrides) -> SystemInfo:
    defaults = dict(
        distro_id="linuxmint",
        distro_name="Linux Mint",
        distro_version="27",
        distro_pretty="Linux Mint 27 Adrien",
        id_like=["ubuntu", "debian"],
        desktop_env="KDE Plasma 6",
        session_type="wayland",
        arch="x86_64",
        has_apt=True,
        has_plasma6=True,
        is_running_kde=True,
        installed_plasma_version="6.6.4",
        plasma_apt=PlasmaAptInfo(supported=True, candidate_version=(6, 6, 4)),
    )
    defaults.update(overrides)
    return SystemInfo(**defaults)


class TestRunnerSecretRedaction(unittest.TestCase):
    def test_dry_run_redacts_quoted_and_unquoted_secrets(self) -> None:
        logs: list[str] = []
        runner = CommandRunner(log_cb=logs.append, dry_run=True)
        secret = "my super!secret"
        runner.run(["bash", "install.sh", "--password", secret], redact_values=[secret])
        joined = "\n".join(logs)
        self.assertNotIn(secret, joined)
        self.assertIn("********", joined)

    def test_live_log_and_error_message_redact_secret(self) -> None:
        logs: list[str] = []
        runner = CommandRunner(log_cb=logs.append, dry_run=False)
        secret = "s3cr3tPass!"
        with self.assertRaises(CommandFailedError) as ctx:
            runner.run(
                ["bash", "-c", "echo 'boom'; exit 7", "--password", secret],
                redact_values=[secret],
            )
        joined = "\n".join(logs)
        self.assertNotIn(secret, joined)
        self.assertNotIn(secret, str(ctx.exception))
        self.assertNotIn(secret, ctx.exception.cmd_display)
        self.assertIn("********", ctx.exception.cmd_display)


class TestLanPulseDetectionAndCatalog(unittest.TestCase):
    def test_registered_in_catalog_and_presets(self) -> None:
        self.assertIn("install_lanpulse", TASK_BY_ID)
        task = TASK_BY_ID["install_lanpulse"]
        self.assertEqual(task.category, "Applications")
        self.assertTrue(task.needs_sudo)
        for preset_id in ("kde_neon", "linux_mint", "apps_only"):
            self.assertIn("install_lanpulse", PRESETS[preset_id]["tasks"])

    def test_check_lanpulse_states(self) -> None:
        sysinfo = _make_sysinfo()
        with tempfile.TemporaryDirectory(prefix="teksetup-lp-check-") as tmp:
            desktop = os.path.join(tmp, "org.tekzel.lanpulse.desktop")
            cfg = os.path.join(tmp, "config.json")
            src = os.path.join(tmp, "lanpulse-src")

            # 1. Not installed
            with (
                mock.patch("teksetup.tasks.apps.LANPULSE_DESKTOP_FILE", desktop),
                mock.patch("teksetup.tasks.apps.LANPULSE_CONFIG_FILE", cfg),
                mock.patch("teksetup.tasks.apps.LANPULSE_SRC_DIR", src),
                mock.patch("teksetup.tasks.apps._lanpulse_agent_active", return_value=False),
            ):
                self.assertEqual(check_lanpulse(sysinfo), (False, "Not installed"))

            # 2. Desktop exists, agent inactive
            with open(desktop, "w", encoding="utf-8") as fh:
                fh.write("[Desktop Entry]\n")
            with (
                mock.patch("teksetup.tasks.apps.LANPULSE_DESKTOP_FILE", desktop),
                mock.patch("teksetup.tasks.apps.LANPULSE_CONFIG_FILE", cfg),
                mock.patch("teksetup.tasks.apps.LANPULSE_SRC_DIR", src),
                mock.patch("teksetup.tasks.apps._lanpulse_agent_active", return_value=False),
            ):
                self.assertEqual(check_lanpulse(sysinfo), (False, "Installed (agent inactive)"))

            # 3. Installed (client)
            with open(cfg, "w", encoding="utf-8") as fh:
                json.dump({"role": "client"}, fh)
            with (
                mock.patch("teksetup.tasks.apps.LANPULSE_DESKTOP_FILE", desktop),
                mock.patch("teksetup.tasks.apps.LANPULSE_CONFIG_FILE", cfg),
                mock.patch("teksetup.tasks.apps.LANPULSE_SRC_DIR", src),
                mock.patch("teksetup.tasks.apps._lanpulse_agent_active", return_value=True),
            ):
                self.assertEqual(check_lanpulse(sysinfo), (True, "Installed (client)"))

            # 4. Installed (server) — stays marked accomplished so server PCs aren't overwritten
            with open(cfg, "w", encoding="utf-8") as fh:
                json.dump({"role": "server"}, fh)
            with (
                mock.patch("teksetup.tasks.apps.LANPULSE_DESKTOP_FILE", desktop),
                mock.patch("teksetup.tasks.apps.LANPULSE_CONFIG_FILE", cfg),
                mock.patch("teksetup.tasks.apps.LANPULSE_SRC_DIR", src),
                mock.patch("teksetup.tasks.apps._lanpulse_agent_active", return_value=True),
            ):
                self.assertEqual(check_lanpulse(sysinfo), (True, "Installed (server)"))


class TestLanPulseInstallerTask(unittest.TestCase):
    def test_live_install_enforces_client_mode_ssh_rdp_and_masks_password(self) -> None:
        with tempfile.TemporaryDirectory(prefix="teksetup-lp-inst-") as tmp:
            services_sh = os.path.join(tmp, "scripts", "setup-client-services.sh")
            agent_sh = os.path.join(tmp, "install-agent.sh")
            desktop_sh = os.path.join(tmp, "install-desktop.sh")
            os.makedirs(os.path.dirname(services_sh), exist_ok=True)
            for p in (services_sh, agent_sh, desktop_sh):
                with open(p, "w", encoding="utf-8") as fh:
                    fh.write("#!/usr/bin/env bash\nexit 0\n")

            recorded: list[tuple] = []
            logs: list[str] = []

            class RecordingRunner(CommandRunner):
                def run(
                    self,
                    cmd,
                    *,
                    sudo=False,
                    shell=False,
                    check=True,
                    env=None,
                    cwd=None,
                    redact_values=None,
                ):
                    recorded.append((cmd, sudo, shell, redact_values))
                    if redact_values:
                        text = str(cmd)
                        for s in redact_values:
                            text = text.replace(s, "********")
                        self.log(text)
                    else:
                        self.log(str(cmd))
                    return 0

            runner = RecordingRunner(log_cb=logs.append, dry_run=False)
            secret = "cluster-pass-123"
            with (
                mock.patch("teksetup.tasks.apps.LANPULSE_SRC_DIR", tmp),
                mock.patch("teksetup.tasks.apps._missing_lanpulse_apt_deps", return_value=[]),
                mock.patch(
                    "teksetup.tasks.apps.shutil.which",
                    side_effect=lambda name: "/usr/bin/setsid" if name == "setsid" else None,
                ),
            ):
                task_install_lanpulse(
                    runner,
                    _make_sysinfo(),
                    {
                        "lanpulse_password": secret,
                        "lanpulse_autostart": True,
                        "lanpulse_enable_wol": True,
                    },
                )

            # 1. Uses tekzel.github.io/lp shortcut
            self.assertEqual(
                recorded[0][0],
                f"curl -fsSL {LANPULSE_BOOTSTRAP_URL} | bash -s -- --help",
            )
            self.assertTrue(recorded[0][2])  # shell=True

            # 2. Enforces SSH & RDP via setsid --wait with sudo=True
            self.assertEqual(
                recorded[1][0],
                ["setsid", "--wait", "bash", services_sh, "--install-ssh", "--install-rdp"],
            )
            self.assertTrue(recorded[1][1])  # sudo=True

            # 3. Installs agent with WoL and pairing password (redacted)
            self.assertEqual(
                recorded[2][0],
                ["bash", agent_sh, "--enable-wol", "--password", secret],
            )
            self.assertTrue(recorded[2][1])  # sudo=True
            self.assertEqual(recorded[2][3], [secret])

            # 4. Enforces --role client for desktop companion with autostart & password
            self.assertEqual(
                recorded[3][0],
                ["bash", desktop_sh, "--role", "client", "--autostart", "--password", secret],
            )
            self.assertFalse(recorded[3][1])  # sudo=False
            self.assertEqual(recorded[3][3], [secret])

            # Never passes --server and never leaks password in logs
            self.assertFalse(any("--server" in str(c[0]) for c in recorded))
            self.assertNotIn(secret, "\n".join(logs))

    def test_dry_run_previews_all_steps_without_touching_system(self) -> None:
        logs: list[str] = []
        runner = CommandRunner(log_cb=logs.append, dry_run=True)
        secret = "dryrun-secret"
        with mock.patch("teksetup.tasks.apps._missing_lanpulse_apt_deps", return_value=[]):
            task_install_lanpulse(
                runner,
                _make_sysinfo(),
                {
                    "lanpulse_password": secret,
                    "lanpulse_autostart": False,
                    "lanpulse_enable_wol": False,
                },
            )
        joined = "\n".join(logs)
        self.assertIn(LANPULSE_BOOTSTRAP_URL, joined)
        self.assertIn("--install-ssh --install-rdp", joined)
        self.assertIn("--role client", joined)
        self.assertNotIn("--autostart", joined)
        self.assertNotIn("--enable-wol", joined)
        self.assertNotIn("--server", joined)
        self.assertNotIn(secret, joined)
        self.assertIn("********", joined)


class TestGuiLanPulseOptions(unittest.TestCase):
    def test_inline_options_track_checkbox_and_collect_values(self) -> None:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        from teksetup.gui import TekSetupWindow
        from teksetup.qt_compat import QtWidgets

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        with mock.patch.object(TekSetupWindow, "_refresh_statuses"):
            win = TekSetupWindow(_make_sysinfo(), skip_update_check=True)
            self.assertIsNotNone(win.lanpulse_options_container)
            cb = win.checkboxes["install_lanpulse"]
            self.assertTrue(cb.isChecked())
            self.assertTrue(win.lanpulse_options_container.isEnabled())

            win.opt_lanpulse_password.setText("pw-test")
            win.opt_lanpulse_autostart.setChecked(False)
            win.opt_lanpulse_wol.setChecked(True)
            opts = win._collect_options()
            self.assertEqual(opts["lanpulse_password"], "pw-test")
            self.assertFalse(opts["lanpulse_autostart"])
            self.assertTrue(opts["lanpulse_enable_wol"])

            cb.setChecked(False)
            self.assertFalse(win.lanpulse_options_container.isEnabled())
            cb.setChecked(True)
            self.assertTrue(win.lanpulse_options_container.isEnabled())
            win.close()
        _ = app


if __name__ == "__main__":
    unittest.main()
