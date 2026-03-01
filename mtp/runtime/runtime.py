"""
Runtime primitives for MTP.
"""

from __future__ import annotations

import asyncio
from contextvars import ContextVar, Token
from pathlib import Path
import sys
from typing import Any, Dict, Optional
import threading

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr
from IPython.core.interactiveshell import InteractiveShell
from IPython.utils.capture import capture_output
import nbformat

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


_current_instance: ContextVar[Optional["Instance"]] = ContextVar("mtp_instance", default=None)
_global_heap: Dict[str, Any] = {}
_heap_locks: Dict[str, threading.Lock] = {}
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


def _current_heap() -> Dict[str, Any]:
    """Return active heap: current Instance's if set, else _global_heap."""
    inst = _current_instance.get()
    return inst.heap if inst is not None else _global_heap


def heap_get(key: str, default: Any = None, lock: bool = False) -> Any:
    if lock:
        _lock_for(key).acquire()
        _track_lock(key)
    return _current_heap().get(key, default)


def heap_set(key: str, value: Any) -> Any:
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


def _ensure_mtp_toolsets(namespace: str, toolsets: list[str] | None) -> None:
    """Lazily register MTP's own toolsets into the global registry.

    ``mtp/builtin`` and ``mtp/runtime`` tools are only populated after
    their respective ``register_*()`` functions run.  This helper
    triggers them on-demand so callers don't need to care about ordering.
    """
    if namespace != "mtp":
        return
    all_requested = toolsets is None  # None means "all toolsets"
    if all_requested or not (set(toolsets) <= {"runtime"}):
        from mtp.tools.builtins import register_builtin_tools
        register_builtin_tools()
    if all_requested or "runtime" in toolsets:
        from mtp.runtime import register_runtime_tools
        register_runtime_tools()


class Instance(BaseModel):
    """Runtime instance for mtp."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    heap: Dict[str, Any] = Field(default_factory=dict)
    builtins: Dict[str, Any] = Field(default_factory=dict, exclude=True)
    notebook_path: Optional[str] = Field(default=None, exclude=True)
    exec_hook: Optional[Any] = Field(default=None, exclude=True)
    _shell: Optional[InteractiveShell] = PrivateAttr(default=None)
    _notebook: Optional[Any] = PrivateAttr(default=None)
    _held_locks: set[str] = PrivateAttr(default_factory=set)
    _user_ns: Dict[str, Any] = PrivateAttr(default_factory=dict)
    _locks: Dict[str, threading.Lock] = PrivateAttr(default_factory=dict)

    def __init__(self, **data: Any) -> None:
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

    def get_heap(self, key: str) -> Any:
        return self.heap.get(key)

    def register_builtin(self, name: str, value: Any) -> None:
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

        _ensure_mtp_toolsets(namespace, toolsets)

        reg = get_registry()
        ns = reg.get_namespace(namespace)
        if ns is None:
            return self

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
                        try:
                            inst = cls()
                        except Exception:
                            inst = None
                        toolset_instances[cls] = inst
                    if inst is not None:
                        func = func.__get__(inst, cls)
                self.builtins.setdefault(t_name, func)

        return self

    def last_heap_item(self) -> Any:
        if not self.heap:
            return None
        return self.heap.get(next(reversed(self.heap)))

    def _load_notebook(self) -> None:
        path = self._notebook_file()
        if path.exists():
            self._notebook = nbformat.read(path, as_version=4)
        else:
            self._notebook = nbformat.v4.new_notebook()

    def set_notebook_path(self, path: Optional[str]) -> None:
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

    def _notebook_file(self) -> Optional["Path"]:
        if not self.notebook_path:
            return None
        from pathlib import Path
        path = Path(self.notebook_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def _append_blocking(self, code: str, outputs: list[dict[str, Any]], execution_count: Optional[int]) -> None:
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
        captured: Any,
        *,
        result: Any,
        error: Optional[BaseException],
        tb: Optional["Traceback"],
    ) -> list[dict[str, Any]]:
        def _execute_result_data(value: Any) -> dict[str, Any]:
            if isinstance(value, BaseModel):
                return {"application/json": value.model_dump()}
            if isinstance(value, dict):
                return {"application/json": value}
            return {"text/plain": repr(value)}

        outputs: list[dict[str, Any]] = []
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
        builtins: Optional[Dict[str, Any]] = None,
    ) -> BlockingOutput:
        # Hook: before_tool_use (sync callback)
        if self.exec_hook:
            hr = self.exec_hook("before_tool_use", {"code": code})
            if hr and hr.get("action") == "block":
                return BlockingOutput(
                    stdout="", stderr=hr.get("reason", "blocked by hook"),
                    result=None, traceback=None,
                )
            if hr and "code" in hr:
                code = hr["code"]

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
        error: Optional[BaseException] = None
        try:
            async with _async_shell_lock:
                saved_ns = shell.user_ns
                shell.user_ns = self._user_ns
                try:
                    try:
                        with capture_output() as captured:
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

        # Hook: after_tool_use (sync callback, read-only)
        if self.exec_hook:
            self.exec_hook("after_tool_use", {
                "code": code,
                "stdout": stdout_text[:500],
                "error": str(error) if error else "",
            })

        return output

    def exec_sync(
        self,
        *,
        code: str,
        builtins: Optional[Dict[str, Any]] = None,
    ) -> BlockingOutput:
        """Sync compatibility wrapper for exec()."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self.exec(code=code, builtins=builtins))
        # Already in async context — use thread pool
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(asyncio.run, self.exec(code=code, builtins=builtins)).result()


def get_instance() -> Optional[Instance]:
    return _current_instance.get()


def set_instance(instance: Instance) -> Token:
    """Set the current Instance for this context. Returns token for reset."""
    return _current_instance.set(instance)


def reset_instance(token: Token) -> None:
    """Reset the current Instance to its previous value."""
    _current_instance.reset(token)


def clear_instance() -> None:
    _current_instance.set(None)


def get_global_heap() -> Dict[str, Any]:
    return _global_heap


def ensure_instance(instance: Optional[Instance] = None) -> Instance:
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
