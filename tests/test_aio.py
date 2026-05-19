"""Tests for mtp.core.aio — async/sync bridge utilities."""

from __future__ import annotations

import asyncio
import functools
import time
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from mtp.core.aio import (
    is_async_callable,
    run_in_threadpool,
    run_sync,
)


# ── helpers ───────────────────────────────────────────────────────────

def _sync_add(a: int, b: int) -> int:
    return a + b


async def _async_add(a: int, b: int) -> int:
    await asyncio.sleep(0)
    return a + b


class _AsyncCallable:
    async def __call__(self, x: int) -> int:
        return x * 2


class _SyncCallable:
    def __call__(self, x: int) -> int:
        return x * 3


# ── is_async_callable ─────────────────────────────────────────────────

def test_is_async_callable_sync_function():
    assert is_async_callable(_sync_add) is False


def test_is_async_callable_async_function():
    assert is_async_callable(_async_add) is True


def test_is_async_callable_partial_sync():
    p = functools.partial(_sync_add, 1)
    assert is_async_callable(p) is False


def test_is_async_callable_partial_async():
    p = functools.partial(_async_add, 1)
    assert is_async_callable(p) is True


def test_is_async_callable_async_class():
    assert is_async_callable(_AsyncCallable()) is True


def test_is_async_callable_sync_class():
    assert is_async_callable(_SyncCallable()) is False


def test_is_async_callable_nested_partial():
    p = functools.partial(functools.partial(_async_add, 1), b=2)
    assert is_async_callable(p) is True


# ── run_sync — no running loop ────────────────────────────────────────

def test_run_sync_no_loop():
    result = run_sync(_async_add(3, 4))
    assert result == 7


def test_run_sync_no_loop_exception():
    async def _fail():
        raise ValueError("boom")

    with pytest.raises(ValueError, match="boom"):
        run_sync(_fail())


# ── run_sync — inside running loop ────────────────────────────────────

def test_run_sync_inside_loop():
    """run_sync must work when called from a thread while an event loop is running."""

    async def _outer():
        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(
            None, run_sync, _async_add(10, 20)
        )
        return result

    assert asyncio.run(_outer()) == 30


def test_run_sync_inside_loop_via_thread():
    """run_sync works from a plain thread while an event loop runs elsewhere."""
    results: list[int] = []
    errors: list[Exception] = []

    async def _keep_loop_alive(event: threading.Event):
        event.set()
        await asyncio.sleep(2)

    def _thread_fn(event: threading.Event):
        event.wait()
        try:
            results.append(run_sync(_async_add(5, 6)))
        except Exception as exc:
            errors.append(exc)

    event = threading.Event()
    thread = threading.Thread(target=_thread_fn, args=(event,))
    thread.start()

    try:
        asyncio.run(_keep_loop_alive(event))
    except Exception:
        pass
    thread.join(timeout=5)

    assert not errors, f"Unexpected errors: {errors}"
    assert results == [11]


# ── run_sync — timeout ────────────────────────────────────────────────

def test_run_sync_timeout_no_loop():
    async def _slow():
        await asyncio.sleep(10)

    with pytest.raises((TimeoutError, asyncio.TimeoutError)):
        run_sync(_slow(), timeout=0.05)


def test_run_sync_timeout_passes_when_fast():
    result = run_sync(_async_add(1, 2), timeout=5.0)
    assert result == 3


# ── run_in_threadpool ─────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_run_in_threadpool_basic():
    result = await run_in_threadpool(_sync_add, 2, 3)
    assert result == 5


@pytest.mark.asyncio
async def test_run_in_threadpool_kwargs():
    result = await run_in_threadpool(_sync_add, a=10, b=20)
    assert result == 30


@pytest.mark.asyncio
async def test_run_in_threadpool_runs_off_loop():
    """Verify the sync function actually runs in a different thread."""
    loop_thread = threading.current_thread().ident

    def _get_thread_id():
        return threading.current_thread().ident

    worker_thread = await run_in_threadpool(_get_thread_id)
    assert worker_thread != loop_thread


@pytest.mark.asyncio
async def test_run_in_threadpool_exception():
    def _fail():
        raise RuntimeError("threadpool boom")

    with pytest.raises(RuntimeError, match="threadpool boom"):
        await run_in_threadpool(_fail)


# ── run_in_threadpool — timeout ───────────────────────────────────────

@pytest.mark.asyncio
async def test_run_in_threadpool_timeout():
    def _block():
        time.sleep(10)

    with pytest.raises((TimeoutError, asyncio.TimeoutError)):
        await run_in_threadpool(_block, timeout=0.05)


@pytest.mark.asyncio
async def test_run_in_threadpool_timeout_passes_when_fast():
    result = await run_in_threadpool(_sync_add, 1, 2, timeout=5.0)
    assert result == 3


# ── exception propagation ────────────────────────────────────────────

def test_exception_propagation_run_sync():
    async def _raise_type_error():
        raise TypeError("async type error")

    with pytest.raises(TypeError, match="async type error"):
        run_sync(_raise_type_error())


@pytest.mark.asyncio
async def test_exception_propagation_threadpool():
    def _raise_value_error():
        raise ValueError("sync value error")

    with pytest.raises(ValueError, match="sync value error"):
        await run_in_threadpool(_raise_value_error)


# ── thread safety ─────────────────────────────────────────────────────

def test_thread_safety_run_sync():
    """Multiple threads calling run_sync concurrently should all succeed."""
    results: list[int] = []
    errors: list[Exception] = []

    def _worker(n: int):
        try:
            r = run_sync(_async_add(n, n))
            results.append(r)
        except Exception as exc:
            errors.append(exc)

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [pool.submit(_worker, i) for i in range(16)]
        for f in futures:
            f.result(timeout=10)

    assert not errors, f"Unexpected errors: {errors}"
    assert sorted(results) == sorted(i + i for i in range(16))
