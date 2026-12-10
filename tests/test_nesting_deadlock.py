"""Nesting and deadlock stress tests for the async/sync bridge.

Each test has a 10-second timeout via threading.Timer — if it hangs,
the test fails with TimeoutError instead of blocking forever.
"""

from __future__ import annotations

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from pathlib import Path
from unittest import TestCase

import pytest

from mtp.core.aio import run_sync, sync_variant


# ── helpers ──────────────────────────────────────────────────────────

TIMEOUT = 10  # seconds per test


def _with_timeout(fn, timeout=TIMEOUT):
    """Run fn in a thread with a hard timeout. Raises TimeoutError on hang."""
    result = [None]
    error = [None]

    def _target():
        try:
            result[0] = fn()
        except Exception as e:
            error[0] = e

    t = threading.Thread(target=_target, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        raise TimeoutError(f"Test hung for {timeout}s — likely deadlock")
    if error[0] is not None:
        raise error[0]
    return result[0]


# ═══════════════════════════════════════════════════════════════════════
#  1. Sequential run_sync — same bg_loop, no state leak
# ═══════════════════════════════════════════════════════════════════════

class TestSequentialRunSync:
    def test_10_sequential_calls(self):
        """10 back-to-back run_sync calls must not hang."""
        def _go():
            for i in range(10):
                assert run_sync(_add(i, 1)) == i + 1
        _with_timeout(_go)

    def test_alternating_coroutine_types(self):
        """Alternate between sleep-based and pure coroutines."""
        def _go():
            for i in range(5):
                run_sync(_add(i, i))
                run_sync(_sleep_and_return(0.01, i))
        _with_timeout(_go)


# ═══════════════════════════════════════════════════════════════════════
#  2. Nested run_sync — sync calls async which calls sync again
# ═══════════════════════════════════════════════════════════════════════

class TestNestedRunSync:
    def test_sync_to_async_to_thread_to_sync(self):
        """Main thread → run_sync → asyncio.to_thread → run_sync.

        This is the IPython cell pattern: bg_loop dispatches to worker
        thread, worker thread calls run_sync back to bg_loop.
        """
        async def _outer():
            def _inner_sync():
                return run_sync(_add(10, 20))
            return await asyncio.to_thread(_inner_sync)

        def _go():
            return run_sync(_outer())

        assert _with_timeout(_go) == 30

    def test_double_nesting_via_thread(self):
        """Two levels: main → bg → thread → bg → thread → bg."""
        async def _level1():
            def _sync1():
                async def _level2():
                    def _sync2():
                        return run_sync(_add(1, 2))
                    return await asyncio.to_thread(_sync2)
                return run_sync(_level2())
            return await asyncio.to_thread(_sync1)

        def _go():
            return run_sync(_level1())

        assert _with_timeout(_go) == 3


# ═══════════════════════════════════════════════════════════════════════
#  3. Concurrent run_sync from multiple threads
# ═══════════════════════════════════════════════════════════════════════

class TestConcurrentRunSync:
    def test_10_threads_parallel(self):
        """10 threads all calling run_sync simultaneously."""
        def _go():
            results = []
            errors = []

            def _worker(n):
                try:
                    results.append(run_sync(_add(n, n)))
                except Exception as e:
                    errors.append(e)

            threads = [threading.Thread(target=_worker, args=(i,)) for i in range(10)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(TIMEOUT)
            assert not errors, f"Errors: {errors}"
            assert sorted(results) == [i * 2 for i in range(10)]

        _with_timeout(_go)

    def test_threadpool_executor(self):
        """ThreadPoolExecutor submitting run_sync tasks."""
        def _go():
            with ThreadPoolExecutor(max_workers=5) as pool:
                futures = [pool.submit(run_sync, _add(i, 1)) for i in range(20)]
                results = [f.result(timeout=TIMEOUT) for f in futures]
            assert results == list(range(1, 21))

        _with_timeout(_go)


# ═══════════════════════════════════════════════════════════════════════
#  4. sync_variant chaining
# ═══════════════════════════════════════════════════════════════════════

class TestSyncVariantChaining:
    def test_sync_variant_calls_another_sync_variant(self):
        """sync_variant(A) where A internally calls sync_variant(B)."""
        async def _inner(x: int) -> int:
            return x * 2

        inner_sync = sync_variant(_inner)

        async def _outer(x: int) -> int:
            # Call sync_variant from within async — goes via to_thread
            result = await asyncio.to_thread(inner_sync, x)
            return result + 1

        outer_sync = sync_variant(_outer)

        def _go():
            return outer_sync(5)

        assert _with_timeout(_go) == 11  # 5*2 + 1

    def test_sync_variant_with_exception(self):
        """sync_variant propagates exceptions cleanly."""
        async def _fail():
            raise ValueError("test-error")

        fail_sync = sync_variant(_fail)

        def _go():
            with pytest.raises(ValueError, match="test-error"):
                fail_sync()

        _with_timeout(_go)


# ═══════════════════════════════════════════════════════════════════════
#  5. asyncio.Lock across multiple run_sync calls
# ═══════════════════════════════════════════════════════════════════════

class TestLockAcrossRunSync:
    def test_lock_acquire_release_across_calls(self):
        """asyncio.Lock acquired in one run_sync, released, then re-acquired."""
        lock = asyncio.Lock()

        async def _acquire_and_release():
            async with lock:
                await asyncio.sleep(0.01)
            return "ok"

        def _go():
            for _ in range(5):
                assert run_sync(_acquire_and_release()) == "ok"

        _with_timeout(_go)

    def test_lock_with_concurrent_threads(self):
        """Multiple threads contend on same asyncio.Lock via run_sync."""
        lock = asyncio.Lock()
        counter = [0]

        async def _increment():
            async with lock:
                val = counter[0]
                await asyncio.sleep(0.001)
                counter[0] = val + 1

        def _go():
            threads = []
            for _ in range(10):
                t = threading.Thread(target=lambda: run_sync(_increment()))
                threads.append(t)
                t.start()
            for t in threads:
                t.join(TIMEOUT)
            assert counter[0] == 10

        _with_timeout(_go)


# ═══════════════════════════════════════════════════════════════════════
#  6. AsyncExitStack across multiple run_sync calls (MCP session pattern)
# ═══════════════════════════════════════════════════════════════════════

class TestAsyncExitStackAcrossRunSync:
    def test_exit_stack_survives_across_calls(self):
        """AsyncExitStack entered in one run_sync, used in another."""
        from contextlib import AsyncExitStack

        stack = [None]
        resource_alive = [False]

        class _FakeResource:
            async def __aenter__(self):
                resource_alive[0] = True
                return self

            async def __aexit__(self, *args):
                resource_alive[0] = False

        async def _setup():
            s = AsyncExitStack()
            await s.enter_async_context(_FakeResource())
            stack[0] = s

        async def _use():
            return resource_alive[0]

        async def _teardown():
            if stack[0]:
                await stack[0].aclose()

        def _go():
            run_sync(_setup())
            assert run_sync(_use()) is True
            run_sync(_teardown())
            assert run_sync(_use()) is False

        _with_timeout(_go)


# ═══════════════════════════════════════════════════════════════════════
#  7. ContextVar propagation under nesting
# ═══════════════════════════════════════════════════════════════════════

_test_var: ContextVar[str] = ContextVar("_test_var", default="unset")


class TestContextVarNesting:
    def test_contextvar_propagated_to_bg_loop(self):
        """ContextVar set in main thread visible in bg_loop coroutine."""
        async def _read():
            return _test_var.get()

        def _go():
            token = _test_var.set("hello")
            try:
                return run_sync(_read())
            finally:
                _test_var.reset(token)

        assert _with_timeout(_go) == "hello"

    def test_contextvar_in_nested_thread(self):
        """ContextVar propagated through thread dispatch."""
        async def _outer():
            def _sync():
                async def _inner():
                    return _test_var.get()
                return run_sync(_inner())
            return await asyncio.to_thread(_sync)

        def _go():
            token = _test_var.set("nested")
            try:
                return run_sync(_outer())
            finally:
                _test_var.reset(token)

        # asyncio.to_thread propagates contextvars since Python 3.9
        assert _with_timeout(_go) == "nested"


# ═══════════════════════════════════════════════════════════════════════
#  8. MCP-like session reuse pattern
# ═══════════════════════════════════════════════════════════════════════

class TestMcpSessionPattern:
    def test_managed_session_reuse(self):
        """Simulate ManagedMcpSession: connect once, call multiple times."""
        class _FakeSession:
            def __init__(self):
                self._connected = False
                self._lock = asyncio.Lock()

            async def connect(self):
                async with self._lock:
                    if not self._connected:
                        await asyncio.sleep(0.01)
                        self._connected = True

            async def call(self, name: str) -> str:
                await self.connect()
                async with self._lock:
                    await asyncio.sleep(0.01)
                    return f"result:{name}"

        def _go():
            session = _FakeSession()
            r1 = run_sync(session.call("tool_a"))
            r2 = run_sync(session.call("tool_b"))
            r3 = run_sync(session.call("tool_a"))
            assert r1 == "result:tool_a"
            assert r2 == "result:tool_b"
            assert r3 == "result:tool_a"

        _with_timeout(_go)

    def test_session_concurrent_calls(self):
        """Multiple threads calling same session concurrently."""
        class _FakeSession:
            def __init__(self):
                self._lock = asyncio.Lock()
                self._call_count = 0

            async def call(self, name: str) -> str:
                async with self._lock:
                    self._call_count += 1
                    await asyncio.sleep(0.001)
                    return f"{name}:{self._call_count}"

        def _go():
            session = _FakeSession()
            results = []
            errors = []

            def _worker(name):
                try:
                    results.append(run_sync(session.call(name)))
                except Exception as e:
                    errors.append(e)

            threads = [threading.Thread(target=_worker, args=(f"t{i}",)) for i in range(5)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(TIMEOUT)
            assert not errors
            assert len(results) == 5

        _with_timeout(_go)


# ═══════════════════════════════════════════════════════════════════════
#  9. Timeout does not hang
# ═══════════════════════════════════════════════════════════════════════

class TestTimeoutBehavior:
    def test_timeout_returns_quickly(self):
        """run_sync with timeout raises promptly, doesn't hang."""
        def _go():
            start = time.monotonic()
            with pytest.raises((TimeoutError, asyncio.TimeoutError)):
                run_sync(asyncio.sleep(60), timeout=0.2)
            elapsed = time.monotonic() - start
            assert elapsed < 2.0, f"Took {elapsed:.1f}s — should be <2s"

        _with_timeout(_go)

    def test_timeout_after_successful_calls(self):
        """Timeout works correctly even after prior successful calls."""
        def _go():
            run_sync(_add(1, 2))
            run_sync(_add(3, 4))
            with pytest.raises((TimeoutError, asyncio.TimeoutError)):
                run_sync(asyncio.sleep(60), timeout=0.2)
            # Subsequent calls still work
            assert run_sync(_add(5, 6)) == 11

        _with_timeout(_go)


# ═══════════════════════════════════════════════════════════════════════
#  10. Real MCP integration (if context7 configured)
# ═══════════════════════════════════════════════════════════════════════

class TestRealMcpIntegration:
    """Integration tests using actual MCP server (context7).
    Skipped if not configured.
    """

    @staticmethod
    def _load_context7():
        """Load context7 MCP entry from MTP_CONTEXT7_INFRA or skip."""
        import os

        env_path = os.environ.get("MTP_CONTEXT7_INFRA")
        infra_yaml = Path(env_path) if env_path else None
        if infra_yaml is None or not infra_yaml.exists():
            pytest.skip("MTP_CONTEXT7_INFRA not configured")
        from mtp.infra.models import load_infra
        from mtp.infra.registry import Registry
        from mtp.core.loader import load_all

        registry = Registry()
        infra = load_infra(infra_yaml)
        load_all(infra, registry=registry, base=infra_yaml.parent)
        ns = registry.get_namespace("context7")
        if ns is None:
            pytest.skip("context7 namespace not registered")
        return infra, registry, ns.infra_entry

    def test_sequential_mcp_calls_via_session(self):
        """Two MCP calls reusing same ManagedMcpSession."""
        infra, registry, entry = self._load_context7()
        from mtp.core.session_manager import SessionManager

        def _go():
            mgr = SessionManager(infra_path=Path("infra.yaml"), infra=infra, registry=registry)
            session = mgr.get_or_create("test")
            tools = run_sync(session.list_mcp_tools("context7", entry))
            assert len(tools) >= 1
            result = run_sync(session.call_mcp_tool(
                "context7", entry, "resolve-library-id",
                {"libraryName": "React", "query": "hooks"},
            ))
            assert result.content

        _with_timeout(_go, timeout=30)

    def test_mcp_via_execute_registry_request(self):
        """Full _execute_registry_request path — the exact path that was broken."""
        infra, registry, entry = self._load_context7()
        import json
        from mtp.core.session_manager import SessionManager
        from mtp.cli.commands.call import CallRequest, CallState, _execute_registry_request

        def _go():
            mgr = SessionManager(infra_path=Path("infra.yaml"), infra=infra, registry=registry)
            session = mgr.get_or_create("test")
            state = CallState(
                infra_path=Path("infra.yaml"), infra=infra, registry=registry,
                mcp_tools=session.mcp_tools, session_context=session,
            )
            r1 = _execute_registry_request(state, CallRequest(
                path_parts=("context7", "resolve-library-id"),
                json_payload=json.dumps({"libraryName": "Vue", "query": "reactivity"}),
            ))
            assert r1 is not None
            # Second call — session reuse
            r2 = _execute_registry_request(state, CallRequest(
                path_parts=("context7", "resolve-library-id"),
                json_payload=json.dumps({"libraryName": "Django", "query": "ORM"}),
            ))
            assert r2 is not None

        _with_timeout(_go, timeout=30)


# ── async helpers ────────────────────────────────────────────────────

async def _add(a: int, b: int) -> int:
    return a + b


async def _sleep_and_return(seconds: float, value: int) -> int:
    await asyncio.sleep(seconds)
    return value
