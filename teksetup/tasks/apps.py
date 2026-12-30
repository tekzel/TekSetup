"""Application installation and removal tasks."""

from __future__ import annotations

import hashlib
import json
import os
import pwd
import shutil
import stat
import subprocess
import tarfile
import tempfile
import urllib.request
from typing import Any

from .. import __repo_url__, __version__
from ..runner import CommandRunner
from ..system_info import SystemInfo
from .system import ensure_libfuse2, task_enable_flathub

USER_AGENT = f"TekSetup/{__version__} (+{__repo_url__})"


def _http_json(url: str, timeout: int = 20) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _download_file(url: str, dest: str, runner: CommandRunner, timeout: int = 120) -> None:
    if runner.dry_run:
        runner.log(f"[DRY RUN] Download {url} -> {dest}")
        return
    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    runner.log(f"Downloading {url} ...")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    tmp_path = dest + ".part"
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(tmp_path, "wb") as out:
        total = int(resp.headers.get("Content-Length") or 0)
        downloaded = 0
        last_pct = -10
        while True:
            runner.check_cancelled()
            chunk = resp.read(256 * 1024)
            if not chunk:
                break
            out.write(chunk)
            downloaded += len(chunk)
            if total > 0:
                pct = int(downloaded * 100 / total)
                if pct >= last_pct + 20 or pct == 100:
                    last_pct = pct
                    mb_done = downloaded / (1024 * 1024)
                    mb_tot = total / (1024 * 1024)
                    runner.log(f"  ... {pct}% ({mb_done:.1f} / {mb_tot:.1f} MB)")
    os.replace(tmp_path, dest)


def _dpkg_installed(pkg: str) -> bool:
    try:
        res = subprocess.run(
            ["dpkg-query", "-W", "-f=${Status}", pkg],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        )
        return res.returncode == 0 and "install ok installed" in res.stdout
    except Exception:
        return False


def _flatpak_installed(app_id: str) -> bool:
    if not shutil.which("flatpak"):
        return False
    try:
        res = subprocess.run(
            ["flatpak", "info", app_id],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        return res.returncode == 0
    except Exception:
        return False


def _snap_installed(name: str) -> bool:
    if not shutil.which("snap"):
        return False
    try:
        res = subprocess.run(
            ["snap", "list", name],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        return res.returncode == 0
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Status detectors
# ---------------------------------------------------------------------------


def check_firefox_removed(sysinfo: SystemInfo) -> tuple[bool, str]:
    found: list[str] = []
    if _dpkg_installed("firefox") or _dpkg_installed("firefox-esr"):
        found.append("apt")
    if _snap_installed("firefox"):
        found.append("snap")
    if _flatpak_installed("org.mozilla.firefox"):
        found.append("flatpak")
    if found:
        return False, f"Installed ({', '.join(found)})"
    return True, "Already removed"


def check_floorp(sysinfo: SystemInfo) -> tuple[bool, str]:
    if _flatpak_installed("one.ablaze.floorp"):
        return True, "Installed (Flatpak)"
    if shutil.which("floorp"):
        return True, "Installed"
    return False, "Not installed"


def check_fastfetch(sysinfo: SystemInfo) -> tuple[bool, str]:
    if shutil.which("fastfetch"):
        try:
            ver = subprocess.check_output(
                ["fastfetch", "--version"], stderr=subprocess.DEVNULL, text=True, timeout=3
            ).strip()
            return True, f"Installed ({ver.split()[1] if len(ver.split()) > 1 else ver})"
        except Exception:
            return True, "Installed"
    return False, "Not installed"


def check_artcraft(sysinfo: SystemInfo) -> tuple[bool, str]:
    if _flatpak_installed("ai.storyteller.artcraft-launcher"):
        return True, "Installed (Flatpak)"
    return False, "Not installed"


def check_gearlever(sysinfo: SystemInfo) -> tuple[bool, str]:
    if _flatpak_installed("it.mijorus.gearlever"):
        return True, "Installed (Flatpak)"
    return False, "Not installed"


def check_pcloud(sysinfo: SystemInfo) -> tuple[bool, str]:
    app_dir = os.path.expanduser("~/AppImages")
    if os.path.isdir(app_dir):
        for name in os.listdir(app_dir):
            if "pcloud" in name.lower() and name.lower().endswith(".appimage"):
                return True, f"Installed ({name})"
    if shutil.which("pcloud"):
        return True, "Installed"
    return False, "Not installed"


def check_antigravity_app(sysinfo: SystemInfo) -> tuple[bool, str]:
    if _dpkg_installed("antigravity-app") or shutil.which("antigravity-app"):
        return True, "Installed (APT)"
    return False, "Not installed"


def check_antigravity_cli(sysinfo: SystemInfo) -> tuple[bool, str]:
    agy = shutil.which("agy") or os.path.expanduser("~/.local/bin/agy")
    if agy and os.path.isfile(agy) and os.access(agy, os.X_OK):
        return True, "Installed (~/.local/bin/agy)"
    return False, "Not installed"


def check_plasmadesign(sysinfo: SystemInfo) -> tuple[bool, str]:
    if _dpkg_installed("plasmadesign") or os.path.isfile("/usr/bin/plasmadesign"):
        return True, "Installed (.deb)"
    local_desktop = os.path.expanduser("~/.local/share/applications/org.tekzel.plasmadesign.desktop")
    if os.path.isfile(local_desktop):
        return True, "Installed (git/local)"
    return False, "Not installed"


def check_superfile(sysinfo: SystemInfo) -> tuple[bool, str]:
    spf = shutil.which("spf") or os.path.expanduser("~/.local/bin/spf")
    if spf and os.path.isfile(spf) and os.access(spf, os.X_OK):
        try:
            ver = subprocess.check_output(
                [spf, "--version"], stderr=subprocess.DEVNULL, text=True, timeout=3
            ).strip()
            parts = ver.split()
            return True, f"Installed ({parts[-1]})" if parts else "Installed"
        except Exception:
            return True, "Installed"
    return False, "Not installed"


def check_fish(sysinfo: SystemInfo) -> tuple[bool, str]:
    fish_bin = shutil.which("fish")
    if not fish_bin:
        return False, "Not installed"
    try:
        user_shell = pwd.getpwuid(os.getuid()).pw_shell
    except Exception:
        user_shell = os.environ.get("SHELL", "")
    if os.path.basename(user_shell) == "fish":
        return True, "Installed (default shell)"
    return False, "Installed (not default)"


def check_starship(sysinfo: SystemInfo) -> tuple[bool, str]:
    starship_bin = shutil.which("starship")
    if starship_bin:
        try:
            ver = subprocess.check_output(
                [starship_bin, "--version"], stderr=subprocess.DEVNULL, text=True, timeout=3
            ).strip()
            parts = ver.splitlines()[0].split()
            return True, f"Installed ({parts[1]})" if len(parts) > 1 else "Installed"
        except Exception:
            return True, "Installed"
    return False, "Not installed"


def check_jetbrains_nerd_font(sysinfo: SystemInfo) -> tuple[bool, str]:
    if shutil.which("fc-list"):
        try:
            out = subprocess.check_output(
                ["fc-list", ":", "family"], stderr=subprocess.DEVNULL, text=True, timeout=5
            )
            for line in out.splitlines():
                if "jetbrainsmono" in line.lower() and "nerd" in line.lower():
                    return True, "Installed"
        except Exception:
            pass
    font_dir = os.path.expanduser("~/.local/share/fonts/JetBrainsMonoNerdFont")
    if os.path.isdir(font_dir) and any(
        f.lower().endswith((".ttf", ".otf")) for f in os.listdir(font_dir)
    ):
        return True, "Installed"
    return False, "Not installed"


def check_timeshift(sysinfo: SystemInfo) -> tuple[bool, str]:
    if _dpkg_installed("timeshift") or shutil.which("timeshift"):
        try:
            out = subprocess.check_output(
                ["dpkg-query", "-W", "-f=${Version}", "timeshift"],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=3,
            ).strip()
            if out:
                ver = out.split("-")[0]
                return True, f"Installed ({ver})"
        except Exception:
            pass
        return True, "Installed"
    return False, "Not installed"


def check_micro(sysinfo: SystemInfo) -> tuple[bool, str]:
    micro_bin = shutil.which("micro")
    if micro_bin:
        try:
            out = subprocess.check_output(
                [micro_bin, "--version"], stderr=subprocess.DEVNULL, text=True, timeout=3
            ).strip()
            for line in out.splitlines():
                if line.lower().startswith("version:"):
                    return True, f"Installed ({line.split(':', 1)[1].strip()})"
        except Exception:
            pass
        return True, "Installed"
    return False, "Not installed"


def check_eza(sysinfo: SystemInfo) -> tuple[bool, str]:
    eza_bin = shutil.which("eza")
    if eza_bin:
        try:
            out = subprocess.check_output(
                [eza_bin, "--version"], stderr=subprocess.DEVNULL, text=True, timeout=3
            ).strip()
            for line in out.splitlines():
                if line.startswith("v"):
                    return True, f"Installed ({line.split()[0]})"
        except Exception:
            pass
        return True, "Installed"
    return False, "Not installed"


def check_konsole(sysinfo: SystemInfo) -> tuple[bool, str]:
    if _dpkg_installed("konsole") or shutil.which("konsole"):
        try:
            out = subprocess.check_output(
                ["konsole", "--version"], stderr=subprocess.DEVNULL, text=True, timeout=3
            ).strip()
            parts = out.split()
            if len(parts) >= 2:
                return True, f"Installed ({parts[-1]})"
        except Exception:
            pass
        return True, "Installed"
    return False, "Not installed"


# ---------------------------------------------------------------------------
# Task runners
# ---------------------------------------------------------------------------


def task_remove_firefox(
    runner: CommandRunner, sysinfo: SystemInfo, options: dict[str, Any]
) -> None:
    removed_any = False

    apt_candidates = ["firefox", "firefox-esr", "firefox-locale-en"]
    installed_apt = [p for p in apt_candidates if _dpkg_installed(p)]
    if installed_apt or runner.dry_run:
        pkgs = installed_apt if installed_apt else ["firefox", "firefox-esr"]
        runner.log(f"Removing Firefox APT packages: {', '.join(pkgs)}")
        runner.run(["apt-get", "purge", "-y", *pkgs], sudo=True, check=False)
        runner.run(["apt-get", "autoremove", "-y"], sudo=True, check=False)
        removed_any = True

    if _snap_installed("firefox"):
        runner.log("Removing Firefox Snap package...")
        runner.run(["snap", "remove", "--purge", "firefox"], sudo=True, check=False)
        removed_any = True

    if _flatpak_installed("org.mozilla.firefox"):
        runner.log("Removing Firefox Flatpak package...")
        runner.run(["flatpak", "uninstall", "-y", "org.mozilla.firefox"], check=False)
        removed_any = True

    if not removed_any:
        runner.log("Firefox is not installed on this machine — nothing to remove.")


def task_install_floorp(
    runner: CommandRunner, sysinfo: SystemInfo, options: dict[str, Any]
) -> None:
    task_enable_flathub(runner, sysinfo, options)
    runner.run(
        ["flatpak", "install", "-y", "--noninteractive", "flathub", "one.ablaze.floorp"],
        sudo=True,
    )
    if shutil.which("xdg-settings"):
        runner.log("Setting Floorp as default web browser...")
        runner.run(
            ["xdg-settings", "set", "default-web-browser", "one.ablaze.floorp.desktop"],
            check=False,
        )


def task_install_fastfetch(
    runner: CommandRunner, sysinfo: SystemInfo, options: dict[str, Any]
) -> None:
    # 1. Try direct apt if fastfetch is already in configured repos (e.g. Debian testing / Ubuntu 25+ / existing PPA)
    rc, _ = runner.capture(["apt-cache", "show", "fastfetch"])
    if rc == 0:
        runner.run(["apt-get", "update"], sudo=True)
        runner.run(["apt-get", "install", "-y", "fastfetch"], sudo=True)
        return

    # 2. On Ubuntu/Neon/Mint, prefer official fastfetch PPA if add-apt-repository exists
    if sysinfo.is_debian_based and shutil.which("add-apt-repository"):
        runner.log("Adding fastfetch PPA (ppa:zhangsongcui3371/fastfetch)...")
        rc_ppa = runner.run(
            ["add-apt-repository", "-y", "ppa:zhangsongcui3371/fastfetch"],
            sudo=True,
            check=False,
        )
        if rc_ppa == 0:
            runner.run(["apt-get", "update"], sudo=True)
            rc_inst = runner.run(["apt-get", "install", "-y", "fastfetch"], sudo=True, check=False)
            if rc_inst == 0:
                return

    # 3. Fallback: download latest .deb directly from GitHub Releases
    runner.log("Fetching latest fastfetch .deb from GitHub Releases...")
    if runner.dry_run:
        runner.log("[DRY RUN] Fetch fastfetch-linux-<arch>.deb from fastfetch-cli/fastfetch and apt-get install")
        return

    release = _http_json("https://api.github.com/repos/fastfetch-cli/fastfetch/releases/latest")
    ff_arch = "aarch64" if sysinfo.deb_arch == "arm64" else sysinfo.deb_arch
    target_suffix = f"linux-{ff_arch}.deb"
    asset_url = None
    asset_name = None
    for asset in release.get("assets", []):
        name = asset.get("name", "")
        if name.endswith(target_suffix) and "polyfilled" not in name:
            asset_url = asset.get("browser_download_url")
            asset_name = name
            break
    if not asset_url or not asset_name:
        raise RuntimeError(f"Could not find a fastfetch release asset matching *{target_suffix}")

    with tempfile.TemporaryDirectory(prefix="teksetup-fastfetch-") as tmpdir:
        deb_path = os.path.join(tmpdir, asset_name)
        _download_file(asset_url, deb_path, runner)
        runner.run(["apt-get", "install", "-y", deb_path], sudo=True)


def task_install_artcraft(
    runner: CommandRunner, sysinfo: SystemInfo, options: dict[str, Any]
) -> None:
    task_enable_flathub(runner, sysinfo, options)
    runner.log("Adding official ArtCraft OCI Flatpak repository...")
    runner.run(
        [
            "flatpak",
            "remote-add",
            "--user",
            "--if-not-exists",
            "artcraft-oci",
            "https://getartcraft.com/artcraft-oci.flatpakrepo",
        ]
    )
    runner.log("Installing ArtCraft Launcher...")
    runner.run(
        [
            "flatpak",
            "install",
            "--user",
            "-y",
            "--noninteractive",
            "artcraft-oci",
            "ai.storyteller.artcraft-launcher",
        ]
    )


def task_install_gearlever(
    runner: CommandRunner, sysinfo: SystemInfo, options: dict[str, Any]
) -> None:
    task_enable_flathub(runner, sysinfo, options)
    runner.run(
        ["flatpak", "install", "-y", "--noninteractive", "flathub", "it.mijorus.gearlever"],
        sudo=True,
    )


def task_install_pcloud(
    runner: CommandRunner, sysinfo: SystemInfo, options: dict[str, Any]
) -> None:
    ensure_libfuse2(runner)

    app_dir = os.path.expanduser("~/AppImages")
    target_path = os.path.join(app_dir, "pcloud.appimage")
    icons_dir = os.path.join(app_dir, ".icons")
    desktop_dir = os.path.expanduser("~/.local/share/applications")
    desktop_file = os.path.join(desktop_dir, "pcloud.desktop")

    if runner.dry_run:
        runner.log(
            "[DRY RUN] Query https://api.pcloud.com/getlastversion?os=ELECTRONV2, "
            f"download & verify SHA-512 -> {target_path}, write {desktop_file}"
        )
        return

    runner.log("Querying official pCloud release API...")
    meta = _http_json("https://api.pcloud.com/getlastversion?os=ELECTRONV2")
    files = meta.get("files") or []
    if not files:
        raise RuntimeError(f"Unexpected pCloud API response: {meta}")

    entry = files[0]
    dl_url = entry["url"]
    expected_sha512 = (entry.get("sha512") or "").lower()
    version = meta.get("version", "latest")
    runner.log(f"Found pCloud Drive v{version}")

    os.makedirs(app_dir, exist_ok=True)
    os.makedirs(icons_dir, exist_ok=True)
    os.makedirs(desktop_dir, exist_ok=True)

    _download_file(dl_url, target_path, runner)

    if expected_sha512:
        runner.log("Verifying SHA-512 checksum...")
        h = hashlib.sha512()
        with open(target_path, "rb") as fh:
            for block in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(block)
        actual = h.hexdigest().lower()
        if actual != expected_sha512:
            raise RuntimeError(
                f"pCloud AppImage SHA-512 mismatch!\n  Expected: {expected_sha512}\n  Got:      {actual}"
            )
        runner.log("SHA-512 verified OK.")

    mode = os.stat(target_path).st_mode
    os.chmod(target_path, mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    # Try extracting pCloud's bundled icon for a crisp launcher entry
    icon_dest = os.path.join(icons_dir, "pcloud.png")
    icon_entry = "cloud"
    try:
        with tempfile.TemporaryDirectory(prefix="teksetup-pcloud-icon-") as tmpdir:
            res = subprocess.run(
                [target_path, "--appimage-extract", "*.png"],
                cwd=tmpdir,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=30,
            )
            if res.returncode == 0:
                root = os.path.join(tmpdir, "squashfs-root")
                for root_dir, _, fnames in os.walk(root):
                    for fn in fnames:
                        if fn.lower().endswith(".png") and "pcloud" in fn.lower():
                            shutil.copy2(os.path.join(root_dir, fn), icon_dest)
                            icon_entry = icon_dest
                            break
                    if icon_entry == icon_dest:
                        break
    except Exception:
        pass

    desktop_content = f"""[Desktop Entry]
Type=Application
Name=pCloud Drive
Comment=pCloud Drive virtual cloud drive
Exec="{target_path}" %U
Icon={icon_entry}
Terminal=false
Categories=Network;FileTransfer;Utility;
StartupNotify=true
"""
    with open(desktop_file, "w", encoding="utf-8") as fh:
        fh.write(desktop_content)
    os.chmod(desktop_file, 0o644)

    if shutil.which("update-desktop-database"):
        runner.run(["update-desktop-database", desktop_dir], check=False)

    runner.log(f"pCloud Drive v{version} installed to {target_path}")


def task_install_antigravity_app(
    runner: CommandRunner, sysinfo: SystemInfo, options: dict[str, Any]
) -> None:
    runner.log("Configuring official Google Antigravity APT repository...")
    runner.run(["mkdir", "-p", "/etc/apt/keyrings"], sudo=True)
    runner.run(
        "curl -fsSL https://us-central1-apt.pkg.dev/doc/repo-signing-key.gpg "
        "| gpg --dearmor --yes -o /etc/apt/keyrings/antigravity-repo-key.gpg",
        sudo=True,
        shell=True,
    )
    repo_line = (
        "deb [signed-by=/etc/apt/keyrings/antigravity-repo-key.gpg] "
        "https://us-central1-apt.pkg.dev/projects/antigravity-auto-updater-dev/ "
        "antigravity-app-debian main"
    )
    runner.run(
        f"printf '%s\\n' '{repo_line}' > /etc/apt/sources.list.d/antigravity-app.list",
        sudo=True,
        shell=True,
    )
    runner.run(["apt-get", "update"], sudo=True)
    runner.run(["apt-get", "install", "-y", "antigravity-app"], sudo=True)


def task_install_antigravity_cli(
    runner: CommandRunner, sysinfo: SystemInfo, options: dict[str, Any]
) -> None:
    runner.log("Installing Google Antigravity CLI (agy)...")
    runner.run("curl -fsSL https://antigravity.google/cli/install.sh | bash", shell=True)


def task_install_plasmadesign(
    runner: CommandRunner, sysinfo: SystemInfo, options: dict[str, Any]
) -> None:
    prefer_git = bool(options.get("plasmadesign_git_dev", False))
    repo_slug = "tekzel/PlasmaDesign"

    if not prefer_git:
        runner.log(f"Checking GitHub Releases for {repo_slug} .deb package...")
        if runner.dry_run:
            runner.log(
                f"[DRY RUN] Fetch latest .deb from https://api.github.com/repos/{repo_slug}/releases/latest "
                "and install via apt-get (falling back to git clone + install-desktop.sh if no release exists)."
            )
            return

        deb_url = None
        deb_name = None
        try:
            release = _http_json(f"https://api.github.com/repos/{repo_slug}/releases/latest")
            for asset in release.get("assets", []):
                name = asset.get("name", "")
                if name.endswith(".deb"):
                    deb_url = asset.get("browser_download_url")
                    deb_name = name
                    break
        except Exception as exc:
            runner.log(f"No published GitHub Release .deb found yet ({exc}). Falling back to git install...")

        if deb_url and deb_name:
            with tempfile.TemporaryDirectory(prefix="teksetup-plasmadesign-") as tmpdir:
                deb_path = os.path.join(tmpdir, deb_name)
                _download_file(deb_url, deb_path, runner)
                runner.run(["apt-get", "update"], sudo=True)
                runner.run(["apt-get", "install", "-y", deb_path], sudo=True)
                runner.log(f"PlasmaDesign installed from {deb_name}!")
                return

    # Fallback or explicit developer git install
    projects_dir = os.path.expanduser("~/Projects")
    clone_dir = os.path.join(projects_dir, "PlasmaDesign")
    os.makedirs(projects_dir, exist_ok=True)

    # Ensure Qt bindings exist
    if not _dpkg_installed("python3-pyqt5") and not _dpkg_installed("python3-pyside6.qtcore"):
        runner.run(["apt-get", "update"], sudo=True)
        runner.run(["apt-get", "install", "-y", "python3-pyqt5"], sudo=True)

    if os.path.isdir(os.path.join(clone_dir, ".git")):
        runner.log(f"Updating existing PlasmaDesign clone at {clone_dir}...")
        runner.run(["git", "-C", clone_dir, "pull", "--ff-only"], check=False)
    else:
        runner.log(f"Cloning https://github.com/{repo_slug}.git into {clone_dir}...")
        runner.run(["git", "clone", f"https://github.com/{repo_slug}.git", clone_dir])

    installer = os.path.join(clone_dir, "install-desktop.sh")
    if os.path.isfile(installer) or runner.dry_run:
        runner.run(["bash", installer])
    runner.log("PlasmaDesign installed from GitHub repository.")


def task_install_superfile(
    runner: CommandRunner, sysinfo: SystemInfo, options: dict[str, Any]
) -> None:
    arch = sysinfo.deb_arch  # amd64 or arm64
    if arch not in ("amd64", "arm64"):
        raise RuntimeError(f"Unsupported architecture for Superfile: {sysinfo.arch}")

    runner.log("Fetching latest Superfile (spf) release from GitHub...")
    if runner.dry_run:
        runner.log(
            f"[DRY RUN] Query https://api.github.com/repos/yorukot/superfile/releases/latest, "
            f"download superfile-linux-v*-{arch}.tar.gz, install /usr/local/bin/spf"
        )
        return

    release = _http_json("https://api.github.com/repos/yorukot/superfile/releases/latest")
    tag = (release.get("tag_name") or "").lstrip("v")
    if not tag:
        raise RuntimeError("Could not determine latest Superfile version from GitHub API.")

    expected_suffix = f"linux-v{tag}-{arch}.tar.gz"
    asset_url = None
    for asset in release.get("assets", []):
        name = asset.get("name", "")
        if name.endswith(expected_suffix) or (f"linux-" in name and f"-{arch}.tar.gz" in name):
            asset_url = asset.get("browser_download_url")
            break
    if not asset_url:
        asset_url = (
            f"https://github.com/yorukot/superfile/releases/download/v{tag}/"
            f"superfile-linux-v{tag}-{arch}.tar.gz"
        )

    with tempfile.TemporaryDirectory(prefix="teksetup-superfile-") as tmpdir:
        tar_path = os.path.join(tmpdir, f"superfile-v{tag}.tar.gz")
        _download_file(asset_url, tar_path, runner)
        with tarfile.open(tar_path, "r:gz") as tf:
            tf.extractall(tmpdir)

        spf_bin = None
        for root, _, files in os.walk(tmpdir):
            if "spf" in files:
                spf_bin = os.path.join(root, "spf")
                break
        if not spf_bin:
            raise RuntimeError("Could not locate 'spf' binary inside Superfile archive.")

        runner.run(["install", "-m", "0755", spf_bin, "/usr/local/bin/spf"], sudo=True)
    runner.log(f"Superfile v{tag} installed to /usr/local/bin/spf (run 'spf').")


def task_install_fish(
    runner: CommandRunner, sysinfo: SystemInfo, options: dict[str, Any]
) -> None:
    if not shutil.which("fish"):
        runner.log("Installing fish shell via APT...")
        runner.run(["apt-get", "update"], sudo=True)
        runner.run(["apt-get", "install", "-y", "fish"], sudo=True)
    else:
        runner.log("fish shell is already installed.")

    fish_bin = shutil.which("fish") or "/usr/bin/fish"
    username = pwd.getpwuid(os.getuid()).pw_name
    current_shell = pwd.getpwuid(os.getuid()).pw_shell

    if current_shell != fish_bin:
        runner.log(f"Setting {fish_bin} as the default login shell for {username}...")
        runner.run(["chsh", "-s", fish_bin, username], sudo=True)
        runner.log("Default shell updated to fish (takes effect on next terminal/login).")
    else:
        runner.log(f"fish ({fish_bin}) is already the default login shell for {username}.")

    # Ensure config.fish has clean PATH, greeting, fastfetch, and starship hooks
    from .desktop import update_fish_config

    update_fish_config(runner, options)


def task_install_starship(
    runner: CommandRunner, sysinfo: SystemInfo, options: dict[str, Any]
) -> None:
    runner.log("Installing Starship prompt via official installer...")
    runner.run(
        "curl -fsSL https://starship.rs/install.sh | sh -s -- -y",
        sudo=True,
        shell=True,
    )

    from .desktop import update_bash_config, update_fish_config

    update_bash_config(runner, options)
    if shutil.which("fish") or os.path.isdir(os.path.expanduser("~/.config/fish")):
        update_fish_config(runner, options)
    runner.log("Starship installed and wired into shell configuration.")


def task_install_jetbrains_nerd_font(
    runner: CommandRunner, sysinfo: SystemInfo, options: dict[str, Any]
) -> None:
    font_url = "https://github.com/ryanoasis/nerd-fonts/releases/latest/download/JetBrainsMono.tar.xz"
    font_dir = os.path.expanduser("~/.local/share/fonts/JetBrainsMonoNerdFont")

    if runner.dry_run:
        runner.log(
            f"[DRY RUN] Download {font_url}, extract .ttf/.otf files -> {font_dir}, run fc-cache -f"
        )
        return

    with tempfile.TemporaryDirectory(prefix="teksetup-jbmono-") as tmpdir:
        archive_path = os.path.join(tmpdir, "JetBrainsMono.tar.xz")
        _download_file(font_url, archive_path, runner, timeout=180)
        runner.log(f"Extracting JetBrainsMono Nerd Font to {font_dir}...")
        os.makedirs(font_dir, exist_ok=True)
        count = 0
        with tarfile.open(archive_path, "r:xz") as tf:
            for member in tf.getmembers():
                if not member.isfile():
                    continue
                base = os.path.basename(member.name)
                if base.lower().endswith((".ttf", ".otf")):
                    src = tf.extractfile(member)
                    if src is not None:
                        with open(os.path.join(font_dir, base), "wb") as out:
                            shutil.copyfileobj(src, out)
                        count += 1

    runner.log(f"Installed {count} JetBrainsMono Nerd Font files.")
    if shutil.which("fc-cache"):
        runner.log("Refreshing font cache (fc-cache)...")
        runner.run(["fc-cache", "-f", os.path.expanduser("~/.local/share/fonts")], check=False)


def task_install_timeshift(
    runner: CommandRunner, sysinfo: SystemInfo, options: dict[str, Any]
) -> None:
    if _dpkg_installed("timeshift") and not runner.dry_run:
        runner.log("Timeshift is already installed.")
        return
    runner.log("Installing Timeshift system restore utility via APT...")
    runner.run(["apt-get", "update"], sudo=True)
    runner.run(["apt-get", "install", "-y", "timeshift"], sudo=True)


def task_install_micro(
    runner: CommandRunner, sysinfo: SystemInfo, options: dict[str, Any]
) -> None:
    if shutil.which("micro") and not runner.dry_run:
        runner.log("micro editor is already installed.")
        return
    runner.log("Installing micro terminal text editor via APT...")
    runner.run(["apt-get", "update"], sudo=True)
    runner.run(["apt-get", "install", "-y", "micro"], sudo=True)


def task_install_eza(
    runner: CommandRunner, sysinfo: SystemInfo, options: dict[str, Any]
) -> None:
    if shutil.which("eza") and not runner.dry_run:
        runner.log("eza is already installed.")
        return
    rc, _ = runner.capture(["apt-cache", "show", "eza"])
    if rc == 0 or runner.dry_run:
        runner.log("Installing eza (modern ls replacement) via APT...")
        runner.run(["apt-get", "update"], sudo=True)
        runner.run(["apt-get", "install", "-y", "eza"], sudo=True)
        return

    # Fallback for older Ubuntu/Mint releases without eza in stock repos
    runner.log("Adding official gierens APT repository for eza...")
    runner.run(["mkdir", "-p", "/etc/apt/keyrings"], sudo=True)
    runner.run(
        "wget -qO- https://raw.githubusercontent.com/eza-community/eza/main/deb.asc "
        "| gpg --dearmor --yes -o /etc/apt/keyrings/gierens.gpg",
        sudo=True,
        shell=True,
    )
    runner.run(
        'echo "deb [signed-by=/etc/apt/keyrings/gierens.gpg] http://deb.gierens.de stable main" '
        "> /etc/apt/sources.list.d/gierens.list",
        sudo=True,
        shell=True,
    )
    runner.run(["apt-get", "update"], sudo=True)
    runner.run(["apt-get", "install", "-y", "eza"], sudo=True)


def task_install_konsole(
    runner: CommandRunner, sysinfo: SystemInfo, options: dict[str, Any]
) -> None:
    if not shutil.which("konsole") or runner.dry_run:
        runner.log("Installing Konsole terminal emulator via APT...")
        runner.run(["apt-get", "update"], sudo=True)
        runner.run(["apt-get", "install", "-y", "konsole"], sudo=True)
    else:
        runner.log("Konsole is already installed.")

    # On Linux Mint / Cinnamon, make Konsole the default terminal emulator
    if sysinfo.is_mint or "cinnamon" in sysinfo.desktop_env.lower():
        if shutil.which("gsettings"):
            runner.log("Setting Konsole as Cinnamon's default terminal...")
            runner.run(
                [
                    "gsettings",
                    "set",
                    "org.cinnamon.desktop.default-applications.terminal",
                    "exec",
                    "konsole",
                ],
                check=False,
            )
    if shutil.which("update-alternatives") and (os.path.isfile("/usr/bin/konsole") or runner.dry_run):
        runner.run(
            ["update-alternatives", "--set", "x-terminal-emulator", "/usr/bin/konsole"],
            sudo=True,
            check=False,
        )


# ---------------------------------------------------------------------------
# LanPulse Client (enforced client mode + SSH & RDP detection/enablement)
# ---------------------------------------------------------------------------

LANPULSE_BOOTSTRAP_URL = "https://tekzel.github.io/lp"
LANPULSE_SRC_DIR = os.path.expanduser("~/.local/share/lanpulse-src")
LANPULSE_DESKTOP_FILE = os.path.expanduser(
    "~/.local/share/applications/org.tekzel.lanpulse.desktop"
)
LANPULSE_CONFIG_FILE = os.path.expanduser("~/.config/lanpulse/config.json")


def _lanpulse_agent_active() -> bool:
    if not shutil.which("systemctl"):
        return False
    try:
        res = subprocess.run(
            ["systemctl", "is-active", "--quiet", "lanpulse-agent.service"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        return res.returncode == 0
    except Exception:
        return False


def _read_lanpulse_role() -> str:
    if not os.path.isfile(LANPULSE_CONFIG_FILE):
        return "client"
    try:
        with open(LANPULSE_CONFIG_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        role = str(data.get("role", "")).strip().lower()
        return "server" if role == "server" else "client"
    except Exception:
        return "client"


def check_lanpulse(sysinfo: SystemInfo) -> tuple[bool, str]:
    desktop_exists = os.path.isfile(LANPULSE_DESKTOP_FILE)
    agent_active = _lanpulse_agent_active()
    if desktop_exists and agent_active:
        role = _read_lanpulse_role()
        return True, f"Installed ({role})"
    if desktop_exists or os.path.isdir(LANPULSE_SRC_DIR):
        return False, "Installed (agent inactive)"
    return False, "Not installed"


def _missing_lanpulse_apt_deps() -> list[str]:
    need_apt: list[str] = []
    if not shutil.which("curl"):
        need_apt.append("curl")
    if not shutil.which("git"):
        need_apt.append("git")
    for mod_check, pkg in (
        ("import dbus", "python3-dbus"),
        ("from gi.repository import GLib", "python3-gi"),
    ):
        try:
            res = subprocess.run(
                ["python3", "-c", mod_check],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
            if res.returncode != 0:
                need_apt.append(pkg)
        except Exception:
            need_apt.append(pkg)
    try:
        res_qt = subprocess.run(
            ["python3", "-c", "import PySide6.QtWidgets"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
        if res_qt.returncode != 0:
            res_qt5 = subprocess.run(
                ["python3", "-c", "import PyQt5.QtWidgets"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
            if res_qt5.returncode != 0:
                need_apt.append("python3-pyqt5")
    except Exception:
        need_apt.append("python3-pyqt5")
    return need_apt


def task_install_lanpulse(
    runner: CommandRunner, sysinfo: SystemInfo, options: dict[str, Any]
) -> None:
    password = (options.get("lanpulse_password") or "").strip()
    autostart = bool(options.get("lanpulse_autostart", True))
    enable_wol = bool(options.get("lanpulse_enable_wol", True))
    redact = [password] if password else None

    # 1. Pre-install missing bootstrap dependencies with TekSetup's own sudo context
    need_apt = _missing_lanpulse_apt_deps()
    if need_apt and sysinfo.has_apt:
        runner.log(f"Installing LanPulse prerequisite packages: {', '.join(need_apt)}")
        runner.run(["apt-get", "update"], sudo=True)
        runner.run(["apt-get", "install", "-y", *need_apt], sudo=True)

    # 2. Fetch/update LanPulse source via the GitHub Pages shortcut (no nested sudo, no tray start)
    runner.log(f"Downloading LanPulse via {LANPULSE_BOOTSTRAP_URL} ...")
    runner.run(
        f"curl -fsSL {LANPULSE_BOOTSTRAP_URL} | bash -s -- --help",
        shell=True,
    )

    services_script = os.path.join(LANPULSE_SRC_DIR, "scripts", "setup-client-services.sh")
    agent_script = os.path.join(LANPULSE_SRC_DIR, "install-agent.sh")
    desktop_script = os.path.join(LANPULSE_SRC_DIR, "install-desktop.sh")

    if not runner.dry_run:
        missing = [p for p in (services_script, agent_script, desktop_script) if not os.path.isfile(p)]
        if missing:
            raise RuntimeError(
                f"LanPulse download incomplete; missing required installer script(s): {', '.join(missing)}"
            )

    # 3. Enforced SSH & RDP detection/enablement (detach /dev/tty via setsid so Samba never blocks)
    runner.log("Checking and enabling SSH (SFTP) and RDP remote-access services...")
    if shutil.which("setsid") or runner.dry_run:
        services_cmd = [
            "setsid",
            "--wait",
            "bash",
            services_script,
            "--install-ssh",
            "--install-rdp",
        ]
    else:
        services_cmd = ["bash", services_script, "--install-ssh", "--install-rdp"]
    runner.run(services_cmd, sudo=True)

    # 4. Install headless systemd agent (+ optional WoL and shared pairing password)
    runner.log("Installing LanPulse agent service...")
    agent_cmd = ["bash", agent_script]
    if enable_wol:
        agent_cmd.append("--enable-wol")
    if password:
        agent_cmd.extend(["--password", password])
    runner.run(agent_cmd, sudo=True, redact_values=redact)

    # 5. Enforce client mode for the desktop companion tray app
    runner.log("Installing LanPulse desktop companion (enforced client mode)...")
    desktop_cmd = ["bash", desktop_script, "--role", "client"]
    if autostart:
        desktop_cmd.append("--autostart")
    if password:
        desktop_cmd.extend(["--password", password])
    runner.run(desktop_cmd, redact_values=redact)

    runner.log("LanPulse Client installed (client mode enforced, SSH & RDP checked/enabled).")
