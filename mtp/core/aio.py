"""Async/sync bridge for MTP.

Public API:
    run_sync          -- run a coroutine from any (sync or async) context
    run_in_threadpool -- run a sync function without blocking the event loop
    is_async_callable -- detect async callables (unwraps partial, checks __call__)
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextvars
import functools
import inspect
import threading
from contextvars import copy_context
from typing import Any, Callable, Coroutine, TypeVar

T = TypeVar("T")

__all__ = [
    "run_sync",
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

    * No running loop -> ``asyncio.run()`` (fast path, zero overhead).
    * Running loop    -> schedule on a background daemon loop via
      ``run_coroutine_threadsafe`` and block until done.

    Args:
        coro: The coroutine to execute.
        timeout: Maximum seconds to wait. ``None`` means wait forever.
                 Raises ``TimeoutError`` if exceeded.
    """
    try:
        current_loop = asyncio.get_running_loop()
    except RuntimeError:
        if timeout is not None:
            return asyncio.run(asyncio.wait_for(coro, timeout))
        return asyncio.run(coro)
<<<<<<< HEAD
    future = _submit_to_loop(_get_bg_loop(), coro)
    return future.result(timeout=timeout)


def _submit_to_loop(
    loop: asyncio.AbstractEventLoop,
    coro: Coroutine[Any, Any, T],
) -> concurrent.futures.Future[T]:
    """Schedule *coro* on *loop* while preserving current ContextVars."""
    caller_ctx = contextvars.copy_context()
    future: concurrent.futures.Future[T] = concurrent.futures.Future()

    def _schedule() -> None:
        try:
            try:
                task = loop.create_task(coro, context=caller_ctx)
            except TypeError:
                task = caller_ctx.run(loop.create_task, coro)
        except Exception as exc:
            future.set_exception(exc)
            return

        def _done(done: asyncio.Task[T]) -> None:
            if future.cancelled():
                return
            try:
                future.set_result(done.result())
            except Exception as exc:
                future.set_exception(exc)

        task.add_done_callback(_done)

    loop.call_soon_threadsafe(_schedule)
    return future
=======
    if current_loop is _bg_loop and threading.current_thread() is _bg_thread:
        return _run_in_new_thread(coro, timeout=timeout)
    context = copy_context()
    future = asyncio.run_coroutine_threadsafe(
        _run_with_copied_context(coro, context),
        _get_bg_loop(),
    )
    return future.result(timeout=timeout)


def _run_in_new_thread(
    coro: Coroutine[Any, Any, T],
    *,
    timeout: float | None = None,
) -> T:
    context = copy_context()
    result: list[T] = []
    error: list[BaseException] = []

    def _runner() -> None:
        try:
            wrapped = _run_with_copied_context(coro, context)
            if timeout is not None:
                result.append(asyncio.run(asyncio.wait_for(wrapped, timeout)))
            else:
                result.append(asyncio.run(wrapped))
        except BaseException as exc:  # pragma: no cover - surfaced to caller
            error.append(exc)

    thread = threading.Thread(target=_runner, daemon=True, name="mtp-aio-sync")
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        raise TimeoutError("run_sync timed out")
    if error:
        raise error[0]
    return result[0]
>>>>>>> 2c3480c (docs: update README + claude-code plugin docs)


def _run_on_bg_loop(
    coro: Coroutine[Any, Any, T],
    *,
    timeout: float | None = None,
) -> T:
    """Schedule *coro* on the background loop and block until done.

    Unlike :func:`run_sync`, this **always** uses the background loop —
    even when no event loop is running in the current thread.  This
    guarantees that all coroutines share the same loop, which is required
    when they use ``asyncio`` synchronisation primitives (e.g.
    ``asyncio.Lock``) that must live on a single loop.

    Args:
        coro: The coroutine to execute.
        timeout: Maximum seconds to wait.  Raises ``TimeoutError`` if exceeded.
    """
<<<<<<< HEAD
    future = _submit_to_loop(_get_bg_loop(), coro)
=======
    context = copy_context()
    future = asyncio.run_coroutine_threadsafe(
        _run_with_copied_context(coro, context),
        _get_bg_loop(),
    )
>>>>>>> 2c3480c (docs: update README + claude-code plugin docs)
    return future.result(timeout=timeout)


async def _run_with_copied_context(
    coro: Coroutine[Any, Any, T],
    context,
) -> T:
    task = asyncio.create_task(coro, context=context)
    return await task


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
