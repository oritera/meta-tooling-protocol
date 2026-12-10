"""Unified async job runtime.

A *job* is an in-memory asynchronous task with one type: :class:`Job`.
Every function below either returns a :class:`Job` (the same live instance
from the process-level registry, shared by reference) or operates on one
by id/alias.

Targets are callables (sync or async). The scheduler picks the path:
- ``asyncio.iscoroutinefunction(target)`` → native ``asyncio.Task`` on
  the shared bg event loop (``mtp.core.aio._get_bg_loop``).
- otherwise → ``asyncio.to_thread(target, *args)`` — threadpool + automatic
  ContextVar propagation so ``job_emit()`` works inside the thread.

Shell commands are not a special backend. Wrap them via :func:`shell`,
which returns an async callable that streams stdout/stderr as
``{"stream": "stdout"|"stderr", "chunk": str}`` events through
``job_emit``.

Public API (7 functions + 1 type):

    Job                                                   — the live handle
    job_start(target, *args, **opts)      -> Job          — schedule
    job_get(id_or_alias)                  -> Job          — registry lookup
    job_wait(id_or_alias, *, timeout)     -> Job          — block for completion
    job_cancel(id_or_alias)               -> Job          — cancel + return
    job_list(*, done=True)                -> list[Job]    — all jobs
    job_emit(value)                       -> None         — from inside a body
    shell(cmd, *, env=None)               -> Callable     — shell-as-callable helper

All sync-facing functions dispatch their async work onto
:func:`mtp.core.aio._get_bg_loop` via ``loop.call_soon_threadsafe`` or
``_submit_to_loop``.
"""

from __future__ import annotations

import asyncio
import atexit
import contextlib
import inspect
import os
import subprocess
import threading
import time
from contextvars import ContextVar
from typing import Any, Callable, Mapping, Optional
from uuid import uuid4

from mtp.core.aio import _get_bg_loop, _submit_to_loop
from mtp.core.docgen import namespace, toolset, tool
from mtp.runtime.io import Job
from mtp.runtime.runtime import Instance, get_instance

_NT_CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
_NT_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _windows_taskkill_tree(pid: int) -> None:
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

namespace("mtp")
toolset("job")


# ── constants ──────────────────────────────────────────────────────────

MAX_CONCURRENT_JOBS: int = 64
DEFAULT_MAX_RUNTIME: float = 600.0


# ── exceptions ─────────────────────────────────────────────────────────


class JobIdConflictError(ValueError):
    """Raised when job_start(id=...) is called with an alias already in use."""


class JobLimitExceeded(RuntimeError):
    """Raised by job_start() when MAX_CONCURRENT_JOBS running jobs exist."""


# ── ContextVar for job_emit scoping ────────────────────────────────────

_current_job: ContextVar["Job | None"] = ContextVar("_mtp_current_job", default=None)


# ── module-level registry ──────────────────────────────────────────────

_jobs: dict[str, Job] = {}
_jobs_lock = threading.Lock()
_atexit_registered = False


def _register_atexit_once() -> None:
    global _atexit_registered
    if _atexit_registered:
        return
    _atexit_registered = True
    atexit.register(_cleanup_all_jobs)


def _cleanup_all_jobs() -> None:
    """Best-effort cancel every live job. Called at process exit."""
    with _jobs_lock:
        jobs = list(_jobs.values())
    for job in jobs:
        if not job.running:
            continue
        task = job._task
        if task is not None and not task.done():
            with contextlib.suppress(Exception):
                task.get_loop().call_soon_threadsafe(task.cancel)


def _count_running() -> int:
    with _jobs_lock:
        return sum(1 for j in _jobs.values() if j.running)


def _alias_in_use(alias: str) -> bool:
    with _jobs_lock:
        for job in _jobs.values():
            if job.alias == alias and job.running:
                return True
    return False


def _register(job: Job) -> None:
    with _jobs_lock:
        _jobs[job.job_id] = job


def _unregister(job_id: str) -> None:
    with _jobs_lock:
        _jobs.pop(job_id, None)


def _resolve(job_id_or_alias: str) -> Job:
    """Look up by uuid first; fall back to alias."""
    with _jobs_lock:
        hit = _jobs.get(job_id_or_alias)
        if hit is not None:
            return hit
        for job in _jobs.values():
            if job.alias == job_id_or_alias:
                return job
    raise KeyError(
        f"No job with id or alias {job_id_or_alias!r}. "
        f"Use job_list() to inspect existing jobs."
    )


def _require_instance() -> Instance:
    inst = get_instance()
    if inst is None:
        raise RuntimeError(
            "job_* tools must be called from within a python_exec cell "
            "(no active MTP instance)."
        )
    return inst


def _guard_not_on_bg_loop(fn_name: str) -> None:
    """Raise if the caller is running on the bg event loop.

    Sync-blocking job functions (``job_wait``, ``job_cancel``) submit work to
    the bg loop and block the calling thread for the result. If called from
    within a running async job body (which runs on the bg loop itself), the
    submitted callback can never fire — classic deadlock. Catch it early
    with an actionable error.
    """
    try:
        running = asyncio.get_running_loop()
    except RuntimeError:
        return
    if running is _get_bg_loop():
        raise RuntimeError(
            f"{fn_name}() cannot be called from inside an async job body — "
            f"it would deadlock the shared background event loop. "
            f"Restructure to await the target Task directly, or call {fn_name} "
            f"from a sync context (a python_exec cell or a backend='sync' job)."
        )


# ── shell helper ───────────────────────────────────────────────────────


def _kill_async_process_tree(proc: asyncio.subprocess.Process) -> None:
    """Terminate an asyncio subprocess and its descendants. Sync, best-effort."""
    if proc.returncode is not None:
        return
    if os.name == "nt":
        _windows_taskkill_tree(proc.pid)
    else:
        import signal as _signal
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, _signal.SIGTERM)


async def _drain_to_emit(
    reader: asyncio.StreamReader | None,
    stream_name: str,
) -> None:
    if reader is None:
        return
    while True:
        chunk = await reader.read(65536)
        if not chunk:
            return
        text = chunk.decode("utf-8", errors="replace")
        _emit_to_current_job({"stream": stream_name, "chunk": text})


def shell(cmd: str, *, env: Optional[Mapping[str, str]] = None) -> Callable:
    """Return an async callable that runs *cmd* as a shell command.

    Stdout and stderr are streamed through :func:`job_emit` as structured
    events:

        {"stream": "stdout", "chunk": "..."}
        {"stream": "stderr", "chunk": "..."}

    On clean exit the callable returns ``{"returncode": int}`` (this
    becomes :attr:`Job.result`). On cancellation, the whole process tree
    is terminated.

    To collect stdout from a completed shell job::

        job = job_start(shell("ls | wc -l"))
        job_wait(job.job_id)
        stdout = "".join(e["chunk"] for e in job.progress
                         if e.get("stream") == "stdout")
    """
    merged_env = ({**os.environ, **env} if env is not None else None)

    async def _shell_runner() -> dict[str, int]:
        popen_kwargs: dict[str, Any] = {}
        if merged_env is not None:
            popen_kwargs["env"] = merged_env
        if os.name == "nt":
            popen_kwargs["creationflags"] = _NT_CREATE_NEW_PROCESS_GROUP
        else:
            popen_kwargs["start_new_session"] = True

        proc = await asyncio.create_subprocess_shell(
            cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            stdin=asyncio.subprocess.DEVNULL,
            **popen_kwargs,
        )
        try:
            await asyncio.gather(
                _drain_to_emit(proc.stdout, "stdout"),
                _drain_to_emit(proc.stderr, "stderr"),
                proc.wait(),
            )
        except asyncio.CancelledError:
            _kill_async_process_tree(proc)
            with contextlib.suppress(asyncio.TimeoutError, asyncio.CancelledError):
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            raise
        return {"returncode": int(proc.returncode or 0)}

    display = cmd if len(cmd) <= 40 else cmd[:37] + "..."
    _shell_runner.__name__ = f"shell({display})"
    _shell_runner._job_kind = "shell"  # type: ignore[attr-defined]
    return _shell_runner


# ── job_emit ───────────────────────────────────────────────────────────


def _emit_to_current_job(value: Any) -> None:
    job = _current_job.get()
    if job is None:
        raise RuntimeError(
            "job_emit() must be called from inside a job body "
            "(target scheduled by job_start)."
        )
    with job._progress_lock:
        job.progress.append(value)


@tool()
def job_emit(value: Any) -> None:
    """Append a value to the current job's progress list.

    Must be called from inside a running job body (callable scheduled by
    :func:`job_start`). Looks up the current :class:`Job` via a ContextVar
    — ``asyncio.to_thread`` propagates context automatically, so this
    works inside both native async tasks and threadpool tasks.

    ``value`` is appended **by reference** — no copy, no coercion. Dicts,
    dataclasses, numpy arrays, custom objects round-trip unchanged via
    :func:`job_get` / :attr:`Job.progress`.
    """
    _emit_to_current_job(value)


# ── scheduling ─────────────────────────────────────────────────────────


def _schedule_on_bg_loop(job: Job, target: Callable, args: tuple) -> None:
    loop = _get_bg_loop()

    async def _runner() -> Any:
        token = _current_job.set(job)
        try:
            if job.backend == "async":
                coro: Any = target(*args)
            else:
                coro = asyncio.to_thread(target, *args)
            # max_runtime: None or 0 → unlimited; positive → bounded
            deadline = job._max_runtime
            if deadline is not None and deadline > 0:
                res = await asyncio.wait_for(coro, timeout=deadline)
            else:
                res = await coro
            job.result = res
            return res
        except asyncio.TimeoutError:
            job.timed_out = True
            job.cancelled = True
            raise asyncio.CancelledError() from None
        except asyncio.CancelledError:
            job.cancelled = True
            raise
        except BaseException as exc:
            job.exception = exc
            raise
        finally:
            _current_job.reset(token)
            job.finished_at = time.time()
            job.running = False

    def _on_done(task: asyncio.Task) -> None:
        if job.running:
            job.finished_at = time.time()
            job.running = False
            if task.cancelled():
                job.cancelled = True
                return
            exc = task.exception()
            if exc is not None:
                job.exception = exc
            else:
                job.result = task.result()
        else:
            # Consume task exception so asyncio does not log "Task exception was never retrieved".
            if not task.cancelled():
                task.exception()

    created = threading.Event()

    def _create() -> None:
        t = loop.create_task(_runner(), name=f"job:{job.job_id[:8]}")
        t.add_done_callback(_on_done)
        job._task = t
        created.set()

    loop.call_soon_threadsafe(_create)
    if not created.wait(timeout=5.0):
        raise RuntimeError("Failed to schedule job on bg_loop within 5s")


# ── public API ─────────────────────────────────────────────────────────


@tool()
def job_start(
    target: Callable,
    *args: Any,
    id: Optional[str] = None,
    description: str = "",
    persistent: bool = False,
    max_runtime: Optional[float] = DEFAULT_MAX_RUNTIME,
) -> Job:
    """Schedule a background job and return a live :class:`Job`.

    ``target`` must be a callable. For positional args, pass them after
    ``target``. For keyword args, wrap with :func:`functools.partial`.

    Backend inferred from ``target``:

    - ``inspect.iscoroutinefunction(target)`` → native ``asyncio.Task`` on
      the shared bg loop (``backend="async"``).
    - otherwise → ``asyncio.to_thread(target, *args)`` (``backend="sync"``).

    For shell commands, use :func:`shell`::

        job_start(shell("ls | wc -l"))

    Args:
        target: Sync or async callable to run.
        *args: Positional arguments to pass to ``target``.
        id: Optional human-readable alias. Must be unique among currently
            *running* jobs; raises :class:`JobIdConflictError` otherwise.
            Finished jobs release their alias.
        description: Free-form note shown in :func:`job_list`.
        persistent: When True, the job survives :func:`close_instance`
            of its owner — useful for cross-instance coordination.
        max_runtime: Soft deadline in seconds.

            * ``None`` — no deadline, run forever (equivalent to ``0``).
            * ``0``    — no deadline, run forever (explicit "unlimited").
            * positive — on expiry the asyncio.Task is cancelled and
              :attr:`Job.timed_out` is set.
            * negative — raises ``ValueError``.

            Default is :data:`DEFAULT_MAX_RUNTIME` (600 s).

    Returns:
        The :class:`Job` instance — live, shared by reference with the
        registry. Its fields (``running``, ``progress``, ``result``,
        ``exception``) mutate as the task progresses.
    """
    if not callable(target):
        raise TypeError(
            f"job_start target must be callable; got {type(target).__name__}. "
            f"For shell commands use shell('...'); for kwargs use functools.partial."
        )
    if max_runtime is not None and max_runtime < 0:
        raise ValueError(
            f"max_runtime must be >= 0 (or None). Got {max_runtime!r}. "
            f"Use 0 or None for unlimited runtime."
        )
    inst = _require_instance()
    if id is not None and _alias_in_use(id):
        raise JobIdConflictError(
            f"Job alias {id!r} is already in use by a running job. "
            f"Pick a different id or wait for the existing job to finish."
        )
    if _count_running() >= MAX_CONCURRENT_JOBS:
        raise JobLimitExceeded(
            f"Refusing to start more than {MAX_CONCURRENT_JOBS} concurrent jobs. "
            f"Finish or cancel some existing jobs first."
        )

    is_async = inspect.iscoroutinefunction(target)
    kind = getattr(target, "_job_kind", "async" if is_async else "python")
    job = Job(
        job_id=uuid4().hex,
        alias=id,
        backend="async" if is_async else "sync",
        kind=kind,
        target_name=getattr(target, "__name__", repr(target)),
        description=description,
        owner_instance_id=getattr(inst, "_instance_id", None) or "<anonymous>",
        persistent=persistent,
        started_at=time.time(),
    )
    job._max_runtime = max_runtime
    _register_atexit_once()
    _register(job)
    inst.register_owned_job(job.job_id)

    try:
        _schedule_on_bg_loop(job, target, args)
    except Exception:
        _unregister(job.job_id)
        inst.drop_owned_job(job.job_id)
        raise

    return job


@tool()
def job_get(id_or_alias: str) -> Job:
    """Look up a job by id or alias. Returns the same live instance the
    registry holds. Raises :class:`KeyError` if not found."""
    return _resolve(id_or_alias)


@tool()
def job_wait(id_or_alias: str, *, timeout: Optional[float] = None) -> Job:
    """Block until the job exits or ``timeout`` elapses.

    Returns the live :class:`Job` — check :attr:`Job.running` to see
    whether it finished or the timeout fired. This call only observes;
    it does not cancel.
    """
    _guard_not_on_bg_loop("job_wait")
    job = _resolve(id_or_alias)
    task = job._task
    if task is None or task.done():
        return job

    import concurrent.futures

    fut = _submit_to_loop(_get_bg_loop(), _await_task(task))
    try:
        fut.result(timeout=timeout)
    except concurrent.futures.TimeoutError:
        pass
    except BaseException:
        # The task raised — but _on_done already populated job.exception.
        # Swallow here so job_wait doesn't itself raise.
        pass
    return job


async def _await_task(task: asyncio.Task) -> None:
    with contextlib.suppress(BaseException):
        await task


@tool()
def job_cancel(id_or_alias: str) -> Job:
    """Cancel the job. Returns the live :class:`Job` (mutated).

    For :func:`shell` jobs this terminates the whole process tree. For
    sync-Python jobs (executor threads) the asyncio.Task is cancelled,
    but the underlying thread keeps running until the user code returns
    — a CPython limitation that cannot be worked around.

    Blocks briefly (up to 2 s) for the underlying task to settle before
    returning. For sync-Python bodies that can't be interrupted, the
    call still returns within the window with ``cancelled=True`` even
    though ``running`` may still be True.
    """
    _guard_not_on_bg_loop("job_cancel")
    job = _resolve(id_or_alias)
    task = job._task
    if task is None or task.done():
        return job

    loop = _get_bg_loop()
    submitted = threading.Event()

    def _do_cancel() -> None:
        try:
            if job._task is not None and not job._task.done():
                job._task.cancel()
        finally:
            submitted.set()

    loop.call_soon_threadsafe(_do_cancel)
    submitted.wait(timeout=3.0)
    job.cancelled = True

    # Wait briefly for the task's _on_done to flip running=False.
    # For shell/async this is near-instant; for sync-python the thread
    # may keep going — we bail out after 2 s with running still True.
    import concurrent.futures
    fut = _submit_to_loop(_get_bg_loop(), _await_task(task))
    with contextlib.suppress(concurrent.futures.TimeoutError, BaseException):
        fut.result(timeout=2.0)
    return job


@tool()
def job_list(*, done: bool = True) -> list[Job]:
    """Return all jobs in the process-level registry.

    Args:
        done: When False, omit jobs whose underlying task has finished.
    """
    with _jobs_lock:
        jobs = list(_jobs.values())
    if done:
        return jobs
    return [j for j in jobs if j.running]


# ── cleanup entry called by Instance.close() ───────────────────────────


CLOSE_INSTANCE_BUDGET: float = 3.0


def _cancel_owned_jobs(instance_id: str, owned: set[str]) -> None:
    """Called by :func:`close_instance` — cancel every non-persistent job
    owned by *instance_id*, in parallel, with a total-time budget of
    :data:`CLOSE_INSTANCE_BUDGET` seconds regardless of how many jobs are
    owned. Persistent jobs remain in the registry so other instances can
    read their progress / result.

    **Guarantees close_instance never blocks the caller for more than
    :data:`CLOSE_INSTANCE_BUDGET` seconds, even with pathological jobs
    (uncancellable sync-Python threads, subprocesses that ignore SIGTERM,
    etc.)** — residual work is left to complete on the bg loop in the
    background, or cleaned up at process exit via :func:`atexit`.
    """
    import concurrent.futures

    loop = _get_bg_loop()
    to_settle: list[tuple[Job, asyncio.Task]] = []
    with _jobs_lock:
        for job_id in list(owned):
            job = _jobs.get(job_id)
            if job is None:
                continue
            if job.persistent:
                continue
            task = job._task
            if task is not None and not task.done():
                to_settle.append((job, task))
            # Unregister non-persistent jobs unconditionally — we no longer
            # need their identity after this instance is gone.
            _jobs.pop(job_id, None)

    if not to_settle:
        return

    # Cancel all in parallel on bg_loop.
    cancel_done = threading.Event()

    def _cancel_all() -> None:
        try:
            for _job, _task in to_settle:
                if not _task.done():
                    _task.cancel()
        finally:
            cancel_done.set()

    loop.call_soon_threadsafe(_cancel_all)
    cancel_done.wait(timeout=1.0)  # cancel dispatch itself is near-instant
    for job, _ in to_settle:
        job.cancelled = True

    # Bounded wait for settlement.
    futures = [
        _submit_to_loop(loop, _await_task(task)) for _job, task in to_settle
    ]
    deadline = time.time() + CLOSE_INSTANCE_BUDGET
    for fut in futures:
        remaining = max(0.01, deadline - time.time())
        with contextlib.suppress(concurrent.futures.TimeoutError, BaseException):
            fut.result(timeout=remaining)
    # Residual tasks that didn't settle in budget: leave them to the
    # bg_loop. Their done-callback will fire eventually; because we already
    # popped them from _jobs, they're effectively orphaned (no external
    # reference). GC + atexit clean up.
