"""Subprocess helpers with stronger timeout cleanup semantics."""

from __future__ import annotations

import os
import signal
import subprocess
from collections.abc import Mapping, Sequence
from typing import Any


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


def _terminate_process_tree(proc: subprocess.Popen[Any]) -> None:
    if proc.poll() is not None:
        return

    if os.name == "nt":
        try:
            proc.terminate()
        except ProcessLookupError:
            return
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

    if os.name == "nt":
        try:
            proc.kill()
        except ProcessLookupError:
            return
    else:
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
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        popen_kwargs["start_new_session"] = True

    proc = subprocess.Popen(command, **popen_kwargs)
    try:
        stdout, stderr = proc.communicate(input=input, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        _terminate_process_tree(proc)
        stdout, stderr = proc.communicate()
        raise subprocess.TimeoutExpired(
            cmd=exc.cmd,
            timeout=exc.timeout,
            output=_merge_timeout_stream(exc.output, stdout),
            stderr=_merge_timeout_stream(exc.stderr, stderr),
        ) from None

    return subprocess.CompletedProcess(
        args=proc.args,
        returncode=proc.returncode,
        stdout=stdout,
        stderr=stderr,
    )
