"""Startup version check and safe git self-updater for TekSetup."""

from __future__ import annotations

from dataclasses import dataclass
import os
import re
import shutil
import subprocess
import urllib.request
from typing import Callable, Optional

from . import __repo_url__, __version__

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REMOTE_INIT_URL = "https://raw.githubusercontent.com/tekzel/TekSetup/main/teksetup/__init__.py"
_VERSION_RE = re.compile(r"""__version__\s*=\s*["']([^"']+)["']""")


@dataclass(frozen=True)
class UpdateInfo:
    current: str
    latest: str
    repo_url: str = __repo_url__


def parse_version(version_str: str) -> tuple[int, ...]:
    """Parse a semantic version string (e.g. '0.2.0', 'v1.3.2-rc1') into an integer tuple."""
    cleaned = version_str.strip().lstrip("vV")
    parts: list[int] = []
    for seg in cleaned.split("."):
        m = re.match(r"(\d+)", seg.strip())
        if not m:
            break
        parts.append(int(m.group(1)))
    return tuple(parts) if parts else (0,)


def is_newer_version(remote: str, local: str) -> bool:
    """Return True if remote semantic version is strictly greater than local."""
    r_parts = parse_version(remote)
    l_parts = parse_version(local)
    width = max(len(r_parts), len(l_parts))
    r_padded = r_parts + (0,) * (width - len(r_parts))
    l_padded = l_parts + (0,) * (width - len(l_parts))
    return r_padded > l_padded


def extract_version_from_source(source: str) -> Optional[str]:
    """Extract __version__ literal from teksetup/__init__.py source text."""
    match = _VERSION_RE.search(source)
    return match.group(1).strip() if match else None


def check_for_update(
    timeout: float = 5.0,
    *,
    current_version: Optional[str] = None,
    remote_url: str = REMOTE_INIT_URL,
) -> Optional[UpdateInfo]:
    """Check GitHub main branch for a newer TekSetup version. Returns None if up to date or offline."""
    if os.environ.get("TEKSETUP_NO_UPDATE_CHECK", "").strip().lower() in ("1", "true", "yes"):
        return None

    local_ver = current_version or __version__
    try:
        req = urllib.request.Request(
            remote_url,
            headers={
                "User-Agent": f"TekSetup/{local_ver} (+{__repo_url__})",
                "Cache-Control": "no-cache",
            },
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read(16 * 1024).decode("utf-8", errors="replace")
    except Exception:
        return None

    remote_ver = extract_version_from_source(body)
    if remote_ver and is_newer_version(remote_ver, local_ver):
        return UpdateInfo(current=local_ver, latest=remote_ver, repo_url=__repo_url__)
    return None


def _run_git(repo_root: str, args: list[str], timeout: int = 60) -> tuple[int, str]:
    res = subprocess.run(
        ["git", "-C", repo_root, *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=timeout,
    )
    return res.returncode, res.stdout.strip()


def apply_self_update(
    log_cb: Optional[Callable[[str], None]] = None,
    *,
    repo_root: str = REPO_ROOT,
    branch: str = "main",
) -> tuple[bool, str]:
    """Safely update a clean TekSetup git checkout from origin/<branch>."""

    def _emit(msg: str) -> None:
        if log_cb is not None:
            log_cb(msg)

    if not shutil.which("git"):
        return False, "git is not installed. Update manually with: curl -sL tekzel.github.io/s | bash"

    if not os.path.exists(os.path.join(repo_root, ".git")):
        return (
            False,
            "This TekSetup installation is not a git checkout. "
            "Update manually with: curl -sL tekzel.github.io/s | bash",
        )

    rc, status_out = _run_git(repo_root, ["status", "--porcelain"])
    if rc != 0:
        return False, f"Could not inspect git status: {status_out}"
    if status_out:
        return (
            False,
            "Uncommitted local changes detected in TekSetup directory. "
            "Commit or stash your changes before updating.",
        )

    is_shallow = os.path.isfile(os.path.join(repo_root, ".git", "shallow"))
    fetch_args = ["fetch", "origin", branch]
    if is_shallow:
        fetch_args.extend(["--depth", "1"])

    _emit(f"$ git -C {repo_root} {' '.join(fetch_args)}")
    rc, fetch_out = _run_git(repo_root, fetch_args)
    if fetch_out:
        _emit(fetch_out)
    if rc != 0:
        return False, f"git fetch failed: {fetch_out or f'exit {rc}'}"

    _emit(f"$ git -C {repo_root} merge --ff-only origin/{branch}")
    rc, merge_out = _run_git(repo_root, ["merge", "--ff-only", f"origin/{branch}"])
    if merge_out:
        _emit(merge_out)
    if rc != 0:
        # Clean shallow checkouts (from bootstrap.sh) can fail ff-only across truncated history
        _emit(f"Fast-forward merge not possible; resetting clean checkout to origin/{branch}...")
        rc, reset_out = _run_git(repo_root, ["reset", "--hard", f"origin/{branch}"])
        if reset_out:
            _emit(reset_out)
        if rc != 0:
            return False, f"git update failed: {reset_out or f'exit {rc}'}"

    init_path = os.path.join(repo_root, "teksetup", "__init__.py")
    new_ver = None
    if os.path.isfile(init_path):
        try:
            with open(init_path, "r", encoding="utf-8", errors="replace") as fh:
                new_ver = extract_version_from_source(fh.read())
        except OSError:
            pass

    if new_ver:
        return True, f"Updated TekSetup to v{new_ver}."
    return True, "Updated TekSetup successfully."
