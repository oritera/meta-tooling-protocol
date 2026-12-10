"""Async/sync bridge for MTP.

Public API:
    run_sync          -- run a coroutine from any (sync or async) context
    sync_variant      -- create a sync wrapper for an async function
    run_in_threadpool -- run a sync function without blocking the event loop
    is_async_callable -- detect async callables (unwraps partial, checks __call__)

Threading model:
    MTP uses a single background daemon event loop (_bg_loop) running on a
    dedicated thread (_bg_thread).  All async work (Instance.exec, hooks,
    async tools) is funnelled through this loop.

    When sync code needs to call async code, ``run_sync`` submits the
    coroutine to _bg_loop and blocks the *calling* thread until the result
    is ready.  This is safe as long as the calling thread is NOT the
    _bg_thread itself.

    IPython's ``run_cell_async`` is dispatched to a worker thread via
    ``asyncio.to_thread`` inside ``Instance.exec``.  This keeps the
    bg_loop free so that sync tools called from within cells (e.g.
    ``glob()``, ``read()``) can safely use ``run_sync`` to submit
    hook coroutines back to bg_loop without deadlocking.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextvars
import functools
import inspect
import threading
from typing import Any, Callable, Coroutine, TypeVar

T = TypeVar("T")

__all__ = [
    "run_sync",
    "sync_variant",
    "run_in_threadpool",
    "is_async_callable",
]

# ── async->sync: background daemon loop ───────────────────────────────

_bg_loop: asyncio.AbstractEventLoop | None = None
_bg_thread: threading.Thread | None = None
_bg_lock = threading.Lock()


def _get_bg_loop() -> asyncio.AbstractEventLoop:
    """Return (and lazily create) a background event loop running in a daemon thread."""
    global _bg_loop, _bg_thread
    if _bg_loop is not None and _bg_loop.is_running():
        return _bg_loop
    with _bg_lock:
        if _bg_loop is not None and _bg_loop.is_running():
            return _bg_loop
        loop = asyncio.new_event_loop()
        thread = threading.Thread(
            target=lambda: (asyncio.set_event_loop(loop), loop.run_forever()),
            daemon=True,
            name="mtp-aio",
        )
        thread.start()
        _bg_loop, _bg_thread = loop, thread
        return loop


def run_sync(
    coro: Coroutine[Any, Any, T],
    *,
    timeout: float | None = None,
) -> T:
    """Run *coro* from any context and return its result.

    Always schedules on the shared persistent background loop so that
    stateful async resources (MCP sessions, asyncio.Lock, AsyncExitStack)
    survive across multiple ``run_sync`` invocations.

    Must NOT be called from the bg_loop thread — that would deadlock.
    Cell execution is dispatched to a worker thread (see
    ``Instance._run_cell_in_thread``) to keep bg_loop free.
    """
    future = _submit_to_loop(_get_bg_loop(), coro)
    return future.result(timeout=timeout)


def _submit_to_loop(
    loop: asyncio.AbstractEventLoop,
    coro: Coroutine[Any, Any, T],
) -> concurrent.futures.Future[T]:
    """Schedule *coro* on *loop* while preserving current ContextVars."""
    caller_ctx = contextvars.copy_context()
    future: concurrent.futures.Future[T] = concurrent.futures.Future()

    async def _runner() -> None:
        try:
            result = await coro
        except BaseException as exc:
            if not future.cancelled():
                future.set_exception(exc)
        else:
            if not future.cancelled():
                future.set_result(result)

    def _schedule() -> None:
        try:
            try:
                loop.create_task(_runner(), context=caller_ctx)
            except TypeError:
                caller_ctx.run(loop.create_task, _runner())
        except BaseException as exc:
            if not future.cancelled():
                future.set_exception(exc)

    loop.call_soon_threadsafe(_schedule)
    return future


def sync_variant(
    async_fn: Callable[..., Coroutine[Any, Any, T]],
    *,
    name: str | None = None,
    timeout: float | None = None,
) -> Callable[..., T]:
    """Create a synchronous wrapper for an async function.

    The wrapper calls :func:`run_sync` to schedule the coroutine on the
    persistent background loop and blocks until the result is ready.

    Args:
        async_fn: The async function to wrap.
        name: Override ``__name__``.  Defaults to ``async_fn.__name__``
              with a ``_sync`` suffix appended if not already present.
        timeout: Default timeout forwarded to :func:`run_sync`.

    Example::

        async def list_tools(entry: McpInfra) -> list[ToolInfo]:
            ...

        list_tools_sync = sync_variant(list_tools)
    """
    if not inspect.iscoroutinefunction(async_fn):
        raise TypeError(f"sync_variant requires an async function, got {type(async_fn)}")

    @functools.wraps(async_fn)
    def wrapper(*args: Any, **kwargs: Any) -> T:
        return run_sync(async_fn(*args, **kwargs), timeout=timeout)

    sync_name = name or async_fn.__name__
    if not sync_name.endswith("_sync"):
        sync_name = sync_name + "_sync"
    wrapper.__name__ = sync_name
    wrapper.__qualname__ = sync_name
    wrapper._async_original = async_fn  # type: ignore[attr-defined]
    return wrapper  # type: ignore[return-value]


# ── sync->async: asyncio.to_thread ────────────────────────────────────

async def run_in_threadpool(
    fn: Callable[..., T],
    *args: Any,
    timeout: float | None = None,
    **kwargs: Any,
) -> T:
    """Run a sync *fn* in the default executor without blocking the event loop.

    Uses ``asyncio.to_thread`` (Python 3.9+, stdlib).  Automatically
    propagates ``contextvars.ContextVar`` values to the worker thread.

    Args:
        fn: The sync callable.
        timeout: Maximum seconds to wait.  ``None`` means wait forever.
                 Raises ``TimeoutError`` if exceeded.  Note: the
                 underlying thread **cannot** be cancelled — it will
                 continue running even after timeout.
    """
    func = functools.partial(fn, *args, **kwargs)
    coro = asyncio.to_thread(func)
    if timeout is not None:
        return await asyncio.wait_for(coro, timeout)
    return await coro


# ── detection ─────────────────────────────────────────────────────────

def is_async_callable(obj: Any) -> bool:
    """Return ``True`` if *obj* is an async callable.

    Handles ``functools.partial`` wrappers and callable objects with an
    async ``__call__`` method (mirrors Starlette's implementation).
    """
    while isinstance(obj, functools.partial):
        obj = obj.func
    return inspect.iscoroutinefunction(obj) or (
        callable(obj) and inspect.iscoroutinefunction(getattr(obj, "__call__", None))
    )
