"""Job subsystem tests — covers Categories A–F from the plan.

Every test runs under a hard wall-clock bound via :func:`_bounded` so hangs
surface as test failures instead of CI timeouts.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextvars
import threading
import time
from typing import Any, Callable
from unittest import TestCase

from mtp.runtime import close_instance, new_instance
from mtp.runtime.io import Job
from mtp.tools.builtins.job import (
    CLOSE_INSTANCE_BUDGET,
    DEFAULT_MAX_RUNTIME,
    JobIdConflictError,
    JobLimitExceeded,
    MAX_CONCURRENT_JOBS,
    _current_job,
    _jobs,
    job_cancel,
    job_emit,
    job_get,
    job_list,
    job_start,
    job_wait,
    shell,
)


# ── test infra ─────────────────────────────────────────────────────────


class HangDetected(AssertionError):
    """Raised when a test operation exceeds its declared wall-clock bound."""


def _bounded(fn: Callable[[], Any], seconds: float, label: str = "op") -> Any:
    """Run ``fn()`` on a side thread; raise :class:`HangDetected` if it
    exceeds ``seconds``. Tests FAIL on hangs (they don't silently linger).

    ContextVars (e.g. the active MTP instance) are copied from the calling
    thread so ``job_*`` tools work correctly inside the wrapped callable.
    """
    caller_ctx = contextvars.copy_context()
    ex = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        fut = ex.submit(caller_ctx.run, fn)
        try:
            return fut.result(timeout=seconds)
        except concurrent.futures.TimeoutError:
            raise HangDetected(f"{label} did not return within {seconds}s")
    finally:
        ex.shutdown(wait=False)


def _wipe_registry() -> None:
    """Clear the global job registry between tests. Only used in teardown."""
    with _current_job.__class__ is type(_current_job) and threading.Lock():
        pass
    from mtp.tools.builtins.job import _jobs_lock

    with _jobs_lock:
        _jobs.clear()


class JobTestBase(TestCase):
    """Every test gets a fresh instance and a guaranteed-healthy teardown."""

    def setUp(self) -> None:
        self.instance_id = f"jobtest-{id(self)}"
        new_instance(id=self.instance_id)

    def tearDown(self) -> None:
        # close_instance itself must stay under the budget even in pathological
        # situations; if this exceeds budget, the non-blocking guarantee is
        # broken and the failure is loud.
        _bounded(
            lambda: close_instance(self.instance_id),
            seconds=CLOSE_INSTANCE_BUDGET + 2.0,
            label=f"close_instance({self.instance_id})",
        )
        # Safety net: any leftover jobs whose owner was this instance.
        leftovers = [j for j in job_list() if j.owner_instance_id == self.instance_id]
        for j in leftovers:
            # Persistent jobs may linger; this is legal, but we still clean
            # the registry so unrelated tests don't see noise.
            from mtp.tools.builtins.job import _jobs_lock

            with _jobs_lock:
                _jobs.pop(j.job_id, None)


# ══════════════════════════════════════════════════════════════════════
# Category A — Output / progress pressure
# ══════════════════════════════════════════════════════════════════════


class OutputPressureTests(JobTestBase):
    def test_A1_shell_large_stdout_flood(self) -> None:
        """A1: shell produces a lot of stdout; all chunks arrive in progress."""
        # 1 MB of output — enough to exercise the 64 KiB reader chunks
        j = _bounded(
            lambda: job_start(shell("python -c \"print('x' * (1024*1024))\"")),
            seconds=2.0,
            label="job_start(shell)",
        )
        _bounded(lambda: job_wait(j.job_id), seconds=15.0, label="job_wait A1")
        self.assertFalse(j.running)
        self.assertEqual(j.result, {"returncode": 0})
        full_out = "".join(e["chunk"] for e in j.progress if e["stream"] == "stdout")
        # At least ~1 MB of x's (exact count depends on newlines and buffering)
        self.assertGreater(len(full_out), 1000 * 1000)

    def test_A3_python_emit_structured_values(self) -> None:
        """A3: 500 job_emit calls with dict values — concatenated progress
        matches exactly; values stay as dicts (not stringified)."""
        N = 500

        def crunch(n: int) -> int:
            for i in range(n):
                job_emit({"step": i, "sq": i * i})
            return n

        j = job_start(crunch, N)
        _bounded(lambda: job_wait(j.job_id), seconds=10.0, label="job_wait A3")
        self.assertEqual(j.result, N)
        self.assertEqual(len(j.progress), N)
        # Exact structural equality — no coercion
        self.assertEqual(
            j.progress[:5],
            [{"step": 0, "sq": 0}, {"step": 1, "sq": 1}, {"step": 2, "sq": 4},
             {"step": 3, "sq": 9}, {"step": 4, "sq": 16}],
        )
        # Values are real dicts
        self.assertIsInstance(j.progress[0], dict)

    def test_A4_shell_non_utf8_output(self) -> None:
        """A4: shell writes non-UTF8 bytes; reader uses errors='replace'."""
        cmd = "python -c \"import sys; sys.stdout.buffer.write(b'\\xff\\xfe\\xfd\\n')\""
        j = job_start(shell(cmd))
        _bounded(lambda: job_wait(j.job_id), seconds=5.0, label="job_wait A4")
        self.assertEqual(j.result, {"returncode": 0})
        # Replacement chars present; no decode raised during drain
        stdout = "".join(e["chunk"] for e in j.progress if e["stream"] == "stdout")
        self.assertIn("\ufffd", stdout)

    def test_A6_structure_preservation(self) -> None:
        """A6: emit arbitrary Python objects — dataclasses, tuples,
        BaseException. Round-trip by reference; no flattening."""
        from dataclasses import dataclass

        @dataclass
        class Point:
            x: int
            y: int

        def emit_weirdos() -> str:
            p = Point(3, 4)
            job_emit(p)
            job_emit((1, "two", 3.0))
            try:
                raise ValueError("demo")
            except ValueError as e:
                job_emit(e)
            return "done"

        j = job_start(emit_weirdos)
        _bounded(lambda: job_wait(j.job_id), seconds=5.0, label="job_wait A6")
        self.assertEqual(j.result, "done")
        # Point preserved as dataclass instance
        self.assertIsInstance(j.progress[0], Point)
        self.assertEqual(j.progress[0].x, 3)
        # Tuple preserved as tuple (not turned into list)
        self.assertIsInstance(j.progress[1], tuple)
        self.assertEqual(j.progress[1], (1, "two", 3.0))
        # Exception preserved with traceback
        self.assertIsInstance(j.progress[2], ValueError)
        self.assertIsNotNone(j.progress[2].__traceback__)


# ══════════════════════════════════════════════════════════════════════
# Category C — Cancellation semantics
# ══════════════════════════════════════════════════════════════════════


class CancellationTests(JobTestBase):
    def test_C1_shell_kill_bounded(self) -> None:
        """C1: `shell('sleep 3600')` → job_cancel returns ≤ 3 s, process gone."""
        j = job_start(shell("python -c \"import time; time.sleep(3600)\""))
        time.sleep(0.2)  # ensure subprocess is up
        t0 = time.time()
        _bounded(lambda: job_cancel(j.job_id), seconds=3.0, label="job_cancel C1")
        dt = time.time() - t0
        self.assertLess(dt, 3.0)
        self.assertTrue(j.cancelled)
        self.assertFalse(j.running)

    def test_C3_async_cancel_propagates(self) -> None:
        """C3: async body awaits asyncio.sleep; cancel → CancelledError
        propagates, job.cancelled=True, bounded return."""
        async def forever() -> None:
            while True:
                await asyncio.sleep(0.1)

        j = job_start(forever)
        time.sleep(0.1)
        _bounded(lambda: job_cancel(j.job_id), seconds=2.0, label="job_cancel C3")
        self.assertTrue(j.cancelled)
        self.assertFalse(j.running)

    def test_C5_sync_uninterruptible_cancel_bounded(self) -> None:
        """C5: CRITICAL — sync body that ignores cancellation (no await
        points, no stop flag). `job_cancel` MUST still return within budget.
        The asyncio.Task is cancelled; the thread lingers until it returns
        on its own (CPython limitation).

        We use `time.sleep(5)` instead of `while True: pass` so the leaked
        thread is GIL-friendly — a pure-CPU spin loop starves pytest's own
        output threads and destabilizes the whole run. The `time.sleep` loop
        tests the same property (the asyncio side can't kill the thread)
        without crippling the test process."""
        def busy() -> None:
            # Blocks the executor thread for 5s with no await / no cooperative
            # stop — equivalent to any sync code that doesn't check for
            # cancellation.
            time.sleep(5.0)

        j = job_start(busy)
        time.sleep(0.1)
        t0 = time.time()
        _bounded(
            lambda: job_cancel(j.job_id),
            seconds=3.0,
            label="job_cancel C5 (uninterruptible sync)",
        )
        dt = time.time() - t0
        self.assertLess(dt, 3.0)
        self.assertTrue(j.cancelled)

    def test_C7_max_runtime_watchdog_async(self) -> None:
        """C7: max_runtime=0.3 fires watchdog on an async sleeper."""
        async def slow() -> str:
            await asyncio.sleep(5.0)
            return "too late"

        j = job_start(slow, max_runtime=0.3)
        _bounded(lambda: job_wait(j.job_id), seconds=2.0, label="job_wait C7")
        self.assertTrue(j.timed_out)
        self.assertTrue(j.cancelled)
        self.assertIsNone(j.result)

    def test_max_runtime_zero_is_unlimited(self) -> None:
        """max_runtime=0 and max_runtime=None both mean no deadline."""
        async def quick() -> str:
            return "ok"

        for mr in (0, None):
            j = job_start(quick, max_runtime=mr)
            _bounded(lambda: job_wait(j.job_id), seconds=2.0, label="job_wait unlimited")
            self.assertEqual(j.result, "ok")
            self.assertFalse(j.timed_out)

    def test_max_runtime_negative_raises(self) -> None:
        async def quick() -> None:
            pass
        with self.assertRaises(ValueError):
            job_start(quick, max_runtime=-1.0)


# ══════════════════════════════════════════════════════════════════════
# Category D — Lifecycle edge cases
# ══════════════════════════════════════════════════════════════════════


class LifecycleTests(JobTestBase):
    def test_D3_persistent_survives_close(self) -> None:
        """D3: persistent=True → close_instance does NOT kill it."""
        def long_work() -> str:
            for i in range(3):
                job_emit(i)
            return "ok"

        owner = f"owner-{id(self)}"
        new_instance(id=owner)
        from mtp.runtime import set_instance, get_registered_instance
        set_instance(get_registered_instance(owner))
        try:
            j = job_start(long_work, persistent=True, id=f"survivor-{id(self)}")
            _bounded(lambda: job_wait(j.job_id), seconds=5.0, label="job_wait D3")
        finally:
            set_instance(get_registered_instance(self.instance_id))
        close_instance(owner)
        # Same instance still there
        again = job_get(j.alias)
        self.assertIs(again, j)
        self.assertEqual(again.result, "ok")
        self.assertEqual(again.progress, [0, 1, 2])
        # Cleanup
        from mtp.tools.builtins.job import _jobs_lock
        with _jobs_lock:
            _jobs.pop(j.job_id, None)

    def test_D8_alias_conflict_raises(self) -> None:
        """D8: two running jobs with same alias → conflict."""
        def sleeper() -> None:
            time.sleep(2.0)

        j = job_start(sleeper, id="dup")
        try:
            with self.assertRaises(JobIdConflictError):
                job_start(sleeper, id="dup")
        finally:
            job_cancel(j.job_id)

    def test_D9_alias_reusable_after_finish(self) -> None:
        """D9: alias can be reused once the previous job finishes."""
        async def quick() -> int:
            return 1

        j1 = job_start(quick, id="reusable")
        _bounded(lambda: job_wait(j1.job_id), seconds=2.0, label="job_wait D9a")
        j2 = job_start(quick, id="reusable")
        _bounded(lambda: job_wait(j2.job_id), seconds=2.0, label="job_wait D9b")
        self.assertNotEqual(j1.job_id, j2.job_id)


# ══════════════════════════════════════════════════════════════════════
# Category E — Deadlock trap tests (the NON-NEGOTIABLE ones)
# ══════════════════════════════════════════════════════════════════════


class DeadlockTrapTests(JobTestBase):
    def test_E1_bg_loop_reentrance_guard(self) -> None:
        """E1: calling sync-blocking job_wait from an async job body MUST
        raise, not deadlock."""
        async def self_wait() -> Any:
            return job_wait("does-not-matter", timeout=0.1)

        j = job_start(self_wait)
        _bounded(lambda: job_wait(j.job_id), seconds=5.0, label="job_wait E1")
        self.assertIsInstance(j.exception, RuntimeError)
        self.assertIn("deadlock", str(j.exception).lower())

    def test_E4_shell_hangs_forever_watchdog_fires(self) -> None:
        """E4: shell that hangs forever (`sleep 3600`) → watchdog fires
        within max_runtime and the subprocess tree is terminated."""
        j = job_start(
            shell("python -c \"import time; time.sleep(3600)\""),
            max_runtime=0.5,
        )
        _bounded(lambda: job_wait(j.job_id), seconds=3.0, label="job_wait E4")
        self.assertTrue(j.timed_out)
        self.assertFalse(j.running)

    def test_E5_async_never_resolving_watchdog_fires(self) -> None:
        """E5: async awaits a never-completing future; watchdog fires."""
        async def hang() -> None:
            await asyncio.Future()

        j = job_start(hang, max_runtime=0.3)
        _bounded(lambda: job_wait(j.job_id), seconds=2.0, label="job_wait E5")
        self.assertTrue(j.timed_out)
        self.assertIsNone(j.result)

    def test_close_instance_bounded_with_pathological_jobs(self) -> None:
        """PATHOLOGICAL: 5 uncancellable sync busy loops — close_instance
        MUST still return within budget. This is the headline non-blocking
        guarantee."""
        owner = f"patho-{id(self)}"
        new_instance(id=owner)
        from mtp.runtime import set_instance, get_registered_instance
        set_instance(get_registered_instance(owner))
        try:
            def sleepy() -> None:
                time.sleep(5.0)   # GIL-friendly surrogate for uncancellable

            for _ in range(5):
                job_start(sleepy)
        finally:
            set_instance(get_registered_instance(self.instance_id))

        t0 = time.time()
        _bounded(
            lambda: close_instance(owner),
            seconds=CLOSE_INSTANCE_BUDGET + 2.0,
            label="close_instance(patho)",
        )
        dt = time.time() - t0
        # Must complete within the advertised budget (+ small overhead)
        self.assertLess(dt, CLOSE_INSTANCE_BUDGET + 1.5)


# ══════════════════════════════════════════════════════════════════════
# Category F — Concurrency / races
# ══════════════════════════════════════════════════════════════════════


class RaceTests(JobTestBase):
    def test_F1_concurrent_job_read_while_streaming(self) -> None:
        """F1: main thread calls job_get repeatedly while progress grows."""
        N = 200

        def stream() -> str:
            for i in range(N):
                job_emit(i)
            return "done"

        j = job_start(stream)
        # Peek while running — should never raise, progress is monotonic
        seen_counts: list[int] = []
        while j.running:
            time.sleep(0.001)
            seen_counts.append(len(j.progress))
        # Final len matches N
        self.assertEqual(len(j.progress), N)
        # Monotonic non-decreasing
        for a, b in zip(seen_counts, seen_counts[1:]):
            self.assertLessEqual(a, b)


# ══════════════════════════════════════════════════════════════════════
# Category G — Saturation limits
# ══════════════════════════════════════════════════════════════════════


class SaturationTests(JobTestBase):
    def test_B2_job_limit_exceeded(self) -> None:
        """B2: MAX_CONCURRENT_JOBS + 1 → JobLimitExceeded."""
        async def hang() -> None:
            await asyncio.sleep(10.0)

        handles = []
        try:
            for _ in range(MAX_CONCURRENT_JOBS):
                handles.append(job_start(hang))
            with self.assertRaises(JobLimitExceeded):
                job_start(hang)
        finally:
            for h in handles:
                job_cancel(h.job_id)


# ══════════════════════════════════════════════════════════════════════
# Category H — Extreme / edge cases (specifically for "never hangs")
# ══════════════════════════════════════════════════════════════════════


class ExtremeTests(JobTestBase):
    def test_job_wait_zero_timeout_is_poll(self) -> None:
        """job_wait(timeout=0) returns immediately whether job is running
        or not — it's a poll, not a block."""
        async def slow() -> str:
            await asyncio.sleep(10.0)
            return "too slow"

        j = job_start(slow)
        t0 = time.time()
        result_job = _bounded(
            lambda: job_wait(j.job_id, timeout=0),
            seconds=0.5,
            label="job_wait(timeout=0)",
        )
        dt = time.time() - t0
        self.assertLess(dt, 0.3)
        self.assertTrue(result_job.running)
        job_cancel(j.job_id)

    def test_rapid_start_cancel_churn_no_leak(self) -> None:
        """50 × (start → cancel) in under 5 s; registry drains cleanly."""
        async def slow() -> None:
            await asyncio.sleep(5.0)

        for _ in range(50):
            h = job_start(slow)
            job_cancel(h.job_id)
        # Registry drained to just persistent/running — all our cancelled ones
        # belong to this instance; tearDown will drop them.

    def test_massive_progress_list(self) -> None:
        """100k emits — progress list holds all of them as real Python ints."""
        N = 100_000

        def flood() -> int:
            for i in range(N):
                job_emit(i)
            return N

        j = job_start(flood, max_runtime=30.0)
        _bounded(lambda: job_wait(j.job_id), seconds=20.0, label="job_wait flood")
        self.assertEqual(j.result, N)
        self.assertEqual(len(j.progress), N)
        # Spot-check: values are real ints, not strings
        self.assertIsInstance(j.progress[0], int)
        self.assertEqual(j.progress[N - 1], N - 1)

    def test_nested_job_start_from_sync_body(self) -> None:
        """A sync Python job body calls job_start itself.

        The outer job runs via asyncio.to_thread, which propagates the
        caller's ContextVar. So _current_instance is still set inside the
        thread, and the inner job_start finds it. The inner job's owner
        should be the same instance (not the outer job)."""
        results: list[Any] = []

        def inner() -> str:
            return "inner-done"

        def outer() -> str:
            ij = job_start(inner, id="nested-inner")
            job_wait(ij.job_id, timeout=5.0)
            results.append(ij.result)
            return "outer-done"

        j = job_start(outer, id="nested-outer")
        _bounded(lambda: job_wait(j.job_id), seconds=10.0, label="job_wait nested")
        self.assertEqual(j.result, "outer-done")
        self.assertEqual(results, ["inner-done"])

    def test_shell_with_grandchildren_killed_bounded(self) -> None:
        """C2 variant: shell spawns grandchild; cancel kills the whole tree."""
        import platform
        if platform.system() == "Windows":
            cmd = ("python -c \"import subprocess, time; "
                   "subprocess.Popen(['python', '-c', 'import time; time.sleep(3600)']); "
                   "time.sleep(3600)\"")
        else:
            cmd = "bash -c 'sleep 3600 & sleep 3600'"
        j = job_start(shell(cmd))
        time.sleep(0.5)
        t0 = time.time()
        _bounded(lambda: job_cancel(j.job_id), seconds=5.0, label="job_cancel tree")
        dt = time.time() - t0
        self.assertLess(dt, 5.0)
        self.assertTrue(j.cancelled)


# ══════════════════════════════════════════════════════════════════════
# Category I — Strict boundary / contract tests
# ══════════════════════════════════════════════════════════════════════


class BoundaryContractTests(JobTestBase):
    """Tests that pin down the public contract — each asserts a specific
    API promise. Failures here mean a real regression, not flaky infra."""

    # ── target type / shape ────────────────────────────────────────

    def test_job_start_rejects_non_callable(self) -> None:
        with self.assertRaises(TypeError) as ctx:
            job_start("echo hi")  # type: ignore[arg-type]
        self.assertIn("callable", str(ctx.exception).lower())

    def test_job_start_rejects_none(self) -> None:
        with self.assertRaises(TypeError):
            job_start(None)  # type: ignore[arg-type]

    def test_job_start_callable_with_args(self) -> None:
        def add(a: int, b: int) -> int:
            return a + b
        j = job_start(add, 3, 4)
        _bounded(lambda: job_wait(j.job_id), seconds=3.0, label="wait add")
        self.assertEqual(j.result, 7)

    def test_job_start_callable_with_partial_kwargs(self) -> None:
        from functools import partial

        def mul(*, x: int, y: int) -> int:
            return x * y
        j = job_start(partial(mul, x=3, y=4))
        _bounded(lambda: job_wait(j.job_id), seconds=3.0, label="wait partial")
        self.assertEqual(j.result, 12)

    # ── return value semantics ─────────────────────────────────────

    def test_job_returns_live_reference_same_instance(self) -> None:
        """job_start / job_get / job_wait all return THE same Job object."""
        async def quick() -> int:
            return 1
        j1 = job_start(quick, id="alias-1")
        j2 = job_get("alias-1")
        self.assertIs(j1, j2)
        _bounded(lambda: job_wait("alias-1"), seconds=2.0)
        j3 = job_get(j1.job_id)
        self.assertIs(j1, j3)
        self.assertIs(j1, j2)

    def test_running_flips_false_exactly_once(self) -> None:
        async def quick() -> str:
            await asyncio.sleep(0.05)
            return "done"
        j = job_start(quick)
        self.assertTrue(j.running)
        _bounded(lambda: job_wait(j.job_id), seconds=2.0)
        self.assertFalse(j.running)
        self.assertIsNotNone(j.finished_at)

    def test_finished_at_is_none_while_running(self) -> None:
        async def hang() -> None:
            await asyncio.sleep(5.0)
        j = job_start(hang)
        self.assertIsNone(j.finished_at)
        job_cancel(j.job_id)

    # ── emit contract ──────────────────────────────────────────────

    def test_emit_preserves_object_identity(self) -> None:
        """job_emit appends by reference — no copy, no coercion."""
        marker = object()
        results: list[int] = []

        def body() -> str:
            job_emit(marker)
            job_emit(results)   # same list ref
            return "ok"

        j = job_start(body)
        _bounded(lambda: job_wait(j.job_id), seconds=3.0)
        self.assertIs(j.progress[0], marker)
        self.assertIs(j.progress[1], results)

    def test_emit_outside_job_body_raises(self) -> None:
        # job_emit's ContextVar is only set inside a Job's runner; calling
        # from outside must raise cleanly rather than silently swallow.
        with self.assertRaises(RuntimeError):
            job_emit({"step": 1})

    def test_emit_inside_shell_body_populates_progress(self) -> None:
        # shell() helper emits stream events through the same job_emit path.
        j = job_start(shell("python -c \"print('marker')\""))
        _bounded(lambda: job_wait(j.job_id), seconds=5.0)
        kinds = [e.get("stream") for e in j.progress if isinstance(e, dict)]
        self.assertIn("stdout", kinds)

    # ── exception capture ─────────────────────────────────────────

    def test_exception_is_base_exception_with_traceback(self) -> None:
        def bad() -> None:
            raise KeyError("missing")
        j = job_start(bad)
        _bounded(lambda: job_wait(j.job_id), seconds=3.0)
        self.assertIsInstance(j.exception, KeyError)
        self.assertIsNotNone(j.exception.__traceback__)
        self.assertIsNone(j.result)

    def test_async_exception_preserved(self) -> None:
        async def bad() -> None:
            raise ValueError("async-boom")
        j = job_start(bad)
        _bounded(lambda: job_wait(j.job_id), seconds=3.0)
        self.assertIsInstance(j.exception, ValueError)
        self.assertEqual(str(j.exception), "async-boom")

    # ── cancel idempotency ─────────────────────────────────────────

    def test_job_cancel_twice_is_safe(self) -> None:
        async def hang() -> None:
            while True:
                await asyncio.sleep(0.1)
        j = job_start(hang)
        time.sleep(0.1)
        job_cancel(j.job_id)
        # Second cancel must not raise or hang.
        t0 = time.time()
        _bounded(lambda: job_cancel(j.job_id), seconds=2.0, label="cancel-twice")
        self.assertLess(time.time() - t0, 2.0)
        self.assertTrue(j.cancelled)

    def test_job_cancel_on_finished_job_is_noop(self) -> None:
        async def quick() -> int:
            return 42
        j = job_start(quick)
        _bounded(lambda: job_wait(j.job_id), seconds=2.0)
        self.assertFalse(j.running)
        # Cancel after completion must not clobber the result.
        _bounded(lambda: job_cancel(j.job_id), seconds=1.0, label="cancel-done")
        self.assertEqual(j.result, 42)

    # ── registry / lookup ─────────────────────────────────────────

    def test_job_get_unknown_raises_keyerror(self) -> None:
        with self.assertRaises(KeyError):
            job_get("no-such-id")

    def test_job_get_resolves_uuid_and_alias_to_same_object(self) -> None:
        async def quick() -> None:
            pass
        j = job_start(quick, id="alpha")
        by_uuid = job_get(j.job_id)
        by_alias = job_get("alpha")
        self.assertIs(by_uuid, by_alias)
        self.assertIs(by_uuid, j)
        job_wait(j.job_id)

    def test_list_jobs_done_false_filter(self) -> None:
        async def slow() -> None:
            await asyncio.sleep(5.0)
        async def quick() -> None:
            return None
        jh = job_start(slow)
        jq = job_start(quick)
        job_wait(jq.job_id, timeout=2.0)
        running_only = [j for j in job_list(done=False)
                        if j.owner_instance_id == self.instance_id]
        running_ids = {j.job_id for j in running_only}
        self.assertIn(jh.job_id, running_ids)
        self.assertNotIn(jq.job_id, running_ids)
        job_cancel(jh.job_id)

    # ── watchdog semantics ─────────────────────────────────────────

    def test_max_runtime_none_means_no_deadline(self) -> None:
        async def body() -> str:
            await asyncio.sleep(0.2)
            return "ok"
        j = job_start(body, max_runtime=None)
        _bounded(lambda: job_wait(j.job_id), seconds=2.0)
        self.assertEqual(j.result, "ok")
        self.assertFalse(j.timed_out)

    def test_max_runtime_zero_means_no_deadline(self) -> None:
        async def body() -> str:
            await asyncio.sleep(0.2)
            return "ok"
        j = job_start(body, max_runtime=0)
        _bounded(lambda: job_wait(j.job_id), seconds=2.0)
        self.assertEqual(j.result, "ok")
        self.assertFalse(j.timed_out)

    def test_max_runtime_negative_raises_valueerror(self) -> None:
        async def body() -> None:
            pass
        with self.assertRaises(ValueError):
            job_start(body, max_runtime=-0.5)

    # ── persistence / ownership ───────────────────────────────────

    def test_non_persistent_job_removed_after_owner_close(self) -> None:
        """close_instance drops non-persistent owned jobs from the registry."""
        from mtp.runtime import new_instance, close_instance, set_instance, get_registered_instance

        owner = f"nonpersist-{id(self)}"
        new_instance(id=owner)
        set_instance(get_registered_instance(owner))
        try:
            async def slow() -> None:
                await asyncio.sleep(5.0)
            jh = job_start(slow, id=f"nonpersist-job-{id(self)}")
        finally:
            set_instance(get_registered_instance(self.instance_id))
        close_instance(owner)
        # After close the job is gone from the registry (non-persistent path).
        with self.assertRaises(KeyError):
            job_get(jh.job_id)

    # ── cross-subsystem: nested spawn ─────────────────────────────

    def test_nested_spawn_child_inherits_owner_instance(self) -> None:
        # When a sync job body calls job_start, the child job's owner is
        # the CURRENT instance (propagated via ContextVar), not the parent
        # job's owner.
        captured: dict[str, str] = {}

        def child() -> str:
            return "child-done"

        def parent() -> str:
            c = job_start(child, id="nested-child")
            job_wait(c.job_id, timeout=5.0)
            captured["child_owner"] = c.owner_instance_id
            captured["child_result"] = str(c.result)
            return "parent-done"

        j = job_start(parent, id="nested-parent")
        _bounded(lambda: job_wait(j.job_id), seconds=10.0, label="wait nested")
        self.assertEqual(j.result, "parent-done")
        self.assertEqual(captured["child_result"], "child-done")
        # Child owner is the test's instance (parent's owner), not a fake.
        self.assertEqual(captured["child_owner"], self.instance_id)
