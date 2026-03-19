"""
Runtime primitives for MTP.
"""

from __future__ import annotations

import asyncio
import inspect
import os
import threading
from contextlib import contextmanager
from contextvars import ContextVar, Token
from pathlib import Path
import sys
from collections.abc import Awaitable, Callable
from typing import TypeAlias, TypeVar, overload

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr
from IPython.core.interactiveshell import InteractiveShell
from IPython.utils.capture import CapturedIO, capture_output
import nbformat
from nbformat.notebooknode import NotebookNode

from .io import BlockingOutput, Traceback

__all__ = [
    "Instance",
    "get_instance",
    "set_instance",
    "reset_instance",
    "clear_instance",
    "ensure_instance",
    "new_instance",
    "close_instance",
    "get_global_heap",
    "heap_get",
    "heap_set",
    "heap_delete",
    "heap_keys",
    "heap_clear",
    "heap_release",
    "heap_lock",
    "heap_try_lock",
    "Token",
]

HeapValue: TypeAlias = object
NotebookData: TypeAlias = dict[str, object]
ExecHookPayload: TypeAlias = dict[str, object]
ExecHookResult: TypeAlias = dict[str, object] | None
ExecHook: TypeAlias = Callable[[str, ExecHookPayload], ExecHookResult | Awaitable[ExecHookResult]]
T = TypeVar("T")


_current_instance: ContextVar[Instance | None] = ContextVar("mtp_instance", default=None)
_current_exec_cwd: ContextVar[str | None] = ContextVar("mtp_exec_cwd", default=None)
_global_heap: dict[str, HeapValue] = {}
_heap_locks: dict[str, threading.Lock] = {}
_async_shell_lock = asyncio.Lock()


def _lock_for(key: str) -> threading.Lock:
    inst = _current_instance.get()
    locks = inst._locks if inst is not None else _heap_locks
    if key not in locks:
        locks[key] = threading.Lock()
    return locks[key]


def _mtp_doc(
    namespace: str | None = None,
    toolset: str | None = None,
    tool: str | None = None,
) -> str:
    """Get documentation for MTP tools.

    Args:
        namespace: Namespace name (e.g., 'mtp', 'github')
        toolset: Toolset name within namespace
        tool: Tool name within toolset

    Returns:
        Formatted documentation string

    Examples:
        doc()                    # All tools
        doc('mtp')              # MTP namespace
        doc('mtp', 'runtime')   # MTP runtime toolset
        doc(tool='python_exec') # Specific tool
    """
    from mtp.core.docgen import doc
    return doc(namespace=namespace, toolset=toolset, tool=tool)


def _track_lock(key: str) -> None:
    instance = get_instance()
    if instance is not None:
        instance._held_locks.add(key)


def _current_heap() -> dict[str, HeapValue]:
    """Return active heap: current Instance's if set, else _global_heap."""
    inst = _current_instance.get()
    return inst.heap if inst is not None else _global_heap


def get_exec_cwd() -> Path | None:
    value = _current_exec_cwd.get()
    return Path(value) if value else None


def set_exec_cwd(path: str | Path | None) -> Token:
    if path is None:
        return _current_exec_cwd.set(None)
    return _current_exec_cwd.set(str(Path(path).expanduser().resolve()))


def reset_exec_cwd(token: Token) -> None:
    _current_exec_cwd.reset(token)


@contextmanager
def _push_cwd(path: Path | None):
    if path is None:
        yield
        return
    previous = Path.cwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(previous)


@overload
def heap_get(key: str, default: None = None, lock: bool = False) -> HeapValue | None:
    ...


@overload
def heap_get(key: str, default: T, lock: bool = False) -> HeapValue | T:
    ...


def heap_get(key: str, default: T | None = None, lock: bool = False) -> HeapValue | T | None:
    if lock:
        _lock_for(key).acquire()
        _track_lock(key)
    return _current_heap().get(key, default)


def heap_set(key: str, value: T) -> T:
    _current_heap()[key] = value
    return value


def heap_delete(key: str) -> bool:
    return _current_heap().pop(key, None) is not None


def heap_keys() -> list[str]:
    return list(_current_heap().keys())


def heap_clear() -> None:
    _current_heap().clear()


def heap_release(key: str) -> bool:
    inst = _current_instance.get()
    locks = inst._locks if inst is not None else _heap_locks
    lock_obj = locks.get(key)
    if lock_obj is None:
        return False
    try:
        lock_obj.release()
    except RuntimeError:
        return False
    if inst is not None:
        inst._held_locks.discard(key)
    return True


def heap_lock(key: str) -> None:
    _lock_for(key).acquire()
    _track_lock(key)


def heap_try_lock(key: str) -> bool:
    acquired = _lock_for(key).acquire(blocking=False)
    if acquired:
        _track_lock(key)
    return acquired


class Instance(BaseModel):
    """Runtime instance for mtp."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    heap: dict[str, HeapValue] = Field(default_factory=dict)
    builtins: dict[str, object] = Field(default_factory=dict, exclude=True)
    notebook_path: str | None = Field(default=None, exclude=True)
    exec_hook: ExecHook | None = Field(default=None, exclude=True)
    _shell: InteractiveShell | None = PrivateAttr(default=None)
    _notebook: NotebookNode | None = PrivateAttr(default=None)
    _held_locks: set[str] = PrivateAttr(default_factory=set)
    _user_ns: dict[str, object] = PrivateAttr(default_factory=dict)
    _locks: dict[str, threading.Lock] = PrivateAttr(default_factory=dict)

    def __init__(self, **data: object) -> None:
        super().__init__(**data)
        if "heap" not in data or data.get("heap") is None:
            self.heap = _global_heap
        self.register_builtin("doc", _mtp_doc)
        cwd = str(Path.cwd())
        if cwd not in sys.path:
            sys.path.insert(0, cwd)
        if self._shell is None:
            self._shell = InteractiveShell.instance()
        # Enable autoawait so `await` works inside cells
        self._shell.autoawait = True
        self._user_ns = dict(self._shell.user_ns)
        if self.notebook_path:
            self._load_notebook()

    def get_heap(self, key: str) -> object | None:
        return self.heap.get(key)

    def register_builtin(self, name: str, value: object) -> None:
        self.builtins[name] = value

    def use(
        self,
        namespace: str,
        toolsets: list[str] | None = None,
        tools: list[str] | None = None,
    ) -> "Instance":
        """Register tools from the MTP registry into this instance's builtins.

        Args:
            namespace: Dotted namespace name (e.g. ``"mtp"``, ``"github.api"``).
            toolsets:  Whitelist of toolset names within the namespace.
                       ``None`` means all toolsets.
            tools:     Whitelist of tool names to register.
                       ``None`` means all tools in matching toolsets.

        Examples::

            instance.use("mtp")                                     # everything
            instance.use("mtp", toolsets=["builtin"])               # all builtins
            instance.use("mtp", toolsets=["builtin"], tools=["shell", "edit"])
            instance.use("mtp", tools=["shell"])                    # from any toolset

        Returns self for chaining.
        """
        from mtp.infra import get_registry

        if namespace == "mtp":
            all_requested = toolsets is None
            if all_requested or not (set(toolsets) <= {"runtime"}):
                from mtp.tools.builtins import register_builtin_tools

                register_builtin_tools()
            if all_requested or "runtime" in toolsets:
                from mtp.runtime import register_runtime_tools

                register_runtime_tools()

        reg = get_registry()
        ns = reg.get_namespace(namespace)
        if ns is None:
            raise KeyError(f"Unknown namespace: {namespace}")

        tools_set = set(tools) if tools is not None else None

        # Namespace-level tools (not in any toolset)
        if toolsets is None:
            for t_name, t_model in ns.tools.items():
                if tools_set is not None and t_name not in tools_set:
                    continue
                self.builtins.setdefault(t_name, t_model.func)

        # Toolset-level tools — instantiate class and bind methods
        toolset_instances: dict[type, object] = {}
        for ts_name, ts_model in ns.toolsets.items():
            if toolsets is not None and ts_name not in toolsets:
                continue
            for t_name, t_model in ts_model.tools.items():
                if tools_set is not None and t_name not in tools_set:
                    continue
                func = t_model.func
                # If toolset has a class, bind the method to an instance
                if ts_model.obj is not None and hasattr(func, '__get__'):
                    cls = ts_model.obj
                    inst = toolset_instances.get(cls)
                    if inst is None:
                        inst = cls()
                        toolset_instances[cls] = inst
                    func = func.__get__(inst, cls)
                self.builtins.setdefault(t_name, func)

        return self

    def last_heap_item(self) -> object | None:
        if not self.heap:
            return None
        return self.heap.get(next(reversed(self.heap)))

    def _load_notebook(self) -> None:
        path = self._notebook_file()
        if path.exists():
            self._notebook = nbformat.read(path, as_version=4)
        else:
            self._notebook = nbformat.v4.new_notebook()

    def set_notebook_path(self, path: str | None) -> None:
        self.notebook_path = path
        if path:
            self._load_notebook()
        else:
            self._notebook = None

    def release_locks(self) -> None:
        for key in list(self._held_locks):
            lock_obj = self._locks.get(key)
            if lock_obj is None:
                self._held_locks.discard(key)
                continue
            try:
                lock_obj.release()
            except RuntimeError:
                pass
            self._held_locks.discard(key)

    def _notebook_file(self) -> Path | None:
        if not self.notebook_path:
            return None
        path = Path(self.notebook_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def _append_blocking(
        self,
        code: str,
        outputs: list[NotebookNode],
        execution_count: int | None,
    ) -> None:
        if not self.notebook_path:
            return
        if self._notebook is None:
            self._load_notebook()
        if self._notebook is None:
            return
        cell = nbformat.v4.new_code_cell(source=code, outputs=outputs, execution_count=execution_count)
        self._notebook.cells.append(cell)
        path = self._notebook_file()
        if path is not None:
            nbformat.write(self._notebook, path)

    @staticmethod
    def _render_cell(
        captured: CapturedIO,
        *,
        result: object,
        error: BaseException | None,
        tb: Traceback | None,
    ) -> list[NotebookNode]:
        def _execute_result_data(value: object) -> NotebookData:
            if isinstance(value, BaseModel):
                return {"application/json": value.model_dump()}
            if isinstance(value, dict):
                return {"application/json": value}
            return {"text/plain": repr(value)}

        outputs: list[NotebookNode] = []
        if captured.stdout:
            outputs.append(nbformat.v4.new_output("stream", name="stdout", text=captured.stdout))
        if captured.stderr:
            outputs.append(nbformat.v4.new_output("stream", name="stderr", text=captured.stderr))

        for item in captured.outputs:
            if isinstance(item, dict):
                outputs.append(item)
                continue
            data = getattr(item, "data", None)
            if data is None:
                outputs.append(nbformat.v4.new_output("display_data", data={"text/plain": repr(item)}, metadata={}))
                continue
            metadata = getattr(item, "metadata", {}) or {}
            outputs.append(nbformat.v4.new_output("display_data", data=data, metadata=metadata))

        if error is not None and tb is not None:
            tb_lines = tb.to_string().splitlines()
            outputs.append(nbformat.v4.new_output(
                "error",
                ename=tb.exc_type,
                evalue=tb.exc_value,
                traceback=tb_lines,
            ))
        elif result is not None:
            outputs.append(nbformat.v4.new_output(
                "execute_result",
                data=_execute_result_data(result),
                metadata={},
            ))
        return outputs

    async def exec(
        self,
        *,
        code: str,
        builtins: dict[str, object] | None = None,
    ) -> BlockingOutput:
        # Hook: before_tool_use (async-first; sync callables run in thread)
        if self.exec_hook:
            hr = await self._call_exec_hook("before_tool_use", {"code": code})
            if hr and hr.get("action") == "block":
                return BlockingOutput(
                    stdout="",
                    stderr=str(hr.get("reason", "blocked by hook")),
                    result=None, traceback=None,
                )
            code_override = hr.get("code") if hr else None
            if isinstance(code_override, str):
                code = code_override

        token = _current_instance.set(self)
        shell = self._shell or InteractiveShell.instance()

        # Inject heap and builtins into private namespace
        self._user_ns["heap"] = self.heap
        if "init" in self.heap:
            self._user_ns["init"] = self.heap["init"]
        if self.builtins:
            self._user_ns.update(self.builtins)
        if builtins:
            self._user_ns.update(builtins)

        stdout_text = ""
        stderr_text = ""
        error: BaseException | None = None
        exec_cwd = get_exec_cwd()
        try:
            async with _async_shell_lock:
                saved_ns = shell.user_ns
                shell.user_ns = self._user_ns
                try:
                    try:
                        with _push_cwd(exec_cwd), capture_output() as captured:
                            exec_result = await shell.run_cell_async(code, store_history=True)
                        error = exec_result.error_in_exec or exec_result.error_before_exec
                        stdout_text = captured.stdout
                        stderr_text = captured.stderr
                    except Exception as exc:
                        error = exc
                        captured = None
                        exec_result = None
                finally:
                    shell.user_ns = saved_ns
        finally:
            _current_instance.reset(token)

        # Use last expression value (IPython semantics); fall back to explicit `result` variable
        result_value = exec_result.result if exec_result is not None else None
        if result_value is None:
            result_value = self._user_ns.get("result")
        tb = Traceback.from_exception(error) if error is not None else None

        if self.notebook_path:
            outputs = self._render_cell(
                captured,
                result=result_value,
                error=error,
                tb=tb,
            ) if captured is not None else []
            exec_count = exec_result.execution_count if exec_result is not None else None
            self._append_blocking(code, outputs, exec_count)

        output = BlockingOutput(
            stdout=stdout_text,
            stderr=stderr_text,
            result=result_value,
            traceback=tb,
        )

        # Hook: after_tool_use (async-first, read-only)
        if self.exec_hook:
            await self._call_exec_hook("after_tool_use", {
                "code": code,
                "stdout": stdout_text[:500],
                "error": str(error) if error else "",
            })

        return output

    async def _call_exec_hook(self, event: str, payload: ExecHookPayload) -> ExecHookResult:
        """Invoke exec_hook; async callables are awaited, sync run in thread pool."""
        if not self.exec_hook:
            return None
        if inspect.iscoroutinefunction(self.exec_hook):
            return await self.exec_hook(event, payload)
        return await asyncio.to_thread(self.exec_hook, event, payload)

    def exec_sync(
        self,
        *,
        code: str,
        builtins: dict[str, object] | None = None,
    ) -> BlockingOutput:
        """Sync compatibility wrapper for exec().

        Always routes through the shared background loop so that the
        module-level ``_async_shell_lock`` (an ``asyncio.Lock``) is
        never used across different event loops — which would deadlock
        under concurrent calls.
        """
        from mtp.core.aio import _run_on_bg_loop
        return _run_on_bg_loop(self.exec(code=code, builtins=builtins))


def get_instance() -> Instance | None:
    return _current_instance.get()


def set_instance(instance: Instance) -> Token:
    """Set the current Instance for this context. Returns token for reset."""
    return _current_instance.set(instance)


def reset_instance(token: Token) -> None:
    """Reset the current Instance to its previous value."""
    _current_instance.reset(token)


def clear_instance() -> None:
    _current_instance.set(None)


def get_global_heap() -> dict[str, HeapValue]:
    return _global_heap


def ensure_instance(instance: Instance | None = None) -> Instance:
    if instance is not None:
        set_instance(instance)
        return instance
    current = get_instance()
    if current is None:
        current = Instance()
        set_instance(current)
    return current


def new_instance() -> Instance:
    instance = Instance()
    set_instance(instance)
    return instance


def close_instance() -> None:
    current = get_instance()
    if current is not None:
        current.release_locks()
    clear_instance()
