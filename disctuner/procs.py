"""Running external commands: hidden windows, streamed output, cancellation, and keeping the PC awake."""

from __future__ import annotations

import contextlib
import ctypes
import os
import queue
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Cancelled(Exception):
    """The user stopped the operation."""


class CancelToken:
    """Shared between the UI thread and the worker; stops the running child process."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self._lock = threading.Lock()
        self._proc: subprocess.Popen | None = None

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise Cancelled

    def sleep(self, seconds: float) -> None:
        """Wait, waking immediately (and raising Cancelled) if the token is cancelled."""
        if self._event.wait(seconds):
            raise Cancelled

    def cancel(self) -> None:
        with self._lock:
            self._event.set()
            if self._proc is not None and self._proc.poll() is None:
                self._proc.terminate()

    def _attach(self, proc: subprocess.Popen) -> None:
        with self._lock:
            self._proc = proc
            if self._event.is_set():
                proc.terminate()

    def _detach(self) -> None:
        with self._lock:
            self._proc = None


@dataclass(frozen=True)
class Completed:
    returncode: int
    lines: list[str]
    stdout: str = ""

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    def tail(self, count: int = 6) -> str:
        """The last few non-empty lines: where a failing tool says why."""
        return "\n".join([line for line in self.lines if line.strip()][-count:])


def python_exe() -> str:
    """A console Python for child processes: pythonw has no stdout to capture."""
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        console = exe.with_name("python.exe")
        if console.exists():
            return str(console)
    return str(exe)


def discprobe_command(*args: str) -> list[str]:
    # Flags, not environment variables: the bundled Python runs isolated and ignores PYTHON* variables.
    # -u because progress lines must arrive while the command runs.
    return [python_exe(), "-u", "-X", "utf8", "-m", "discprobe", *args]


def tool_env(discprobe_dir: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(discprobe_dir)  # for a source checkout under an ordinary Python
    env["DISCPROBE_PLAIN"] = "1"
    return env


@contextlib.contextmanager
def keep_awake():
    """Stop Windows from sleeping while this thread works: sleep in the middle of a burn ruins the disc."""
    if os.name != "nt":
        yield
        return
    continuous, system_required = 0x80000000, 0x00000001
    ctypes.windll.kernel32.SetThreadExecutionState(continuous | system_required)
    try:
        yield
    finally:
        ctypes.windll.kernel32.SetThreadExecutionState(continuous)


def powershell(script_args: Sequence[str]) -> list[str]:
    return ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", *script_args]


def run(
    cmd: Sequence[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: float | None = 120,
) -> Completed:
    """Run to completion without a console window and capture the output."""
    proc = subprocess.run(
        list(cmd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=cwd,
        env=env,
        timeout=timeout,
        stdin=subprocess.DEVNULL,
        creationflags=CREATE_NO_WINDOW,
    )
    return Completed(proc.returncode, (proc.stdout + proc.stderr).splitlines(), proc.stdout)


def stream(
    cmd: Sequence[str],
    token: CancelToken,
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    on_line: Callable[[str], None] | None = None,
    on_tick: Callable[[], None] | None = None,
    tick_s: float = 1.0,
    split_stderr: bool = False,
) -> Completed:
    """Run a command, feeding each output line to `on_line`.

    With `split_stderr`, `on_line` gets standard output only; standard error is still in the result.

    `on_tick` fires about every `tick_s` seconds even when the command is silent, so a UI
    can keep a clock running. Raises Cancelled if the token was cancelled.
    """
    token.raise_if_cancelled()
    proc = subprocess.Popen(
        list(cmd),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE if split_stderr else subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=cwd,
        env=env,
        creationflags=CREATE_NO_WINDOW,
    )
    token._attach(proc)

    # (line, is standard output); None marks the end of one pipe
    lines: queue.Queue[tuple[str, bool] | None] = queue.Queue()

    def pump(pipe, is_out: bool) -> None:
        for raw in pipe:
            lines.put((raw.rstrip("\r\n"), is_out))
        lines.put(None)

    pipes = [(proc.stdout, True)] + ([(proc.stderr, False)] if split_stderr else [])
    readers = [threading.Thread(target=pump, args=pipe, daemon=True) for pipe in pipes]
    for reader in readers:
        reader.start()

    open_pipes = len(pipes)
    collected: list[str] = []
    last_tick = time.monotonic()
    try:
        while True:
            try:
                item = lines.get(timeout=tick_s)
            except queue.Empty:
                pass
            else:
                if item is None:
                    open_pipes -= 1
                    if not open_pipes:
                        break
                    continue
                text, is_out = item
                collected.append(text)
                if on_line and is_out:
                    on_line(text)
            if on_tick and time.monotonic() - last_tick >= tick_s:
                last_tick = time.monotonic()
                on_tick()
        returncode = proc.wait()
    finally:
        token._detach()
        if proc.poll() is None:
            proc.kill()
        for reader, (pipe, _) in zip(readers, pipes, strict=True):
            reader.join(timeout=5)
            pipe.close()
    token.raise_if_cancelled()
    return Completed(returncode, collected)
