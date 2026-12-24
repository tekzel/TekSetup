"""Command execution engine with streaming output, sudo handling, cancellation, and dry-run."""

from __future__ import annotations

import os
import shlex
import subprocess
import threading
import time
from typing import Callable, Optional


class CancelledError(RuntimeError):
    """Raised when the user cancels a running setup job."""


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
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                self.log(line.rstrip("\n"))
                if self.cancel_event.is_set():
                    proc.terminate()
                    break
            rc = proc.wait()
        finally:
            self._current_proc = None

        self.check_cancelled()
        if check and rc != 0:
            raise RuntimeError(f"Command failed (exit {rc}): {display}")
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
