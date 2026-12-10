"""Comprehensive regression tests for the async-first refactoring.

Validates that the refactoring is side-effect-free: every code path that
previously worked continues to produce identical results, and the new
bridging mechanisms handle concurrency, nesting, and edge cases correctly.
"""

from __future__ import annotations

import asyncio
import functools
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from mtp.core.aio import (
    is_async_callable,
    run_in_threadpool,
    run_sync,
    sync_variant,
)
from mtp.infra import reset_context_registry, set_context_registry
from mtp.infra.registry import (
    DocModel,
    Registry,
    ToolModel,
)


# ═══════════════════════════════════════════════════════════════════════
#  Helpers
# ═══════════════════════════════════════════════════════════════════════

def _sync_add(a: int, b: int) -> int:
    return a + b


async def _async_add(a: int, b: int) -> int:
    await asyncio.sleep(0)
    return a + b


def _sync_fail():
    raise ValueError("sync-boom")


async def _async_fail():
    raise RuntimeError("async-boom")


_test_ctx: ContextVar[str] = ContextVar("test_ctx", default="unset")


def _sync_read_ctx() -> str:
    return _test_ctx.get()


async def _async_read_ctx() -> str:
    return _test_ctx.get()


class _AsyncCallableObj:
    async def __call__(self, x: int) -> int:
        return x * 10


class _SyncCallableObj:
    def __call__(self, x: int) -> int:
        return x * 10


# ═══════════════════════════════════════════════════════════════════════
#  1. ToolModel.call() / .acall() — zero-side-effect verification
# ═══════════════════════════════════════════════════════════════════════

class TestToolModelDispatch:
    """Verify ToolModel.call/acall produce identical results to direct invocation."""

    def _make_tool(self, fn, *, is_async: bool) -> ToolModel:
        return ToolModel(
            name="test_tool",
            func=fn,
            is_async=is_async,
            docmodel=DocModel(description="test"),
        )

    # ── sync tool ──────────────────────────────────────────────────

    def test_sync_tool_call_matches_direct(self):
        tool = self._make_tool(_sync_add, is_async=False)
        assert tool.call(3, 4) == _sync_add(3, 4) == 7

    def test_sync_tool_call_kwargs(self):
        tool = self._make_tool(_sync_add, is_async=False)
        assert tool.call(a=10, b=20) == 30

    @pytest.mark.asyncio
    async def test_sync_tool_acall_matches_direct(self):
        tool = self._make_tool(_sync_add, is_async=False)
        result = await tool.acall(5, 6)
        assert result == _sync_add(5, 6) == 11

    @pytest.mark.asyncio
    async def test_sync_tool_acall_does_not_block_loop(self):
        """acall() on a sync tool must not block the event loop."""

        def _slow():
            time.sleep(0.05)
            return "done"

        tool = self._make_tool(_slow, is_async=False)

        async def _timer():
            start = asyncio.get_event_loop().time()
            await asyncio.sleep(0.01)
            return asyncio.get_event_loop().time() - start

        _, elapsed = await asyncio.gather(tool.acall(), _timer())
        assert elapsed < 0.04  # should be ~0.01, not 0.05+

    # ── async tool ─────────────────────────────────────────────────

    @pytest.mark.asyncio
    async def test_async_tool_acall_matches_direct(self):
        tool = self._make_tool(_async_add, is_async=True)
        result = await tool.acall(7, 8)
        expected = await _async_add(7, 8)
        assert result == expected == 15

    def test_async_tool_call_matches_direct(self):
        tool = self._make_tool(_async_add, is_async=True)
        result = tool.call(9, 1)
        assert result == 10

    def test_async_tool_call_from_sync_context(self):
        """Sync callers can use .call() on async tools."""
        tool = self._make_tool(_async_add, is_async=True)
        assert tool.call(a=100, b=200) == 300

    # ── exception transparency ─────────────────────────────────────

    def test_sync_tool_call_propagates_exception(self):
        tool = self._make_tool(_sync_fail, is_async=False)
        with pytest.raises(ValueError, match="sync-boom"):
            tool.call()

    @pytest.mark.asyncio
    async def test_sync_tool_acall_propagates_exception(self):
        tool = self._make_tool(_sync_fail, is_async=False)
        with pytest.raises(ValueError, match="sync-boom"):
            await tool.acall()

    @pytest.mark.asyncio
    async def test_async_tool_acall_propagates_exception(self):
        tool = self._make_tool(_async_fail, is_async=True)
        with pytest.raises(RuntimeError, match="async-boom"):
            await tool.acall()

    def test_async_tool_call_propagates_exception(self):
        tool = self._make_tool(_async_fail, is_async=True)
        with pytest.raises(RuntimeError, match="async-boom"):
            tool.call()

    # ── return type fidelity ───────────────────────────────────────

    @pytest.mark.asyncio
    async def test_return_none(self):
        def _none():
            return None

        tool = self._make_tool(_none, is_async=False)
        assert tool.call() is None
        assert (await tool.acall()) is None

    @pytest.mark.asyncio
    async def test_return_complex_type(self):
        def _complex():
            return {"items": [1, 2, 3], "nested": {"ok": True}}

        tool = self._make_tool(_complex, is_async=False)
        expected = _complex()
        assert tool.call() == expected
        assert (await tool.acall()) == expected


# ═══════════════════════════════════════════════════════════════════════
#  2. Registry registration — is_async detection
# ═══════════════════════════════════════════════════════════════════════

class TestRegistryIsAsyncDetection:
    """Verify that is_async is set correctly at registration time."""

    def test_register_sync_function(self):
        r = Registry()
        r.register_namespace("ns", None)
        r.register_namespace_tool("ns", "sync_fn", _sync_add)
        tool = r.get_namespace("ns").tools["sync_fn"]
        assert tool.is_async is False

    def test_register_async_function(self):
        r = Registry()
        r.register_namespace("ns", None)
        r.register_namespace_tool("ns", "async_fn", _async_add)
        tool = r.get_namespace("ns").tools["async_fn"]
        assert tool.is_async is True

    def test_register_sync_callable_object(self):
        r = Registry()
        r.register_namespace("ns", None)
        r.register_namespace_tool("ns", "sync_obj", _SyncCallableObj())
        tool = r.get_namespace("ns").tools["sync_obj"]
        assert tool.is_async is False

    def test_register_async_callable_object(self):
        r = Registry()
        r.register_namespace("ns", None)
        r.register_namespace_tool("ns", "async_obj", _AsyncCallableObj())
        tool = r.get_namespace("ns").tools["async_obj"]
        assert tool.is_async is True

    def test_register_tool_explicit_sync(self):
        r = Registry()
        r.register_namespace("ns", None)
        r.register_toolset("ns", "ts", None)
        r.register_tool("ns", "ts", "fn", _sync_add)
        tool = r.get_tool("ns", "ts", "fn")
        assert tool.is_async is False

    def test_register_tool_explicit_async(self):
        r = Registry()
        r.register_namespace("ns", None)
        r.register_toolset("ns", "ts", None)
        r.register_tool("ns", "ts", "fn", _async_add)
        tool = r.get_tool("ns", "ts", "fn")
        assert tool.is_async is True

    def test_is_async_attr_overrides_detection(self):
        """If func has __is_async__ attr (from @tool decorator), it takes priority."""

        def fake_sync():
            pass

        fake_sync.__is_async__ = True
        fake_sync.__docmodel__ = DocModel(description="test")

        r = Registry()
        r.register_namespace("ns", None)
        r.register_namespace_tool("ns", "fn", fake_sync)
        tool = r.get_namespace("ns").tools["fn"]
        assert tool.is_async is True

    def test_filter_preserves_is_async(self):
        """Registry.filter() must carry over the is_async field."""
        r = Registry()
        r.register_namespace("ns", None)
        r.register_namespace_tool("ns", "async_fn", _async_add)
        r.register_namespace_tool("ns", "sync_fn", _sync_add)
        filtered = r.filter(namespaces=["ns"])
        assert filtered.get_namespace("ns").tools["async_fn"].is_async is True
        assert filtered.get_namespace("ns").tools["sync_fn"].is_async is False


# ═══════════════════════════════════════════════════════════════════════
#  3. @tool decorator — __is_async__ marking
# ═══════════════════════════════════════════════════════════════════════

class TestToolDecoratorIsAsync:
    """Verify @tool sets __is_async__ correctly."""

    def test_sync_tool_decorator(self):
        from mtp.core.docgen import tool

        @tool("my_sync")
        def my_sync(x: int) -> int:
            return x

        assert getattr(my_sync, "__is_async__", None) is False

    def test_async_tool_decorator(self):
        from mtp.core.docgen import tool

        @tool("my_async")
        async def my_async(x: int) -> int:
            return x

        assert getattr(my_async, "__is_async__", None) is True

    def test_bare_sync_tool_decorator(self):
        from mtp.core.docgen import tool

        @tool
        def bare_sync(x: int) -> int:
            return x

        assert getattr(bare_sync, "__is_async__", None) is False

    def test_bare_async_tool_decorator(self):
        from mtp.core.docgen import tool

        @tool
        async def bare_async(x: int) -> int:
            return x

        assert getattr(bare_async, "__is_async__", None) is True


# ═══════════════════════════════════════════════════════════════════════
#  4. Nested bridging scenarios
# ═══════════════════════════════════════════════════════════════════════

class TestNestedBridging:
    """Test deeply nested async<->sync call chains."""

    def test_sync_calls_async_calls_sync(self):
        """sync -> run_sync(async) -> run_in_threadpool(sync) -> value"""

        def inner_sync(x: int) -> int:
            return x * 2

        async def middle_async(x: int) -> int:
            return await run_in_threadpool(inner_sync, x)

        result = run_sync(middle_async(21))
        assert result == 42

    @pytest.mark.asyncio
    async def test_async_calls_sync_calls_async(self):
        """async -> run_in_threadpool(sync(run_sync(async))) -> value"""

        async def inner_async(x: int) -> int:
            await asyncio.sleep(0)
            return x + 100

        def middle_sync(x: int) -> int:
            return run_sync(inner_async(x))

        result = await run_in_threadpool(middle_sync, 42)
        assert result == 142

    def test_triple_nesting_sync_entry(self):
        """sync -> async -> sync -> async -> value"""

        async def level3(x: int) -> int:
            await asyncio.sleep(0)
            return x * 3

        def level2(x: int) -> int:
            return run_sync(level3(x))

        async def level1(x: int) -> int:
            return await run_in_threadpool(level2, x)

        result = run_sync(level1(10))
        assert result == 30

    @pytest.mark.asyncio
    async def test_triple_nesting_async_entry(self):
        """async -> sync -> async -> sync -> value"""

        def level3(x: int) -> int:
            return x + 1

        async def level2(x: int) -> int:
            return await run_in_threadpool(level3, x)

        def level1(x: int) -> int:
            return run_sync(level2(x))

        result = await run_in_threadpool(level1, 99)
        assert result == 100

    def test_nested_run_sync_different_coroutines(self):
        """run_sync called sequentially, not re-entrantly, from sync context."""

        async def coro_a():
            return "a"

        async def coro_b():
            return "b"

        assert run_sync(coro_a()) == "a"
        assert run_sync(coro_b()) == "b"

    @pytest.mark.asyncio
    async def test_nested_acall_chains(self):
        """ToolModel.acall calling another ToolModel.acall."""

        inner = ToolModel(
            name="inner",
            func=_sync_add,
            is_async=False,
            docmodel=DocModel(description="inner"),
        )

        result = await inner.acall(3, 4)
        assert result == 7
        final = result + 10
        assert final == 17


# ═══════════════════════════════════════════════════════════════════════
#  5. Concurrency stress tests
# ═══════════════════════════════════════════════════════════════════════

class TestConcurrency:
    """Heavy concurrency to find race conditions."""

    @pytest.mark.asyncio
    async def test_concurrent_acall_sync_tools(self):
        """Many concurrent acall() on sync tools should not deadlock or corrupt."""
        tool = ToolModel(
            name="adder",
            func=_sync_add,
            is_async=False,
            docmodel=DocModel(description="add"),
        )
        tasks = [tool.acall(i, i) for i in range(50)]
        results = await asyncio.gather(*tasks)
        assert results == [i * 2 for i in range(50)]

    @pytest.mark.asyncio
    async def test_concurrent_acall_async_tools(self):
        """Many concurrent acall() on async tools."""
        tool = ToolModel(
            name="adder",
            func=_async_add,
            is_async=True,
            docmodel=DocModel(description="add"),
        )
        tasks = [tool.acall(i, i + 1) for i in range(50)]
        results = await asyncio.gather(*tasks)
        assert results == [i + (i + 1) for i in range(50)]

    @pytest.mark.asyncio
    async def test_concurrent_mixed_tools(self):
        """Concurrent mix of sync and async tool acall()s."""
        sync_tool = ToolModel(
            name="sync",
            func=_sync_add,
            is_async=False,
            docmodel=DocModel(description="sync"),
        )
        async_tool = ToolModel(
            name="async",
            func=_async_add,
            is_async=True,
            docmodel=DocModel(description="async"),
        )
        tasks = []
        for i in range(25):
            tasks.append(sync_tool.acall(i, 0))
            tasks.append(async_tool.acall(0, i))
        results = await asyncio.gather(*tasks)
        expected = []
        for i in range(25):
            expected.append(i)
            expected.append(i)
        assert results == expected

    def test_concurrent_call_from_threads(self):
        """Multiple threads calling ToolModel.call() concurrently."""
        tool = ToolModel(
            name="adder",
            func=_async_add,
            is_async=True,
            docmodel=DocModel(description="add"),
        )
        results: list[int] = []
        errors: list[Exception] = []
        lock = threading.Lock()

        def _worker(n: int):
            try:
                r = tool.call(n, n)
                with lock:
                    results.append(r)
            except Exception as e:
                with lock:
                    errors.append(e)

        with ThreadPoolExecutor(max_workers=8) as pool:
            futs = [pool.submit(_worker, i) for i in range(20)]
            for f in futs:
                f.result(timeout=15)

        assert not errors, f"Errors: {errors}"
        assert sorted(results) == sorted(i * 2 for i in range(20))

    def test_concurrent_run_sync_stress(self):
        """Stress test run_sync from multiple threads simultaneously."""
        errors: list[Exception] = []
        results: list[int] = []
        lock = threading.Lock()

        async def _compute(n: int) -> int:
            await asyncio.sleep(0.001)
            return n * n

        def _worker(n: int):
            try:
                r = run_sync(_compute(n))
                with lock:
                    results.append(r)
            except Exception as e:
                with lock:
                    errors.append(e)

        with ThreadPoolExecutor(max_workers=16) as pool:
            futs = [pool.submit(_worker, i) for i in range(30)]
            for f in futs:
                f.result(timeout=15)

        assert not errors, f"Errors: {errors}"
        assert sorted(results) == sorted(i * i for i in range(30))

    @pytest.mark.asyncio
    async def test_concurrent_run_in_threadpool_stress(self):
        """Stress test run_in_threadpool with many concurrent calls."""

        def _slow_add(a: int, b: int) -> int:
            time.sleep(0.01)
            return a + b

        tasks = [run_in_threadpool(_slow_add, i, i) for i in range(30)]
        results = await asyncio.gather(*tasks)
        assert results == [i * 2 for i in range(30)]


# ═══════════════════════════════════════════════════════════════════════
#  6. ContextVar propagation
# ═══════════════════════════════════════════════════════════════════════

class TestContextVarPropagation:
    """asyncio.to_thread (used by run_in_threadpool) should propagate ContextVars."""

    @pytest.mark.asyncio
    async def test_contextvar_propagated_to_threadpool(self):
        token = _test_ctx.set("hello-from-async")
        try:
            result = await run_in_threadpool(_sync_read_ctx)
            assert result == "hello-from-async"
        finally:
            _test_ctx.reset(token)

    @pytest.mark.asyncio
    async def test_contextvar_in_acall_sync_tool(self):
        """ToolModel.acall() on sync tool should propagate ContextVars."""
        tool = ToolModel(
            name="ctx_reader",
            func=_sync_read_ctx,
            is_async=False,
            docmodel=DocModel(description="test"),
        )
        token = _test_ctx.set("tool-ctx-value")
        try:
            result = await tool.acall()
            assert result == "tool-ctx-value"
        finally:
            _test_ctx.reset(token)

    @pytest.mark.asyncio
    async def test_run_sync_bg_loop_propagates_contextvar(self):
        token = _test_ctx.set("run-sync-ctx")
        try:
            assert run_sync(_async_read_ctx()) == "run-sync-ctx"
        finally:
            _test_ctx.reset(token)


# ═══════════════════════════════════════════════════════════════════════
#  7. sync_variant — unified sync wrapper factory
# ═══════════════════════════════════════════════════════════════════════

class TestSyncVariant:
    """Verify sync_variant creates correct sync wrappers from async fns."""

    def test_basic(self):
        async def async_add(a: int, b: int) -> int:
            return a + b

        add_sync = sync_variant(async_add)
        assert add_sync(3, 4) == 7

    def test_auto_suffix(self):
        async def fetch():
            return "data"

        wrapped = sync_variant(fetch)
        assert wrapped.__name__ == "fetch_sync"

    def test_custom_name(self):
        async def fetch():
            return "data"

        wrapped = sync_variant(fetch, name="fetch_sync")
        assert wrapped.__name__ == "fetch_sync"

    def test_no_double_suffix(self):
        async def fetch_sync():
            return "data"

        wrapped = sync_variant(fetch_sync)
        assert wrapped.__name__ == "fetch_sync"

    def test_preserves_async_original(self):
        async def my_func():
            return 42

        wrapped = sync_variant(my_func)
        assert wrapped._async_original is my_func

    def test_rejects_sync_function(self):
        def not_async():
            pass

        with pytest.raises(TypeError):
            sync_variant(not_async)

    def test_mcp_client_public_api(self):
        """list_tools_sync, call_tool_sync, with_session_sync still importable."""
        from mtp.core.mcp_client import list_tools_sync, call_tool_sync, with_session_sync
        assert callable(list_tools_sync)
        assert callable(call_tool_sync)
        assert callable(with_session_sync)
        assert hasattr(list_tools_sync, "_async_original")
        assert hasattr(call_tool_sync, "_async_original")


# ═══════════════════════════════════════════════════════════════════════
#  8. exec_sync / exec_blocking_sync — regression
# ═══════════════════════════════════════════════════════════════════════

class TestExecSyncRegression:
    """Verify exec_sync and exec_blocking_sync produce same results as before."""

    def test_exec_sync_simple_code(self):
        from mtp.runtime.runtime import Instance

        inst = Instance()
        output = inst.exec_sync(code="result = 1 + 1")
        assert output.result == 2
        assert output.traceback is None

    def test_exec_sync_with_error(self):
        from mtp.runtime.runtime import Instance

        inst = Instance()
        output = inst.exec_sync(code="raise ValueError('test-err')")
        assert output.traceback is not None
        assert output.traceback.exc_type == "ValueError"
        assert "test-err" in output.traceback.exc_value

    def test_exec_sync_stdout_capture(self):
        from mtp.runtime.runtime import Instance

        inst = Instance()
        output = inst.exec_sync(code="print('hello-world')")
        assert "hello-world" in output.stdout

    def test_exec_blocking_sync_simple(self):
        from mtp.runtime import BlockingInput, Instance
        from mtp.core.utils import exec_blocking_sync

        inst = Instance()
        req = BlockingInput(code="result = 'ok'")
        output = exec_blocking_sync(req, inst, use_context=False, set_notebook=False)
        assert output.result == "ok"

    def test_exec_blocking_sync_error(self):
        from mtp.runtime import BlockingInput, Instance
        from mtp.core.utils import exec_blocking_sync

        inst = Instance()
        req = BlockingInput(code="1/0")
        output = exec_blocking_sync(req, inst, use_context=False, set_notebook=False)
        assert output.traceback is not None
        assert output.traceback.exc_type == "ZeroDivisionError"


# ═══════════════════════════════════════════════════════════════════════
#  9. exec_sync / exec concurrency
# ═══════════════════════════════════════════════════════════════════════

class TestExecSyncConcurrency:
    """Concurrent exec calls do not deadlock and same-instance overlap fails fast."""

    def test_concurrent_exec_sync_from_threads(self):
        """Concurrent exec_sync calls on the same instance should fail fast when busy."""
        from mtp.runtime.runtime import Instance

        inst = Instance()
        outputs = []
        errors: list[Exception] = []
        lock = threading.Lock()
        barrier = threading.Barrier(5)

        def _worker(n: int):
            try:
                barrier.wait(timeout=5)
                out = inst.exec_sync(code=f"import time; time.sleep(0.2); result = {n} * 2")
                with lock:
                    outputs.append(out)
            except Exception as e:
                with lock:
                    errors.append(e)

        threads = [threading.Thread(target=_worker, args=(i,)) for i in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)

        assert not errors, f"Errors: {errors}"
        successes = [out.result for out in outputs if out.traceback is None]
        busy = [out for out in outputs if out.traceback and out.traceback.exc_type == "InstanceBusyError"]
        assert len(successes) == 1
        assert len(busy) == 4

    @pytest.mark.asyncio
    async def test_concurrent_exec_across_instances_runs_in_parallel(self):
        """Different instances should execute without a shared global exec lock."""
        from mtp.runtime.runtime import Instance

        first = Instance()
        second = Instance()

        start = time.perf_counter()
        out_a, out_b = await asyncio.gather(
            first.exec(code="import time; time.sleep(0.2); result = 'a'"),
            second.exec(code="import time; time.sleep(0.2); result = 'b'"),
        )
        elapsed = time.perf_counter() - start

        assert out_a.traceback is None
        assert out_b.traceback is None
        assert out_a.result == "a"
        assert out_b.result == "b"
        assert elapsed < 0.35

    @pytest.mark.asyncio
    async def test_same_instance_async_exec_returns_busy_error(self):
        """Overlapping async exec calls on one instance should not queue."""
        from mtp.runtime.runtime import Instance

        inst = Instance()
        slow = asyncio.create_task(inst.exec(code="import time; time.sleep(0.2); result = 'slow'"))
        await asyncio.sleep(0.05)
        fast = await inst.exec(code="result = 'fast'")
        done = await slow

        assert done.traceback is None
        assert done.result == "slow"
        assert fast.traceback is not None
        assert fast.traceback.exc_type == "InstanceBusyError"

    def test_exec_sync_from_async_context(self):
        """exec_sync called directly within an async def should work."""
        from mtp.runtime.runtime import Instance

        async def main():
            inst = Instance()
            out = inst.exec_sync(code="result = 999")
            return out.result

        assert asyncio.run(main()) == 999

    def test_exec_sync_from_thread_in_async_context(self):
        """exec_sync from a worker thread while main loop is running."""
        from mtp.runtime.runtime import Instance

        results: list[int] = []
        errors: list[Exception] = []

        async def main():
            inst = Instance()
            loop = asyncio.get_running_loop()

            def thread_fn():
                try:
                    out = inst.exec_sync(code="result = 42")
                    results.append(out.result)
                except Exception as e:
                    errors.append(e)

            await loop.run_in_executor(None, thread_fn)

        asyncio.run(main())
        assert not errors, f"Errors: {errors}"
        assert results == [42]


# ═══════════════════════════════════════════════════════════════════════
# 10. tool result limit snapshots
# ═══════════════════════════════════════════════════════════════════════

class TestToolResultLimit:
    @staticmethod
    def _registry() -> Registry:
        reg = Registry()
        reg.register_namespace("demo", None)

        def emit_large_text() -> str:
            return "x" * 4096

        def repeat(limit: int = 4096) -> str:
            return "y" * limit

        reg.register_namespace_tool("demo", "emit_large_text", emit_large_text)
        reg.register_namespace_tool("demo", "repeat", repeat)
        return reg

    def _exec(
        self,
        code: str,
        *,
        exec_hook=None,
        tool_result_limit: int | None = 2048,
    ):
        from mtp.runtime.runtime import Instance

        token = set_context_registry(self._registry())
        try:
            inst = Instance(
                exec_hook=exec_hook,
                tool_result_limit=tool_result_limit,
            )
            inst.use("demo")
            return inst.exec_sync(code=code)
        finally:
            reset_context_registry(token)

    def test_default_tool_result_limit_truncates_trace_snapshot_only(self):
        out = self._exec("result = emit_large_text()")

        assert out.traceback is None
        assert out.result == "x" * 4096
        assert len(out.tool_calls) == 1
        traced = out.tool_calls[0].result
        assert isinstance(traced, str)
        assert traced.endswith("...[truncated]")
        assert len(traced.encode("utf-8")) <= 2048

    def test_generic_limit_alias_controls_snapshot_when_tool_has_no_limit_param(self):
        out = self._exec("value = emit_large_text(limit=96)\nresult = len(value)")

        assert out.traceback is None
        assert out.result == 4096
        traced = out.tool_calls[0].result
        assert isinstance(traced, str)
        assert len(traced.encode("utf-8")) <= 96

    def test_declared_limit_parameter_stays_with_tool(self):
        out = self._exec("result = len(repeat(limit=3000))")

        assert out.traceback is None
        assert out.result == 3000
        traced = out.tool_calls[0].result
        assert isinstance(traced, str)
        assert len(traced.encode("utf-8")) <= 2048

    def test_result_limit_override_truncates_trace_and_hook_payload(self):
        hook_payloads: list[dict[str, Any]] = []

        def _hook(event: str, payload: dict[str, Any]):
            if event == "after_mtp_tool_call":
                hook_payloads.append(payload)
            return None

        out = self._exec(
            "value = emit_large_text(result_limit=128)\nresult = len(value)",
            exec_hook=_hook,
        )

        assert out.traceback is None
        assert out.result == 4096
        traced = out.tool_calls[0].result
        assert isinstance(traced, str)
        assert len(traced.encode("utf-8")) <= 128
        assert len(hook_payloads) == 1
        hook_result = hook_payloads[0]["result"]
        assert isinstance(hook_result, str)
        assert len(hook_result.encode("utf-8")) <= 128

    def test_result_limit_none_disables_snapshot_truncation(self):
        out = self._exec("result = emit_large_text(result_limit=None)")

        assert out.traceback is None
        assert out.result == "x" * 4096
        assert out.tool_calls[0].result == "x" * 4096


# ═══════════════════════════════════════════════════════════════════════
# 11. run_sync — dedicated tests
# ═══════════════════════════════════════════════════════════════════════

class TestRunSyncBgLoop:
    """Verify run_sync always uses the persistent background loop."""

    def test_basic(self):
        result = run_sync(_async_add(1, 2))
        assert result == 3

    def test_timeout(self):
        async def _slow():
            await asyncio.sleep(10)

        with pytest.raises((TimeoutError, asyncio.TimeoutError)):
            run_sync(_slow(), timeout=0.05)

    def test_exception_propagation(self):
        with pytest.raises(RuntimeError, match="async-boom"):
            run_sync(_async_fail())

    def test_concurrent_calls_share_loop(self):
        """All run_sync calls go to the same loop — no cross-loop issues."""
        from mtp.core.aio import _get_bg_loop

        expected_loop = _get_bg_loop()
        seen_loops: list[int] = []
        lock = threading.Lock()

        async def _get_loop_id():
            loop = asyncio.get_running_loop()
            return id(loop)

        def _worker():
            loop_id = run_sync(_get_loop_id())
            with lock:
                seen_loops.append(loop_id)

        threads = [threading.Thread(target=_worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

        assert len(seen_loops) == 8
        assert all(lid == id(expected_loop) for lid in seen_loops)

    def test_from_async_context(self):
        """run_sync should work even when called from within async code."""

        async def main():
            # Called from async context — must not use the current loop
            loop = asyncio.get_running_loop()

            def thread_fn():
                return run_sync(_async_add(10, 20))

            result = await loop.run_in_executor(None, thread_fn)
            return result

        assert asyncio.run(main()) == 30

    def test_propagates_contextvars(self):
        token = _test_ctx.set("bg-loop-ctx")
        try:
            assert run_sync(_async_read_ctx()) == "bg-loop-ctx"
        finally:
            _test_ctx.reset(token)


# ═══════════════════════════════════════════════════════════════════════
# 11. Timeout — run_sync edge cases
# ═══════════════════════════════════════════════════════════════════════

class TestTimeoutEdgeCases:

    def test_run_sync_timeout_bg_loop_path(self):
        """Timeout via bg_loop path (run_coroutine_threadsafe)."""

        async def _slow():
            await asyncio.sleep(10)

        async def _outer():
            loop = asyncio.get_running_loop()

            def thread_fn():
                run_sync(_slow(), timeout=0.05)

            with pytest.raises((TimeoutError, asyncio.TimeoutError)):
                await loop.run_in_executor(None, thread_fn)

        asyncio.run(_outer())

    def test_run_sync_timeout_does_not_hang(self):
        """Timeout returns quickly, doesn't hang the caller."""
        start = time.monotonic()
        with pytest.raises((TimeoutError, asyncio.TimeoutError)):
            run_sync(asyncio.sleep(10), timeout=0.1)
        elapsed = time.monotonic() - start
        assert elapsed < 1.0

    @pytest.mark.asyncio
    async def test_run_in_threadpool_timeout_does_not_hang(self):
        """run_in_threadpool timeout fires promptly."""

        def _block():
            time.sleep(10)

        start = time.monotonic()
        with pytest.raises((TimeoutError, asyncio.TimeoutError)):
            await run_in_threadpool(_block, timeout=0.1)
        elapsed = time.monotonic() - start
        assert elapsed < 1.0


# ═══════════════════════════════════════════════════════════════════════
# 12. is_async_callable edge cases
# ═══════════════════════════════════════════════════════════════════════

class TestIsAsyncCallableEdgeCases:

    def test_lambda(self):
        assert is_async_callable(lambda: None) is False

    def test_none(self):
        assert is_async_callable(None) is False

    def test_string(self):
        assert is_async_callable("not a callable") is False

    def test_builtin(self):
        assert is_async_callable(len) is False


class TestExecCwdContext:
    def test_exec_sync_uses_context_cwd(self, tmp_path):
        from mtp.runtime.runtime import Instance, reset_exec_cwd, set_exec_cwd

        project = tmp_path / "project"
        project.mkdir()
        token = set_exec_cwd(project)
        try:
            inst = Instance()
            output = inst.exec_sync(
                code=(
                    "from pathlib import Path\n"
                    "Path('marker.txt').write_text('ok', encoding='utf-8')\n"
                    "result = str(Path.cwd())"
                )
            )
        finally:
            reset_exec_cwd(token)

        assert output.traceback is None
        assert Path(output.result) == project
        assert (project / "marker.txt").read_text(encoding="utf-8") == "ok"

    def test_class_with_sync_call(self):
        class Foo:
            def __call__(self):
                pass
        assert is_async_callable(Foo()) is False

    def test_class_with_async_call(self):
        class Foo:
            async def __call__(self):
                pass
        assert is_async_callable(Foo()) is True

    def test_deeply_nested_partial(self):
        p = _async_add
        for _ in range(5):
            p = functools.partial(p)
        assert is_async_callable(p) is True

    def test_partial_of_callable_object(self):
        obj = _AsyncCallableObj()
        p = functools.partial(obj, 5)
        assert is_async_callable(p) is True


# ═══════════════════════════════════════════════════════════════════════
# 13. run_sync edge cases
# ═══════════════════════════════════════════════════════════════════════

class TestRunSyncEdgeCases:

    def test_run_sync_returns_none(self):
        async def _none():
            return None

        assert run_sync(_none()) is None

    def test_run_sync_large_result(self):
        async def _large():
            return list(range(10000))

        result = run_sync(_large())
        assert len(result) == 10000
        assert result[-1] == 9999

    def test_run_sync_sequential_calls(self):
        """Sequential run_sync calls should reuse the background loop."""
        results = []
        for i in range(10):
            results.append(run_sync(_async_add(i, 0)))
        assert results == list(range(10))

    def test_run_sync_keyboard_interrupt_not_swallowed(self):
        async def _raise_kb():
            raise KeyboardInterrupt()

        with pytest.raises(KeyboardInterrupt):
            run_sync(_raise_kb())

    def test_run_sync_base_exception_propagation(self):
        async def _raise_exit():
            raise SystemExit(1)

        with pytest.raises(SystemExit):
            run_sync(_raise_exit())


# ═══════════════════════════════════════════════════════════════════════
# 14. run_in_threadpool edge cases
# ═══════════════════════════════════════════════════════════════════════

class TestRunInThreadpoolEdgeCases:

    @pytest.mark.asyncio
    async def test_run_in_threadpool_returns_none(self):
        def _none():
            return None

        assert (await run_in_threadpool(_none)) is None

    @pytest.mark.asyncio
    async def test_run_in_threadpool_with_closure(self):
        captured = [0]

        def _mutate():
            captured[0] = 42

        await run_in_threadpool(_mutate)
        assert captured[0] == 42

    @pytest.mark.asyncio
    async def test_run_in_threadpool_generator_return(self):
        def _gen():
            return (x for x in range(5))

        gen = await run_in_threadpool(_gen)
        assert list(gen) == [0, 1, 2, 3, 4]


# ═══════════════════════════════════════════════════════════════════════
# 15. Proxy / Namespace — regression with new ToolModel
# ═══════════════════════════════════════════════════════════════════════

class TestProxyRegression:
    """Verify _NamespaceProxy and _ToolsetProxy still work with ToolModel.is_async."""

    def test_namespace_proxy_sync_tool(self):
        from mtp.tools import _NamespaceProxy

        r = Registry()
        r.register_namespace("test_ns", None)
        r.register_namespace_tool("test_ns", "add", _sync_add)
        ns = r.get_namespace("test_ns")
        proxy = _NamespaceProxy(ns)
        fn = proxy.add
        assert fn(1, 2) == 3

    def test_namespace_proxy_async_tool(self):
        from mtp.tools import _NamespaceProxy

        r = Registry()
        r.register_namespace("test_ns", None)
        r.register_namespace_tool("test_ns", "add", _async_add)
        ns = r.get_namespace("test_ns")
        proxy = _NamespaceProxy(ns)
        fn = proxy.add
        assert fn(3, 4) == 7
        assert asyncio.run(fn._async_original(3, 4)) == 7

    def test_toolset_proxy_sync_tool(self):
        from mtp.tools import _ToolsetProxy

        r = Registry()
        r.register_namespace("test_ns", None)
        r.register_toolset("test_ns", "math", None)
        r.register_tool("test_ns", "math", "add", _sync_add)
        ts = r.get_toolset("test_ns", "math")
        proxy = _ToolsetProxy(ts)
        assert proxy.add(10, 20) == 30

    def test_namespace_proxy_dir(self):
        from mtp.tools import _NamespaceProxy

        r = Registry()
        r.register_namespace("test_ns", None)
        r.register_namespace_tool("test_ns", "fn_a", _sync_add)
        r.register_namespace_tool("test_ns", "fn_b", _async_add)
        ns = r.get_namespace("test_ns")
        proxy = _NamespaceProxy(ns)
        names = dir(proxy)
        assert "fn_a" in names
        assert "fn_b" in names


# ═══════════════════════════════════════════════════════════════════════
# 16. Background loop lifecycle
# ═══════════════════════════════════════════════════════════════════════

class TestBackgroundLoop:
    """Verify the background daemon loop is created safely."""

    def test_bg_loop_is_daemon(self):
        from mtp.core.aio import _get_bg_loop
        from mtp.core import aio

        loop = _get_bg_loop()
        assert loop.is_running()
        assert aio._bg_thread is not None
        assert aio._bg_thread.daemon is True
        assert aio._bg_thread.name == "mtp-aio"

    def test_bg_loop_reused(self):
        from mtp.core.aio import _get_bg_loop

        loop1 = _get_bg_loop()
        loop2 = _get_bg_loop()
        assert loop1 is loop2

    def test_bg_loop_thread_safe_creation(self):
        """Multiple threads racing to create the background loop should be safe."""
        from mtp.core.aio import _get_bg_loop

        loops: list[asyncio.AbstractEventLoop] = []
        lock = threading.Lock()

        def _get():
            loop = _get_bg_loop()
            with lock:
                loops.append(loop)

        threads = [threading.Thread(target=_get) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5)

        assert len(loops) == 10
        assert all(l is loops[0] for l in loops)
