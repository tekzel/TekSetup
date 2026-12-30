"""Desktop, theme, shell, bundled configs, and dotfiles customization tasks."""

from __future__ import annotations

import filecmp
import hashlib
import json
import os
import re
import shutil
import tarfile
import tempfile
import time
from typing import Any, Optional

from ..runner import CommandRunner
from ..system_info import SystemInfo, find_plasma_session_files
from .apps import _download_file

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
THEMES_DIR = os.path.join(REPO_ROOT, "themes")
THEMES_CATALOG_PATH = os.path.join(THEMES_DIR, "catalog.json")
BUNDLED_CONFIGS_DIR = os.path.join(REPO_ROOT, "configs")
THEME_CACHE_DIR = os.path.expanduser("~/.cache/teksetup/themes")
PENDING_THEME_STATE_PATH = os.path.expanduser("~/.cache/teksetup/pending_theme.json")
PENDING_THEME_AUTOSTART_PATH = os.path.expanduser(
    "~/.config/autostart/org.tekzel.teksetup-pending-theme.desktop"
)

BASHRC_PATH = os.path.expanduser("~/.bashrc")
FISH_CONFIG_PATH = os.path.expanduser("~/.config/fish/config.fish")
MARKER_START = "# >>> TekSetup shell config >>>"
MARKER_END = "# <<< TekSetup shell config <<<"


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest().lower()


def load_theme_catalog() -> list[dict[str, str]]:
    """Return available Plasma 6 themes from themes/catalog.json plus local themes/*.tar.gz."""
    entries: list[dict[str, str]] = []
    seen_filenames: set[str] = set()

    if os.path.isfile(THEMES_CATALOG_PATH):
        try:
            with open(THEMES_CATALOG_PATH, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            for item in data.get("themes", []):
                entry = {
                    "id": str(item.get("id", "")).strip(),
                    "name": str(item.get("name", "")).strip(),
                    "filename": str(item.get("filename", "")).strip(),
                    "url": str(item.get("url", "")).strip(),
                    "sha256": str(item.get("sha256", "")).strip().lower(),
                }
                if entry["id"] and entry["name"]:
                    entries.append(entry)
                    if entry["filename"]:
                        seen_filenames.add(entry["filename"])
        except Exception:
            pass

    if os.path.isdir(THEMES_DIR):
        for fname in sorted(os.listdir(THEMES_DIR)):
            if not fname.endswith((".tar.gz", ".tgz")) or fname in seen_filenames:
                continue
            stem = fname.replace(".tar.gz", "").replace(".tgz", "")
            pretty = stem.replace("_Plasma6_Theme", "").replace("_", " ").strip()
            tid = pretty.lower().replace(" ", "-")
            entries.append(
                {
                    "id": tid,
                    "name": f"{pretty} (Local)",
                    "filename": fname,
                    "url": "",
                    "sha256": "",
                    "local_path": os.path.join(THEMES_DIR, fname),
                }
            )

    return entries


def _bundled_config_pairs(sysinfo: SystemInfo) -> list[tuple[str, str]]:
    """Map TekSetup/configs/{config,local}/... files to ~/.config/... and ~/.local/..."""
    pairs: list[tuple[str, str]] = []
    if not os.path.isdir(BUNDLED_CONFIGS_DIR):
        return pairs

    home = os.path.expanduser("~")
    top_map = {
        "config": os.path.join(home, ".config"),
        "local": os.path.join(home, ".local"),
    }

    for folder_name, target_base in top_map.items():
        src_base = os.path.join(BUNDLED_CONFIGS_DIR, folder_name)
        if not os.path.isdir(src_base):
            continue
        for root, _, files in os.walk(src_base):
            for fname in sorted(files):
                src = os.path.join(root, fname)
                rel = os.path.relpath(src, src_base)
                dst = os.path.join(target_base, rel)
                pairs.append((src, dst))

    return pairs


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


# ---------------------------------------------------------------------------
# Status detectors
# ---------------------------------------------------------------------------


def check_shell_config(sysinfo: SystemInfo) -> tuple[bool, str]:
    configured: list[str] = []
    if os.path.isfile(BASHRC_PATH):
        with open(BASHRC_PATH, "r", encoding="utf-8", errors="replace") as fh:
            if MARKER_START in fh.read():
                configured.append("bash")
    if os.path.isfile(FISH_CONFIG_PATH):
        with open(FISH_CONFIG_PATH, "r", encoding="utf-8", errors="replace") as fh:
            content = fh.read()
            if MARKER_START in content or ("starship init fish" in content and "fish_add_path" in content):
                configured.append("fish")
    if configured:
        return True, f"Configured ({', '.join(configured)})"
    return False, "Not configured"


def check_bundled_configs(sysinfo: SystemInfo) -> tuple[bool, str]:
    pairs = _bundled_config_pairs(sysinfo)
    if not pairs:
        return False, "No bundled configs"
    matched = sum(1 for src, dst in pairs if os.path.isfile(dst) and filecmp.cmp(src, dst, shallow=False))
    total = len(pairs)
    if matched == total:
        return True, f"Synced ({matched}/{total} files)"
    if matched > 0:
        return False, f"Partial ({matched}/{total} files)"
    return False, f"Not installed ({total} files)"


def check_plasma_theme(
    sysinfo: SystemInfo,
    *,
    state_path: str = PENDING_THEME_STATE_PATH,
) -> tuple[bool, str]:
    pending = load_pending_plasma_theme(state_path=state_path)
    if pending:
        return False, f"Staged ({pending.get('theme_name') or pending.get('theme_id')})"
    themes = load_theme_catalog()
    if not sysinfo.is_kde:
        if sysinfo.plasma_apt is not None and sysinfo.plasma_apt.supported:
            return False, f"{len(themes)} themes (stages for Plasma login)" if themes else "Stages for Plasma login"
        return False, "KDE Plasma 6 only"
    return False, f"{len(themes)} themes available" if themes else "Ready"


# ---------------------------------------------------------------------------
# Shell configuration helpers & task
# ---------------------------------------------------------------------------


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
    # Avoid duplicating hooks if user already installed bundled config.fish with starship + PATH
    if os.path.isfile(FISH_CONFIG_PATH) and not runner.dry_run:
        with open(FISH_CONFIG_PATH, "r", encoding="utf-8", errors="replace") as fh:
            existing = fh.read()
        if (
            MARKER_START not in existing
            and "starship init fish" in existing
            and "$HOME/.local/bin" in existing
        ):
            runner.log(
                f"{FISH_CONFIG_PATH} already includes Starship and ~/.local/bin PATH — leaving intact."
            )
            return

    run_fastfetch = bool(options.get("fastfetch_on_terminal", True))

    lines = [
        MARKER_START,
        'if test -d "$HOME/.local/bin"',
        '    fish_add_path "$HOME/.local/bin"',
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


# ---------------------------------------------------------------------------
# Bundled Configs task
# ---------------------------------------------------------------------------


def task_install_bundled_configs(
    runner: CommandRunner, sysinfo: SystemInfo, options: dict[str, Any]
) -> None:
    pairs = _bundled_config_pairs(sysinfo)
    if not pairs:
        runner.log("No bundled configuration files found in TekSetup/configs.")
        return

    runner.log(f"Installing {len(pairs)} bundled configuration file(s) (fish, starship, Konsole)...")
    if runner.dry_run:
        for src, dst in pairs:
            runner.log(f"[DRY RUN] Copy {os.path.relpath(src, BUNDLED_CONFIGS_DIR)} -> {dst}")
        return

    copied = 0
    unchanged = 0
    for src, dst in pairs:
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        if os.path.isfile(dst) and filecmp.cmp(src, dst, shallow=False):
            unchanged += 1
            continue
        if os.path.exists(dst) and not os.path.islink(dst):
            backup = dst + ".teksetup.bak"
            if not os.path.exists(backup):
                shutil.copy2(dst, backup)
                runner.log(f"  Backed up existing {dst} -> {backup}")
        shutil.copy2(src, dst)
        copied += 1
        runner.log(f"  Installed {dst}")

    runner.log(f"Bundled configs complete: {copied} updated, {unchanged} already up to date.")


# ---------------------------------------------------------------------------
# Plasma 6 Theme Bundle task (dropdown / catalog / custom .tar.gz)
# ---------------------------------------------------------------------------


_WALLPAPER_APPLIED_RE = re.compile(
    r"Successfully set the wallpaper for all desktops to the image\s+(.+)$"
)
_SKIPPED_SDDM_RE = re.compile(
    r"Skipped SDDM login screen install\.\s*Run later with:\s*sudo\s+(.+)$"
)
_SKIPPED_PLASMALOGIN_RE = re.compile(
    r"Skipped Plasma Login Manager setup\.\s*Run later with:\s*sudo\s+(.+)$"
)


def _parse_skipped_login_theme_cmd(lines: list[str]) -> Optional[tuple[str, str, str]]:
    """Detect if theme install.sh skipped SDDM/PlasmaLogin setup due to no sudo TTY."""
    wallpaper = ""
    for line in lines:
        w_match = _WALLPAPER_APPLIED_RE.search(line.strip())
        if w_match:
            wallpaper = w_match.group(1).strip()

    for line in lines:
        stripped = line.strip()
        sddm_match = _SKIPPED_SDDM_RE.search(stripped)
        if sddm_match:
            return ("sddm", sddm_match.group(1).strip(), wallpaper)
        pl_match = _SKIPPED_PLASMALOGIN_RE.search(stripped)
        if pl_match:
            return ("plasmalogin", pl_match.group(1).strip(), wallpaper)

    return None


def _apply_skipped_login_theme(
    dm_kind: str, helper_path: str, wallpaper_path: str, runner: CommandRunner
) -> None:
    """Run skipped SDDM/PlasmaLogin theme helper directly from TekSetup with elevation."""
    label = "SDDM" if dm_kind == "sddm" else "Plasma Login Manager"
    if not os.path.isfile(helper_path):
        runner.log(
            f"Warning: {label} theme helper script not found at {helper_path}."
        )
        return

    cmd = ["bash", helper_path]
    if dm_kind == "plasmalogin":
        share_dir = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
        cmd.extend(["--share-dir", share_dir])
        if wallpaper_path and os.path.isfile(wallpaper_path):
            cmd.extend(["--wallpaper-file", wallpaper_path])

    if CommandRunner.has_cached_sudo():
        runner.log(f"Applying {label} login screen theme with elevated privileges...")
        runner.run(cmd, sudo=True)
    elif shutil.which("pkexec"):
        runner.log(
            f"Requesting graphical elevation (pkexec) to apply {label} login screen theme..."
        )
        runner.run(["pkexec", *cmd])
    else:
        runner.log(
            f"Warning: Could not elevate automatically for {label} login screen theme. "
            f"Run manually: sudo {helper_path}"
        )


def _install_theme_archive(archive_path: str, runner: CommandRunner) -> None:
    if runner.dry_run:
        runner.log(f"[DRY RUN] Extract {archive_path} and execute bundled install.sh")
        return

    if not os.path.isfile(archive_path):
        raise RuntimeError(f"Theme archive not found: {archive_path}")

    with tempfile.TemporaryDirectory(prefix="teksetup-theme-") as tmpdir:
        runner.log(f"Extracting {os.path.basename(archive_path)}...")
        with tarfile.open(archive_path, "r:*") as tf:
            tf.extractall(tmpdir)

        install_sh = None
        for root, _, files in os.walk(tmpdir):
            if "install.sh" in files:
                install_sh = os.path.join(root, "install.sh")
                break
        if not install_sh:
            raise RuntimeError(f"No install.sh found inside {archive_path}")

        runner.log("Running theme bundle install.sh...")
        captured_lines: list[str] = []
        orig_log_cb = runner.log_cb

        def _tee_log(msg: str) -> None:
            captured_lines.append(msg)
            orig_log_cb(msg)

        runner.log_cb = _tee_log
        try:
            runner.run(["bash", install_sh], cwd=os.path.dirname(install_sh))
        finally:
            runner.log_cb = orig_log_cb

        skipped = _parse_skipped_login_theme_cmd(captured_lines)
        if skipped is not None:
            _apply_skipped_login_theme(*skipped, runner)


def load_pending_plasma_theme(
    *, state_path: str = PENDING_THEME_STATE_PATH
) -> Optional[dict[str, str]]:
    """Load staged Plasma theme metadata if one was queued for first KDE Plasma login."""
    if not os.path.isfile(state_path):
        return None
    try:
        with open(state_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict):
            return None
        theme_id = str(data.get("theme_id", "")).strip()
        theme_name = str(data.get("theme_name", "")).strip()
        archive_path = str(data.get("archive_path", "")).strip()
        if not (theme_id or archive_path):
            return None
        return {
            "theme_id": theme_id,
            "theme_name": theme_name or theme_id or os.path.basename(archive_path),
            "archive_path": archive_path,
        }
    except Exception:
        return None


def clear_pending_plasma_theme(
    *,
    state_path: str = PENDING_THEME_STATE_PATH,
    autostart_path: str = PENDING_THEME_AUTOSTART_PATH,
) -> None:
    """Remove any staged Plasma theme state and one-shot KDE autostart entry."""
    for path in (state_path, autostart_path):
        try:
            if os.path.isfile(path):
                os.remove(path)
        except OSError:
            pass


def stage_pending_plasma_theme(
    theme_id: str,
    theme_name: str,
    archive_path: str,
    runner: CommandRunner,
    *,
    state_path: str = PENDING_THEME_STATE_PATH,
    autostart_path: str = PENDING_THEME_AUTOSTART_PATH,
) -> None:
    """Stage a pre-downloaded Plasma 6 theme to auto-apply via KDE-only XDG autostart."""
    if runner.dry_run:
        runner.log(
            f"[DRY RUN] Stage theme '{theme_name}' ({archive_path}) in {state_path} "
            f"and create KDE-only autostart {autostart_path}"
        )
        return

    os.makedirs(os.path.dirname(state_path), exist_ok=True)
    payload = {
        "theme_id": theme_id,
        "theme_name": theme_name,
        "archive_path": archive_path,
    }
    with open(state_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)

    os.makedirs(os.path.dirname(autostart_path), exist_ok=True)
    main_py = os.path.join(REPO_ROOT, "main.py")
    desktop_body = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=TekSetup — Apply Staged KDE Plasma Theme\n"
        "Comment=Applies the KDE Plasma 6 theme staged by TekSetup on first Plasma login\n"
        "OnlyShowIn=KDE;\n"
        f'Exec=python3 "{main_py}" --apply-pending-theme\n'
        f"Path={REPO_ROOT}\n"
        "Icon=org.tekzel.teksetup\n"
        "Terminal=false\n"
        "X-KDE-Autostart-Phase=2\n"
    )
    with open(autostart_path, "w", encoding="utf-8") as fh:
        fh.write(desktop_body)
    os.chmod(autostart_path, 0o644)


def wait_for_plasmashell(runner: CommandRunner, timeout: float = 20.0) -> bool:
    """Wait briefly after first KDE login until org.kde.plasmashell is responsive on D-Bus."""
    if runner.dry_run:
        return True

    probe_cmd: Optional[list[str]] = None
    if shutil.which("qdbus6"):
        probe_cmd = ["qdbus6", "org.kde.plasmashell", "/PlasmaShell"]
    elif shutil.which("qdbus"):
        probe_cmd = ["qdbus", "org.kde.plasmashell", "/PlasmaShell"]
    elif shutil.which("busctl"):
        probe_cmd = ["busctl", "--user", "status", "org.kde.plasmashell"]

    if probe_cmd is None:
        return True

    deadline = time.monotonic() + timeout
    announced = False
    while time.monotonic() < deadline:
        runner.check_cancelled()
        rc, _ = runner.capture(probe_cmd, timeout=3)
        if rc == 0:
            return True
        if not announced:
            runner.log("Waiting for KDE Plasma desktop shell (plasmashell) to finish starting...")
            announced = True
        time.sleep(1.0)
    return False


def _resolve_and_prepare_theme_archive(
    runner: CommandRunner, options: dict[str, Any]
) -> tuple[str, str, str]:
    """Resolve theme selection, download & verify SHA-256 if needed, and return (id, name, path)."""
    selected_id = (options.get("selected_theme_id") or "").strip()
    custom_archive = (options.get("theme_archive_path") or "").strip()

    # 1. Explicit custom archive path
    if selected_id == "custom" or (not selected_id and custom_archive):
        if not custom_archive:
            raise RuntimeError("Custom theme selected, but no .tar.gz file path was provided.")
        expanded = os.path.expanduser(custom_archive)
        if not runner.dry_run and not os.path.isfile(expanded):
            raise RuntimeError(f"Theme archive not found: {expanded}")
        return "custom", os.path.basename(expanded), expanded

    # 2. Catalog / local themes lookup
    catalog = load_theme_catalog()
    if not catalog:
        raise RuntimeError("No themes found in TekSetup/themes/catalog.json.")

    entry = None
    if selected_id:
        for item in catalog:
            if item["id"] == selected_id or item["name"].lower() == selected_id.lower():
                entry = item
                break
        if entry is None:
            expanded = os.path.expanduser(selected_id)
            if os.path.isfile(expanded):
                return "custom", os.path.basename(expanded), expanded
            raise RuntimeError(
                f"Unknown theme '{selected_id}'. Available: {', '.join(i['id'] for i in catalog)}"
            )
    else:
        entry = catalog[0]

    runner.log(f"Selected KDE Plasma 6 theme: {entry['name']}")

    # Use local file in TekSetup/themes/ if present
    local_candidate = entry.get("local_path") or (
        os.path.join(THEMES_DIR, entry["filename"]) if entry.get("filename") else ""
    )
    if local_candidate and os.path.isfile(local_candidate):
        return entry["id"], entry["name"], local_candidate

    # Otherwise download on demand from GitHub Release with SHA-256 verification & local cache
    url = entry.get("url", "")
    if not url:
        raise RuntimeError(f"Theme '{entry['name']}' has no local file or download URL.")

    filename = entry.get("filename") or f"{entry['id']}.tar.gz"
    cached_path = os.path.join(THEME_CACHE_DIR, filename)
    expected_sha = entry.get("sha256", "")

    if runner.dry_run:
        runner.log(f"[DRY RUN] Download {url} -> {cached_path} and verify SHA-256")
        return entry["id"], entry["name"], cached_path

    need_download = True
    if os.path.isfile(cached_path):
        if not expected_sha or _sha256_file(cached_path) == expected_sha:
            runner.log(f"Using cached theme archive: {cached_path}")
            need_download = False

    if need_download:
        os.makedirs(THEME_CACHE_DIR, exist_ok=True)
        _download_file(url, cached_path, runner)
        if expected_sha:
            runner.log("Verifying SHA-256 checksum...")
            actual = _sha256_file(cached_path)
            if actual != expected_sha:
                os.remove(cached_path)
                raise RuntimeError(
                    f"Theme checksum mismatch for {filename}!\n  Expected: {expected_sha}\n  Got:      {actual}"
                )
            runner.log("SHA-256 verified OK.")

    return entry["id"], entry["name"], cached_path


def task_apply_plasma_theme(
    runner: CommandRunner, sysinfo: SystemInfo, options: dict[str, Any]
) -> None:
    if not sysinfo.is_running_kde and not runner.dry_run:
        # Check dynamically if Plasma 6 exists on disk (e.g. just installed earlier in this run)
        plasma_on_disk = sysinfo.has_plasma6 or bool(find_plasma_session_files())
        if not plasma_on_disk:
            runner.log(
                "Skipping KDE Plasma 6 theme: KDE Plasma 6 is not installed on this system."
            )
            return

        theme_id, theme_name, archive_path = _resolve_and_prepare_theme_archive(runner, options)
        stage_pending_plasma_theme(theme_id, theme_name, archive_path, runner)
        runner.log(
            f"Staged KDE Plasma 6 theme '{theme_name}' for automatic setup on your first "
            f"KDE Plasma login ({PENDING_THEME_AUTOSTART_PATH}). "
            "Reboot and select the Plasma session — TekSetup will launch automatically to finish applying it."
        )
        return

    theme_id, theme_name, archive_path = _resolve_and_prepare_theme_archive(runner, options)

    if runner.dry_run and not sysinfo.is_running_kde:
        stage_pending_plasma_theme(theme_id, theme_name, archive_path, runner)
        return

    if options.get("wait_for_plasmashell"):
        wait_for_plasmashell(runner)

    _install_theme_archive(archive_path, runner)
    if not runner.dry_run:
        clear_pending_plasma_theme()


# ---------------------------------------------------------------------------
# Custom external dotfiles importer
# ---------------------------------------------------------------------------


def task_apply_dotfiles(
    runner: CommandRunner, sysinfo: SystemInfo, options: dict[str, Any]
) -> None:
    source = (options.get("dotfiles_source") or "").strip()
    if not source:
        runner.log("No custom dotfiles Git URL or local folder configured — skipping.")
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
