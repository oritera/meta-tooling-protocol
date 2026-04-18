"""Job tools: start, read, wait, kill, and run.

All subprocess execution from inside a python_exec cell goes through the
``job_*`` family:

- :func:`job_start` — launch in the background, return handle immediately
- :func:`job_read` — read accumulated output (incremental or full) without blocking
- :func:`job_wait` — block until done / timeout
- :func:`job_kill` — terminate process tree
- :func:`job_run` — blocking shortcut: start + wait + cleanup in one call

Jobs are scoped per runtime Instance. Closing the Instance terminates all of
its jobs (process tree, on Windows via ``taskkill /F /T``). No cross-instance
access.
"""

from __future__ import annotations

import io
import os
import subprocess
import threading
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import IO, Any
from uuid import uuid4

from mtp.core.docgen import namespace, toolset, tool
from mtp.core.subprocess_utils import (
    _NT_CREATE_NEW_PROCESS_GROUP,
    _terminate_process_tree,
)
from mtp.runtime.runtime import Instance, get_instance

namespace("mtp")
toolset("job")


@dataclass
class Job:
    """In-process handle for a background command.

    The Popen is wrapped by two daemon reader threads that drain stdout/stderr
    into growable string buffers. Each read / wait / kill call is thread-safe
    via ``lock`` on the buffers.
    """

    job_id: str
    command: str
    proc: subprocess.Popen[str]
    started_at: float
    stdout_buf: io.StringIO = field(default_factory=io.StringIO)
    stderr_buf: io.StringIO = field(default_factory=io.StringIO)
    stdout_cursor: int = 0
    stderr_cursor: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock)
    reader_threads: list[threading.Thread] = field(default_factory=list)
    kill_timer: threading.Timer | None = None
    closed: bool = False

    # --- reader plumbing ---------------------------------------------------

    def _spawn_reader(self, stream: IO[str] | None, buf: io.StringIO) -> None:
        if stream is None:
            return

        def _drain() -> None:
            try:
                while True:
                    chunk = stream.readline()
                    if not chunk:
                        break
                    with self.lock:
                        buf.write(chunk)
            except (ValueError, OSError):
                # pipe closed mid-read; nothing to recover
                pass

        t = threading.Thread(
            target=_drain,
            name=f"job_reader_{self.job_id[:8]}",
            daemon=True,
        )
        t.start()
        self.reader_threads.append(t)

    def start_readers(self) -> None:
        self._spawn_reader(self.proc.stdout, self.stdout_buf)
        self._spawn_reader(self.proc.stderr, self.stderr_buf)

    # --- snapshots ---------------------------------------------------------

    def _snapshot(
        self,
        *,
        from_start: bool,
        nbytes: int | None,
    ) -> tuple[str, str, int, int]:
        with self.lock:
            full_out = self.stdout_buf.getvalue()
            full_err = self.stderr_buf.getvalue()
            cur_out = self.stdout_cursor
            cur_err = self.stderr_cursor
            if from_start:
                new_out, new_err = full_out, full_err
            else:
                new_out = full_out[cur_out:]
                new_err = full_err[cur_err:]
                self.stdout_cursor = len(full_out)
                self.stderr_cursor = len(full_err)
        if nbytes is not None and nbytes >= 0:
            new_out = new_out[-nbytes:]
            new_err = new_err[-nbytes:]
        return new_out, new_err, cur_out, cur_err

    def running(self) -> bool:
        return self.proc.poll() is None

    def returncode(self) -> int | None:
        return self.proc.poll()

    # --- lifecycle ---------------------------------------------------------

    def close(self) -> None:
        """Kill the process tree and let reader threads drain EOF."""
        if self.closed:
            return
        self.closed = True
        if self.kill_timer is not None:
            try:
                self.kill_timer.cancel()
            except Exception:
                pass
            self.kill_timer = None
        try:
            _terminate_process_tree(self.proc)
        except Exception:
            pass
        for stream in (self.proc.stdout, self.proc.stderr, self.proc.stdin):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
        for t in self.reader_threads:
            if t.is_alive():
                t.join(timeout=2.0)


def _current_instance_or_error() -> Instance:
    inst = get_instance()
    if inst is None:
        raise RuntimeError(
            "job_* tools must be called from within a python_exec cell "
            "(no active MTP instance)."
        )
    return inst


def _job_or_error(inst: Instance, job_id: str) -> Job:
    job = inst.get_job(job_id)
    if not isinstance(job, Job):
        raise KeyError(
            f"Unknown job id {job_id!r}. "
            f"Hint: job_start() returns a dict whose 'job_id' you pass here."
        )
    return job


def _env_dict(env: Mapping[str, str] | None) -> dict[str, str] | None:
    if env is None:
        return None
    return dict(env)


def _spawn_job(
    *,
    command: str | Sequence[str],
    cwd: str | None,
    env: Mapping[str, str] | None,
    shell: bool,
    text: bool,
    timeout: float | None,
    inst: Instance,
) -> Job:
    popen_kwargs: dict[str, Any] = {
        "cwd": cwd,
        "env": _env_dict(env),
        "shell": shell,
        "text": text,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "stdin": subprocess.DEVNULL,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = _NT_CREATE_NEW_PROCESS_GROUP
    else:
        popen_kwargs["start_new_session"] = True

    proc = subprocess.Popen(command, **popen_kwargs)
    job = Job(
        job_id=uuid4().hex,
        command=command if isinstance(command, str) else " ".join(str(p) for p in command),
        proc=proc,
        started_at=time.time(),
    )
    job.start_readers()
    inst.register_job(job)

    if timeout is not None and timeout > 0:
        timer = threading.Timer(float(timeout), job.close)
        timer.daemon = True
        job.kill_timer = timer
        timer.start()
    return job


@tool()
def job_start(
    command: str | Sequence[str],
    *,
    cwd: str | None = None,
    env: Mapping[str, str] | None = None,
    shell: bool = False,
    text: bool = True,
    timeout: float | None = None,
) -> dict[str, Any]:
    """Launch a command in the background and return a handle immediately.

    Use for long-running commands — builds, tests, servers, package installs,
    anything that streams output over seconds or minutes. Pair with
    :func:`job_read` to tail output, :func:`job_wait` to block for completion,
    or :func:`job_kill` to terminate early.

    Args:
        command: Command string (with ``shell=True``) or argv list.
        cwd: Working directory for the child process.
        env: Environment overrides (full environment dict if provided).
        shell: Run through the system shell.
        text: Decode stdout/stderr as text (default True).
        timeout: Optional wall-clock budget in seconds. When the timer fires
            the process tree is killed; the job handle stays queryable so you
            can still read buffered output and returncode. ``None`` means
            "run until done or until :func:`job_kill` is called".

    Returns:
        ``{"job_id": str, "pid": int, "command": str, "started_at": float}``.
    """
    inst = _current_instance_or_error()
    job = _spawn_job(
        command=command, cwd=cwd, env=env, shell=shell, text=text,
        timeout=timeout, inst=inst,
    )
    return {
        "job_id": job.job_id,
        "pid": job.proc.pid,
        "command": job.command,
        "started_at": job.started_at,
    }


@tool()
def job_read(
    job_id: str,
    *,
    from_start: bool = False,
    nbytes: int | None = None,
) -> dict[str, Any]:
    """Read accumulated output from a background job without blocking.

    Args:
        job_id: Handle returned by :func:`job_start`.
        from_start: When ``False`` (default), return output produced since the
            previous :func:`job_read` for this job (per-stream cursor). When
            ``True``, return everything from job start to now; the cursor is
            left untouched.
        nbytes: Optional cap on characters returned per stream (tail — latest
            N characters).

    Returns:
        ``{"job_id", "stdout", "stderr", "running", "returncode",
           "cursor": {"stdout", "stderr"}, "command", "started_at"}``.
    """
    inst = _current_instance_or_error()
    job = _job_or_error(inst, job_id)
    new_out, new_err, cur_out, cur_err = job._snapshot(
        from_start=from_start, nbytes=nbytes,
    )
    return {
        "job_id": job_id,
        "command": job.command,
        "started_at": job.started_at,
        "stdout": new_out,
        "stderr": new_err,
        "running": job.running(),
        "returncode": job.returncode(),
        "cursor": {"stdout": cur_out, "stderr": cur_err},
    }


@tool()
def job_wait(
    job_id: str,
    *,
    timeout: float | None = None,
) -> dict[str, Any]:
    """Block until the job exits or the timeout elapses.

    This call only *observes*; it does not kill. If the timeout fires before
    the job completes, the return shape shows ``running=True`` and
    ``returncode=None``; follow with :func:`job_kill` if you need termination.
    """
    inst = _current_instance_or_error()
    job = _job_or_error(inst, job_id)
    try:
        job.proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        pass
    if job.proc.poll() is not None:
        for t in job.reader_threads:
            t.join(timeout=1.0)
    new_out, new_err, cur_out, cur_err = job._snapshot(
        from_start=True, nbytes=None,
    )
    return {
        "job_id": job_id,
        "command": job.command,
        "started_at": job.started_at,
        "stdout": new_out,
        "stderr": new_err,
        "running": job.running(),
        "returncode": job.returncode(),
        "cursor": {"stdout": cur_out, "stderr": cur_err},
    }


@tool()
def job_kill(job_id: str) -> dict[str, Any]:
    """Terminate a background job and its entire process tree.

    Safe to call on an already-finished job (no-op). After this returns the
    job handle remains queryable via :func:`job_read` so you can still collect
    any output captured before termination.
    """
    inst = _current_instance_or_error()
    job = _job_or_error(inst, job_id)
    was_running = job.running()
    job.close()
    return {
        "job_id": job_id,
        "killed": was_running,
        "returncode": job.returncode(),
    }


@tool()
def job_run(
    command: str | Sequence[str],
    *,
    cwd: str | None = None,
    env: Mapping[str, str] | None = None,
    shell: bool = True,
    text: bool = True,
    timeout: float | None = 120.0,
) -> dict[str, Any]:
    """Run a command to completion and return its output (blocking shortcut).

    Equivalent to :func:`job_start` + :func:`job_wait` + cleanup, collapsed
    into a single call. Prefer this for short commands where you just want
    the final stdout / stderr / returncode; use :func:`job_start` when you
    need to observe output incrementally or want to do other work in parallel.

    Default ``shell=True`` so ``job_run("ls | wc -l")`` works out of the box.
    Default ``timeout=120`` seconds; on timeout the process tree is killed
    and this call returns with ``returncode=None`` and ``timed_out=True``
    (no exception raised).

    Returns:
        ``{"stdout": str, "stderr": str, "returncode": int | None,
           "timed_out": bool, "command": str}``.
    """
    inst = _current_instance_or_error()
    job = _spawn_job(
        command=command, cwd=cwd, env=env, shell=shell, text=text,
        timeout=None, inst=inst,
    )
    timed_out = False
    try:
        try:
            job.proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            job.close()
        # drain reader threads so buffers are up to date before snapshot
        for t in job.reader_threads:
            t.join(timeout=1.0)
        stdout, stderr, _, _ = job._snapshot(from_start=True, nbytes=None)
        return {
            "command": job.command,
            "stdout": stdout,
            "stderr": stderr,
            "returncode": job.returncode(),
            "timed_out": timed_out,
        }
    finally:
        # one-shot: always clean the handle from the instance registry
        job.close()
        inst.drop_job(job.job_id)
