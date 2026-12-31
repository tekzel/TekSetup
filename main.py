#!/usr/bin/env python3
"""TekSetup — Post-install Linux setup assistant for KDE Neon and Linux Mint."""

from __future__ import annotations

import argparse
import os
import sys

from teksetup import __app_name__, __version__
from teksetup.catalog import CATEGORIES, PRESETS, TASK_BY_ID, TASKS, get_preset_tasks
from teksetup.runner import CommandRunner, summarize_error
from teksetup.system_info import detect_system
from teksetup.tasks.desktop import (
    clear_pending_plasma_theme,
    load_pending_plasma_theme,
    load_theme_catalog,
)
from teksetup.updater import apply_self_update, check_for_update


def _run_cli(args: argparse.Namespace) -> int:
    sysinfo = detect_system()
    print(f"{__app_name__} v{__version__}")
    print(f"Detected: {sysinfo.summary_line}")
    print(f"Recommended preset: {sysinfo.recommended_preset}\n")

    if not args.no_update_check:
        update_info = check_for_update(timeout=4.0)
        if update_info is not None:
            print(
                f"[UPDATE] TekSetup v{update_info.latest} is available "
                f"(current: v{update_info.current})."
            )
            if not args.list and sys.stdin.isatty():
                try:
                    answer = input("Update TekSetup now and restart? [y/N]: ").strip().lower()
                except EOFError:
                    answer = ""
                if answer in ("y", "yes"):
                    ok, msg = apply_self_update(log_cb=print)
                    if ok:
                        print(msg)
                        print("Restarting TekSetup...\n")
                        os.execv(sys.executable, [sys.executable, *sys.argv])
                    print(f"[ERROR] Update failed: {msg}\n", file=sys.stderr)
            else:
                print()

    if args.list:
        print("Presets:")
        for pid, pdata in PRESETS.items():
            rec = " (recommended)" if pid == sysinfo.recommended_preset else ""
            print(f"  - {pid:<12} {pdata['label']}{rec}")
        print("\nTasks:")
        for cat in CATEGORIES:
            print(f"\n  [{cat}]")
            for t in TASKS:
                if t.category != cat:
                    continue
                status = ""
                if t.check_fn:
                    _, st = t.check_fn(sysinfo)
                    status = f" [{st}]"
                elif t.kde_only and not sysinfo.is_kde:
                    status = " [KDE Plasma 6 only]"
                print(f"    {t.id:<24} {t.name}{status}")
        print("\nPlasma 6 Themes (--theme):")
        for theme in load_theme_catalog():
            print(f"  - {theme['id']:<18} {theme['name']}")
        return 0

    if args.apply_pending_theme:
        pending = load_pending_plasma_theme()
        if not pending:
            clear_pending_plasma_theme()
            print("No staged KDE Plasma 6 theme found.")
            return 0
        task_ids = ["apply_plasma_theme"]
        options_override = {
            "selected_theme_id": pending.get("theme_id") or "custom",
            "theme_archive_path": pending.get("archive_path") or "",
            "wait_for_plasmashell": True,
        }
    elif args.tasks:
        task_ids = [tid.strip() for tid in args.tasks.split(",") if tid.strip()]
        unknown = [tid for tid in task_ids if tid not in TASK_BY_ID]
        if unknown:
            print(f"Error: unknown task ID(s): {', '.join(unknown)}", file=sys.stderr)
            return 2
        options_override = {}
    else:
        raw_ids = get_preset_tasks(args.preset or "auto", sysinfo)
        task_ids = []
        for tid in raw_ids:
            task = TASK_BY_ID[tid]
            if not args.force and task.check_fn is not None:
                already_done, status_msg = task.check_fn(sysinfo)
                if already_done:
                    print(f"[SKIP] {task.name} ({status_msg})")
                    continue
            task_ids.append(tid)
        if not task_ids:
            print("All tasks in this preset are already accomplished! (Use --force to re-run them.)")
            return 0
        options_override = {}

    needs_sudo = any(TASK_BY_ID[tid].needs_sudo for tid in task_ids)
    if needs_sudo and not args.dry_run and not CommandRunner.has_cached_sudo():
        print("Administrator privileges required. Running sudo -v ...")
        if os.system("sudo -v") != 0:
            print("sudo authentication failed.", file=sys.stderr)
            return 1

    options = {
        "fastfetch_on_terminal": not args.no_fastfetch_bashrc,
        "plasmadesign_git_dev": args.plasmadesign_git,
        "auto_install_drivers": args.auto_drivers,
        "kde_display_manager": args.kde_dm,
        "kde_include_x11": not args.no_kde_x11,
        "kde_sddm_hidpi": not args.no_sddm_hidpi,
        "selected_theme_id": "custom" if args.theme_archive else (args.theme or ""),
        "theme_archive_path": args.theme_archive or "",
        "dotfiles_source": args.dotfiles or "",
        "lanpulse_password": args.lanpulse_password,
        "lanpulse_autostart": not args.no_lanpulse_autostart,
        "lanpulse_enable_wol": not args.no_lanpulse_wol,
        **options_override,
    }

    runner = CommandRunner(log_cb=print, dry_run=args.dry_run)
    if needs_sudo and not args.dry_run:
        runner.start_sudo_keepalive()

    succeeded = 0
    failures: list[tuple[str, str]] = []
    try:
        for idx, tid in enumerate(task_ids, start=1):
            task = TASK_BY_ID[tid]
            print(f"\n--- [{idx}/{len(task_ids)}] {task.name} ---")
            try:
                task.runner(runner, sysinfo, options)
                succeeded += 1
                print(f"[OK] {task.name}")
            except Exception as exc:
                short_reason = summarize_error(exc)
                failures.append((task.name, short_reason))
                print(f"[ERROR] {task.name}: {short_reason}", file=sys.stderr)
    finally:
        runner.stop_sudo_keepalive()

    print(f"\n=== Finished: {succeeded} succeeded, {len(failures)} failed ===")
    if failures:
        print("Failed operations:")
        for task_name, reason in failures:
            print(f"  • {task_name}: {reason}")

    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="teksetup",
        description="Post-install Linux setup assistant for KDE Neon and Linux Mint.",
    )
    parser.add_argument("--version", action="version", version=f"{__app_name__} {__version__}")
    parser.add_argument("--cli", action="store_true", help="Run in terminal/CLI mode instead of GUI")
    parser.add_argument("--list", action="store_true", help="List available presets and tasks")
    parser.add_argument(
        "--preset",
        choices=["auto", *PRESETS.keys()],
        default="auto",
        help="Preset to execute in --cli mode (default: auto)",
    )
    parser.add_argument(
        "--tasks",
        help="Comma-separated list of specific task IDs to execute in --cli mode",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print planned actions without modifying the system",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-run preset tasks even if already installed/accomplished",
    )
    parser.add_argument("--plasmadesign-git", action="store_true", help="Install PlasmaDesign from git")
    parser.add_argument("--auto-drivers", action="store_true", help="Auto-install recommended drivers")
    parser.add_argument(
        "--kde-dm",
        choices=["auto", "plasmalogin", "sddm", "keep"],
        default="auto",
        help="Login manager for minimal KDE Plasma 6 install (default: auto)",
    )
    parser.add_argument(
        "--no-kde-x11",
        action="store_true",
        help="Omit optional Plasma X11 session packages even if available in APT",
    )
    parser.add_argument(
        "--no-sddm-hidpi",
        action="store_true",
        help="Do not write /etc/sddm.conf.d/hidpi.conf (2x SDDM login screen scaling)",
    )
    parser.add_argument("--no-fastfetch-bashrc", action="store_true", help="Don't add fastfetch to .bashrc")
    parser.add_argument(
        "--theme",
        help="Plasma 6 theme ID from catalog (e.g. aquamarine, citrine, emerald, ruby, sapphire)",
    )
    parser.add_argument("--theme-archive", help="Path to a custom PlasmaDesign portable .tar.gz theme archive")
    parser.add_argument("--dotfiles", help="Dotfiles git URL or local directory path")
    parser.add_argument(
        "--lanpulse-password",
        default=os.environ.get("LANPULSE_PAIR_PASSWORD", ""),
        help="Optional shared LanPulse pairing password (or set LANPULSE_PAIR_PASSWORD)",
    )
    parser.add_argument(
        "--no-lanpulse-autostart",
        action="store_true",
        help="Do not enable LanPulse tray autostart on login",
    )
    parser.add_argument(
        "--no-lanpulse-wol",
        action="store_true",
        help="Do not enable Wake-on-LAN during LanPulse Client installation",
    )
    parser.add_argument(
        "--apply-pending-theme",
        action="store_true",
        help="Apply a KDE Plasma 6 theme staged for first Plasma login",
    )
    parser.add_argument(
        "--no-update-check",
        action="store_true",
        help="Skip checking GitHub for a newer TekSetup version on startup",
    )

    args = parser.parse_args()

    if args.list or args.cli or not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return _run_cli(args)

    from teksetup.gui import launch_gui

    return launch_gui(
        skip_update_check=args.no_update_check,
        apply_pending_theme=args.apply_pending_theme,
    )


if __name__ == "__main__":
    raise SystemExit(main())
