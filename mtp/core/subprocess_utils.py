"""Subprocess helpers with stronger timeout cleanup semantics."""

from __future__ import annotations

import os
import signal
import subprocess
from collections.abc import Mapping, Sequence
from typing import Any


_NT_CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
_NT_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _merge_timeout_stream(
    primary: str | bytes | None,
    secondary: str | bytes | None,
) -> str | bytes | None:
    if primary in (None, "", b""):
        return secondary
    if secondary in (None, "", b""):
        return primary
    if isinstance(primary, bytes) and isinstance(secondary, str):
        secondary = secondary.encode("utf-8", errors="replace")
    elif isinstance(primary, str) and isinstance(secondary, bytes):
        secondary = secondary.decode("utf-8", errors="replace")
    return primary + secondary


def _windows_taskkill_tree(pid: int) -> None:
    # On Windows, Popen.terminate/kill only signal the direct child.
    # `taskkill /F /T /PID <pid>` walks the whole tree, killing grandchildren
    # (e.g. node.exe spawned by npx.cmd) that would otherwise keep stdout/stderr
    # pipes open and deadlock Popen.communicate() waiting for EOF.
    try:
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(pid)],
            check=False,
            capture_output=True,
            timeout=5.0,
            creationflags=_NT_CREATE_NO_WINDOW,
        )
    except (subprocess.TimeoutExpired, OSError):
        pass


def _terminate_process_tree(proc: subprocess.Popen[Any]) -> None:
    if proc.poll() is not None:
        return

    if os.name == "nt":
        _windows_taskkill_tree(proc.pid)
    else:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            return

    try:
        proc.wait(timeout=1.0)
        return
    except subprocess.TimeoutExpired:
        pass

    # taskkill /F is already the strongest on Windows; only Unix needs KILL.
    if os.name != "nt":
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            return

    try:
        proc.wait(timeout=1.0)
    except subprocess.TimeoutExpired:
        pass


def run_subprocess(
    command: str | Sequence[str],
    *,
    cwd: str | None = None,
    timeout: float | None = None,
    env: Mapping[str, str] | None = None,
    shell: bool = False,
    text: bool = True,
    capture_output: bool = True,
    input: str | bytes | None = None,
) -> subprocess.CompletedProcess[Any]:
    """Run a subprocess and ensure timeout cleanup kills the whole process tree."""

    popen_kwargs: dict[str, Any] = {
        "cwd": cwd,
        "env": dict(env) if env is not None else None,
        "shell": shell,
        "text": text,
        "stdin": subprocess.PIPE if input is not None else None,
    }
    if capture_output:
        popen_kwargs["stdout"] = subprocess.PIPE
        popen_kwargs["stderr"] = subprocess.PIPE

    if os.name == "nt":
        popen_kwargs["creationflags"] = _NT_CREATE_NEW_PROCESS_GROUP
    else:
        popen_kwargs["start_new_session"] = True

    proc = subprocess.Popen(command, **popen_kwargs)
    try:
        stdout, stderr = proc.communicate(input=input, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        _terminate_process_tree(proc)
        try:
            extra_out, extra_err = proc.communicate(timeout=2.0)
        except subprocess.TimeoutExpired:
            extra_out, extra_err = None, None
        raise subprocess.TimeoutExpired(
            cmd=exc.cmd,
            timeout=exc.timeout,
            output=_merge_timeout_stream(exc.output, extra_out),
            stderr=_merge_timeout_stream(exc.stderr, extra_err),
        ) from None

    return subprocess.CompletedProcess(
        args=proc.args,
        returncode=proc.returncode,
        stdout=stdout,
        stderr=stderr,
    )
