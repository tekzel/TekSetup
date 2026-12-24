"""Desktop, theme, shell, and dotfiles customization tasks."""

from __future__ import annotations

import os
import shutil
import tarfile
import tempfile
from typing import Any

from ..runner import CommandRunner
from ..system_info import SystemInfo

BASHRC_PATH = os.path.expanduser("~/.bashrc")
FISH_CONFIG_PATH = os.path.expanduser("~/.config/fish/config.fish")
MARKER_START = "# >>> TekSetup shell config >>>"
MARKER_END = "# <<< TekSetup shell config <<<"


def _upsert_marked_block(path: str, block: str, runner: CommandRunner) -> None:
    if runner.dry_run:
        runner.log(f"[DRY RUN] Update marker-guarded block in {path}:\n{block}")
        return

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    existing = ""
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            existing = fh.read()

    if MARKER_START in existing and MARKER_END in existing:
        before, rest = existing.split(MARKER_START, 1)
        _, after = rest.split(MARKER_END, 1)
        updated = before.rstrip("\n") + "\n\n" + block + after.lstrip("\n")
    else:
        sep = "\n\n" if existing and not existing.endswith("\n\n") else ""
        updated = existing + sep + block

    with open(path, "w", encoding="utf-8") as fh:
        fh.write(updated)


def check_shell_config(sysinfo: SystemInfo) -> tuple[bool, str]:
    configured: list[str] = []
    if os.path.isfile(BASHRC_PATH):
        with open(BASHRC_PATH, "r", encoding="utf-8", errors="replace") as fh:
            if MARKER_START in fh.read():
                configured.append("bash")
    if os.path.isfile(FISH_CONFIG_PATH):
        with open(FISH_CONFIG_PATH, "r", encoding="utf-8", errors="replace") as fh:
            if MARKER_START in fh.read():
                configured.append("fish")
    if configured:
        return True, f"Configured ({', '.join(configured)})"
    return False, "Not configured"


def check_stormy_night(sysinfo: SystemInfo) -> tuple[bool, str]:
    if not sysinfo.is_kde:
        return False, "KDE Plasma 6 only"
    scheme = os.path.expanduser("~/.local/share/color-schemes/StormyNight.colors")
    if os.path.isfile(scheme):
        return True, "Installed"
    return False, "Not installed"


def update_bash_config(runner: CommandRunner, options: dict[str, Any]) -> None:
    run_fastfetch = bool(options.get("fastfetch_on_terminal", True))

    lines = [
        MARKER_START,
        "# Ensure user-local binaries (e.g. agy) are on PATH",
        'if [ -d "$HOME/.local/bin" ] && [[ ":$PATH:" != *":$HOME/.local/bin:"* ]]; then',
        '    export PATH="$HOME/.local/bin:$PATH"',
        "fi",
        "# Initialize Starship prompt if installed",
        'if [[ $- == *i* ]] && command -v starship >/dev/null 2>&1; then',
        '    eval "$(starship init bash)"',
        "fi",
    ]
    if run_fastfetch:
        lines.extend(
            [
                "# Show fastfetch in interactive shells",
                'if [[ $- == *i* ]] && command -v fastfetch >/dev/null 2>&1; then',
                "    fastfetch",
                "    echo",
                "fi",
            ]
        )
    lines.append(MARKER_END)
    block = "\n".join(lines) + "\n"
    _upsert_marked_block(BASHRC_PATH, block, runner)
    if not runner.dry_run:
        runner.log(f"Updated {BASHRC_PATH} (PATH + starship hook + fastfetch={run_fastfetch}).")


def update_fish_config(runner: CommandRunner, options: dict[str, Any]) -> None:
    run_fastfetch = bool(options.get("fastfetch_on_terminal", True))

    lines = [
        MARKER_START,
        "if test -d \"$HOME/.local/bin\"",
        "    fish_add_path \"$HOME/.local/bin\"",
        "end",
        "if status is-interactive",
        "    set -g fish_greeting",
        "    if type -q starship",
        "        starship init fish | source",
        "    end",
    ]
    if run_fastfetch:
        lines.extend(
            [
                "    if type -q fastfetch",
                "        fastfetch",
                "        echo",
                "    end",
            ]
        )
    lines.extend(["end", MARKER_END])
    block = "\n".join(lines) + "\n"
    _upsert_marked_block(FISH_CONFIG_PATH, block, runner)
    if not runner.dry_run:
        runner.log(f"Updated {FISH_CONFIG_PATH} (PATH + starship hook + fastfetch={run_fastfetch}).")


def task_configure_shell(
    runner: CommandRunner, sysinfo: SystemInfo, options: dict[str, Any]
) -> None:
    update_bash_config(runner, options)
    if shutil.which("fish") or os.path.isdir(os.path.dirname(FISH_CONFIG_PATH)):
        update_fish_config(runner, options)


def task_apply_stormy_night(
    runner: CommandRunner, sysinfo: SystemInfo, options: dict[str, Any]
) -> None:
    if not sysinfo.is_kde and not runner.dry_run:
        runner.log("Skipping Stormy Night theme: current desktop is not KDE Plasma 6.")
        return

    custom_archive = (options.get("theme_archive_path") or "").strip()
    if custom_archive:
        archive_path = os.path.expanduser(custom_archive)
        if not os.path.isfile(archive_path) and not runner.dry_run:
            raise RuntimeError(f"Theme archive not found: {archive_path}")
        runner.log(f"Installing portable PlasmaDesign theme archive: {archive_path}")
        if runner.dry_run:
            runner.log(f"[DRY RUN] Extract {archive_path} and execute install.sh")
            return
        with tempfile.TemporaryDirectory(prefix="teksetup-theme-") as tmpdir:
            with tarfile.open(archive_path, "r:*") as tf:
                tf.extractall(tmpdir)
            install_sh = None
            for root, _, files in os.walk(tmpdir):
                if "install.sh" in files:
                    install_sh = os.path.join(root, "install.sh")
                    break
            if not install_sh:
                raise RuntimeError("No install.sh found inside theme archive.")
            runner.run(["bash", install_sh])
        return

    # 2. Try PlasmaDesign's built-in Stormy Night (Dark) preset via headless Python
    pd_candidates = [
        "/usr/share/plasmadesign",
        os.path.expanduser("~/Projects/PlasmaDesign"),
    ]
    pd_dir = next((d for d in pd_candidates if os.path.isfile(os.path.join(d, "theme_builder.py"))), None)
    if pd_dir:
        runner.log(f"Applying PlasmaDesign's 'Stormy Night (Dark)' preset using {pd_dir}...")
        py_snippet = (
            "import sys; sys.path.insert(0, sys.argv[1]); "
            "from theme_model import build_presets; "
            "from theme_builder import install_theme_to_host; "
            "presets = build_presets(); "
            "spec = presets.get('Stormy Night (Dark)') or next(iter(presets.values())); "
            "res = install_theme_to_host(spec, apply_now=True); "
            "print('Installed Stormy Night theme:', res.get('theme_name', 'Stormy Night'))"
        )
        runner.run(
            ["python3", "-c", py_snippet, pd_dir],
            env={"QT_QPA_PLATFORM": "offscreen"},
        )
        return

    # 3. Fallback: standalone StormyNightTheme installer script if present
    standalone = os.path.expanduser("~/Projects/StormyNightTheme/install_stormy_night.py")
    if os.path.isfile(standalone):
        runner.log(f"Running standalone Stormy Night installer: {standalone}")
        runner.run(["python3", standalone])
        return

    runner.log(
        "Stormy Night theme skipped: install PlasmaDesign first or specify a portable "
        "theme .tar.gz archive in Customization Options."
    )


def task_apply_dotfiles(
    runner: CommandRunner, sysinfo: SystemInfo, options: dict[str, Any]
) -> None:
    source = (options.get("dotfiles_source") or "").strip()
    if not source:
        runner.log("No dotfiles Git URL or local folder configured — skipping.")
        return

    if source.startswith(("http://", "https://", "git@")):
        dest = os.path.expanduser("~/Projects/dotfiles")
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        if os.path.isdir(os.path.join(dest, ".git")):
            runner.log(f"Updating dotfiles repo at {dest}...")
            runner.run(["git", "-C", dest, "pull", "--ff-only"])
        else:
            runner.log(f"Cloning dotfiles repo {source} -> {dest}...")
            runner.run(["git", "clone", source, dest])
        dot_dir = dest
    else:
        dot_dir = os.path.expanduser(source)
        if not os.path.isdir(dot_dir) and not runner.dry_run:
            raise RuntimeError(f"Dotfiles folder does not exist: {dot_dir}")

    if runner.dry_run:
        runner.log(f"[DRY RUN] Apply dotfiles from {dot_dir}")
        return

    for script_name in ("install.sh", "setup.sh", "bootstrap.sh"):
        candidate = os.path.join(dot_dir, script_name)
        if os.path.isfile(candidate):
            runner.log(f"Running dotfiles installer: {candidate}")
            runner.run(["bash", candidate], cwd=dot_dir)
            return

    # No install script: safely copy hidden dotfiles into $HOME (backing up originals)
    home = os.path.expanduser("~")
    copied = 0
    for entry in os.listdir(dot_dir):
        if entry in (".git", ".gitignore", ".gitmodules", ".DS_Store") or not entry.startswith("."):
            continue
        src = os.path.join(dot_dir, entry)
        dst = os.path.join(home, entry)
        if os.path.exists(dst) and not os.path.islink(dst):
            backup = dst + ".teksetup.bak"
            if not os.path.exists(backup):
                shutil.move(dst, backup)
                runner.log(f"Backed up {dst} -> {backup}")
        if os.path.isdir(src):
            shutil.copytree(src, dst, dirs_exist_ok=True)
        else:
            shutil.copy2(src, dst)
        copied += 1
        runner.log(f"Installed dotfile: {dst}")

    runner.log(f"Dotfiles applied ({copied} items).")
