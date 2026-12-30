"""Command execution engine with streaming output, sudo handling, cancellation, and dry-run."""

from __future__ import annotations

import collections
import os
import re
import shlex
import subprocess
import threading
import time
import urllib.error
from typing import Callable, Iterable, Optional


_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_ERROR_LINE_RE = re.compile(
    r"(?:^|\b)("
    r"e:|error:|err:|fatal:|critical:|failed|failure|exception|"
    r"permission denied|not found|no such file|unable to|cannot |could not|"
    r"timed out|connection refused|temporary failure|checksum|mismatch|"
    r"unmet dependencies|broken packages|could not get lock|dpkg: error|"
    r"curl: \(\d+\)|flatpak:|pkcon:"
    r")",
    re.IGNORECASE,
)


def _truncate(text: str, max_len: int = 180) -> str:
    cleaned = " ".join(text.split())
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[: max_len - 1].rstrip() + "…"


def _extract_error_detail(lines: Iterable[str], max_len: int = 160) -> str:
    """Pick the most informative error line from recent command output."""
    cleaned: list[str] = []
    for raw in lines:
        stripped = _ANSI_ESCAPE_RE.sub("", raw).strip()
        if stripped:
            cleaned.append(stripped)
    if not cleaned:
        return ""
    for line in reversed(cleaned):
        if _ERROR_LINE_RE.search(line):
            return _truncate(line, max_len)
    return _truncate(cleaned[-1], max_len)


def _shorten_cmd(cmd_display: str, max_len: int = 64) -> str:
    """Shorten a shell command string for compact failure summaries."""
    text = " ".join(cmd_display.split())
    if text.startswith("sudo "):
        text = text[5:].lstrip()
    return _truncate(text, max_len)


class CancelledError(RuntimeError):
    """Raised when the user cancels a running setup job."""


class CommandFailedError(RuntimeError):
    """Raised when a subprocess exits with a non-zero status code."""

    def __init__(self, cmd_display: str, returncode: int, detail: str = "") -> None:
        self.cmd_display = cmd_display
        self.returncode = returncode
        self.detail = detail
        msg = f"Command failed (exit {returncode}): {cmd_display}"
        if detail:
            msg = f"{msg} — {detail}"
        super().__init__(msg)


def summarize_error(exc: Exception, max_len: int = 200) -> str:
    """Return a concise, single-line description of why a task failed."""
    if isinstance(exc, CommandFailedError):
        short_cmd = _shorten_cmd(exc.cmd_display)
        if exc.detail:
            text = f"{short_cmd} failed (exit {exc.returncode}): {exc.detail}"
        else:
            text = f"{short_cmd} failed with exit code {exc.returncode}"
    elif isinstance(exc, urllib.error.HTTPError):
        text = f"HTTP {exc.code} {exc.reason}"
        if getattr(exc, "url", None):
            text = f"{text} ({exc.url})"
    elif isinstance(exc, urllib.error.URLError):
        text = f"Network error: {exc.reason}"
    else:
        raw = str(exc).strip()
        first_line = next((ln.strip() for ln in raw.splitlines() if ln.strip()), "")
        text = first_line or exc.__class__.__name__
    return _truncate(text, max_len)


class CommandRunner:
    """Runs shell/process commands while streaming logs to a callback."""

    def __init__(
        self,
        log_cb: Callable[[str], None],
        dry_run: bool = False,
        cancel_event: Optional[threading.Event] = None,
    ) -> None:
        self.log_cb = log_cb
        self.dry_run = dry_run
        self.cancel_event = cancel_event or threading.Event()
        self._current_proc: Optional[subprocess.Popen[str]] = None
        self._sudo_keepalive_stop = threading.Event()
        self._sudo_keepalive_thread: Optional[threading.Thread] = None

    def log(self, message: str) -> None:
        self.log_cb(message)

    def check_cancelled(self) -> None:
        if self.cancel_event.is_set():
            raise CancelledError("Operation cancelled by user.")

    def cancel(self) -> None:
        self.cancel_event.set()
        proc = self._current_proc
        if proc and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass

    # --- Sudo credential helpers ---

    @staticmethod
    def has_cached_sudo() -> bool:
        try:
            res = subprocess.run(
                ["sudo", "-n", "true"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            )
            return res.returncode == 0
        except Exception:
            return False

    @staticmethod
    def validate_sudo_password(password: str) -> bool:
        try:
            res = subprocess.run(
                ["sudo", "-S", "-v"],
                input=password + "\n",
                text=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
            )
            return res.returncode == 0
        except Exception:
            return False

    def start_sudo_keepalive(self) -> None:
        if self.dry_run or self._sudo_keepalive_thread is not None:
            return
        self._sudo_keepalive_stop.clear()

        def _loop() -> None:
            while not self._sudo_keepalive_stop.wait(50):
                subprocess.run(
                    ["sudo", "-n", "-v"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )

        t = threading.Thread(target=_loop, daemon=True)
        t.start()
        self._sudo_keepalive_thread = t

    def stop_sudo_keepalive(self) -> None:
        self._sudo_keepalive_stop.set()
        self._sudo_keepalive_thread = None

    # --- Execution helpers ---

    def run(
        self,
        cmd: list[str] | str,
        *,
        sudo: bool = False,
        shell: bool = False,
        check: bool = True,
        env: Optional[dict[str, str]] = None,
        cwd: Optional[str] = None,
        redact_values: Optional[list[str]] = None,
    ) -> int:
        self.check_cancelled()

        run_env = os.environ.copy()
        run_env["DEBIAN_FRONTEND"] = "noninteractive"
        if env:
            run_env.update(env)

        if shell:
            assert isinstance(cmd, str)
            display = f"sudo bash -c {shlex.quote(cmd)}" if sudo else cmd
            exec_cmd: list[str] | str = (
                ["sudo", "-n", "env", "DEBIAN_FRONTEND=noninteractive", "bash", "-c", cmd]
                if sudo
                else ["bash", "-c", cmd]
            )
            use_shell = False
        else:
            assert isinstance(cmd, list)
            if sudo:
                exec_cmd = ["sudo", "-n", "env", "DEBIAN_FRONTEND=noninteractive", *cmd]
            else:
                exec_cmd = cmd
            display = " ".join(shlex.quote(arg) for arg in (["sudo", *cmd] if sudo else cmd))
            use_shell = False

        if redact_values:
            for secret in redact_values:
                if not secret:
                    continue
                quoted = shlex.quote(secret)
                if quoted in display:
                    display = display.replace(quoted, "********")
                if secret in display:
                    display = display.replace(secret, "********")

        if self.dry_run:
            self.log(f"[DRY RUN] $ {display}")
            return 0

        self.log(f"$ {display}")
        proc = subprocess.Popen(
            exec_cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            env=run_env,
            cwd=cwd,
            shell=use_shell,
        )
        self._current_proc = proc
        recent_lines: collections.deque[str] = collections.deque(maxlen=30)
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                clean_line = line.rstrip("\n")
                self.log(clean_line)
                if clean_line.strip():
                    recent_lines.append(clean_line)
                if self.cancel_event.is_set():
                    proc.terminate()
                    break
            rc = proc.wait()
        finally:
            self._current_proc = None

        self.check_cancelled()
        if check and rc != 0:
            detail = _extract_error_detail(recent_lines)
            raise CommandFailedError(display, rc, detail)
        return rc

    def capture(self, cmd: list[str], timeout: int = 10) -> tuple[int, str]:
        try:
            res = subprocess.run(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                timeout=timeout,
            )
            return res.returncode, res.stdout.strip()
        except Exception as exc:
            return 1, str(exc)
