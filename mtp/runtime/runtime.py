"""
Runtime primitives for MTP.
"""

from __future__ import annotations

import asyncio
import ast
import contextlib
import dataclasses
import inspect
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import threading
from contextvars import ContextVar, Token
from collections.abc import Awaitable, Callable
from time import perf_counter
from typing import TYPE_CHECKING, TypeAlias, TypeVar, overload
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr
from IPython.core.interactiveshell import InteractiveShell
from IPython.utils.capture import CapturedIO, capture_output
import nbformat
from nbformat.notebooknode import NotebookNode

from .io import BlockingOutput, InstanceInfo, ToolCallTrace, Traceback
from mtp.types import InfraType

if TYPE_CHECKING:
    from mtp.infra.registry import Registry

__all__ = [
    "Instance",
    "InstanceBusyError",
    "ToolCallBlockedError",
    "ToolCallSpec",
    "get_instance",
    "get_registered_instance",
    "list_registered_instances",
    "register_instance",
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
    "heap_descriptions",
    "heap_clear",
    "heap_release",
    "heap_lock",
    "heap_try_lock",
    "invoke_exec_hook",
    "invoke_exec_hook_sync",
    "run_async_tool_call",
    "run_sync_tool_call",
    "current_tool_call_spec",
    "current_tool_call_stack",
    "Token",
]

HeapValue: TypeAlias = object
NotebookData: TypeAlias = dict[str, object]
ExecHookPayload: TypeAlias = dict[str, object]
ExecHookResult: TypeAlias = dict[str, object] | None
ExecHook: TypeAlias = Callable[[str, ExecHookPayload], ExecHookResult | Awaitable[ExecHookResult]]

from mtp.runtime.hook_payloads import MtpToolCallAfterPayload, MtpToolCallPayload
ThreadLock: TypeAlias = type(threading.Lock())
ThreadRLock: TypeAlias = type(threading.RLock())
T = TypeVar("T")


_current_instance: ContextVar[Instance | None] = ContextVar("mtp_instance", default=None)
_current_exec_cwd: ContextVar[str | None] = ContextVar("mtp_exec_cwd", default=None)
_tool_trace_buffer: ContextVar[list[ToolCallTrace] | None] = ContextVar("mtp_tool_trace_buffer", default=None)
_tool_call_stack: ContextVar[tuple[str, ...]] = ContextVar("mtp_tool_call_stack", default=())
_tool_call_spec_stack: ContextVar[tuple["ToolCallSpec", ...]] = ContextVar("mtp_tool_call_spec_stack", default=())
_global_heap: dict[str, HeapValue] = {}
_heap_descriptions: dict[str, str] = {}
_heap_locks: dict[str, ThreadLock] = {}
_registered_instances: dict[str, "Instance"] = {}
_instance_registry_lock: ThreadRLock = threading.RLock()
_DEFAULT_TOOL_RESULT_LIMIT = 2 * 1024
_RESULT_LIMIT_UNSET = object()
_TRUNCATED_TEXT_SUFFIX = "...[truncated]"
_TRUNCATED_DICT_KEY = "__mtp_truncated__"


class ToolCallBlockedError(RuntimeError):
    """Raised when a before_mtp_tool_call hook blocks a tool invocation."""


class InstanceBusyError(RuntimeError):
    """Raised when code execution is attempted on a busy runtime instance."""


class InstanceIdConflictError(ValueError):
    """Raised when ``new_instance(id=...)`` is called with an id already in use."""


@dataclasses.dataclass(frozen=True, slots=True)
class ToolCallSpec:
    namespace: str
    tool_name: str
    toolset: str = ""
    qualified_name: str = ""
    infra_type: InfraType = InfraType.NONE

    @classmethod
    def from_parts(
        cls,
        *,
        namespace: str,
        tool_name: str,
        toolset: str = "",
        infra_type: InfraType = InfraType.NONE,
    ) -> "ToolCallSpec":
        parts = [part for part in (namespace, toolset, tool_name) if part]
        return cls(
            namespace=namespace,
            toolset=toolset,
            tool_name=tool_name,
            qualified_name=".".join(parts),
            infra_type=infra_type,
        )


@dataclasses.dataclass(slots=True)
class _ToolCallScope:
    call_id: str
    parent_call_id: str | None
    depth: int
    spec: ToolCallSpec
    args_snapshot: list[object]
    kwargs_snapshot: dict[str, object]
    started_at: float
    result_limit: int | None
    token: Token
    spec_token: Token


def _lock_for(key: str) -> ThreadLock:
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


def _json_size(value: object) -> int:
    return len(
        json.dumps(
            value,
            ensure_ascii=False,
            separators=(",", ":"),
            default=str,
        ).encode("utf-8")
    )


def _decode_utf8_prefix(value: bytes, limit: int) -> str:
    prefix = value[: max(0, limit)]
    while prefix:
        try:
            return prefix.decode("utf-8")
        except UnicodeDecodeError:
            prefix = prefix[:-1]
    return ""


def _truncate_text_to_limit(value: str, limit: int) -> str:
    if limit <= 0:
        return ""
    encoded = value.encode("utf-8")
    if len(encoded) <= limit:
        return value
    suffix_bytes = _TRUNCATED_TEXT_SUFFIX.encode("utf-8")
    if limit <= len(suffix_bytes):
        return _decode_utf8_prefix(suffix_bytes, limit)
    prefix = _decode_utf8_prefix(encoded, limit - len(suffix_bytes))
    return prefix + _TRUNCATED_TEXT_SUFFIX


def _truncate_snapshot_json(value: object, limit: int) -> object:
    if limit <= 0:
        return ""
    if _json_size(value) <= limit:
        return value
    if isinstance(value, str):
        return _truncate_text_to_limit(value, limit)
    if isinstance(value, list):
        return _truncate_snapshot_list(value, limit)
    if isinstance(value, dict):
        return _truncate_snapshot_dict(value, limit)
    return _truncate_text_to_limit(str(value), limit)


def _truncate_snapshot_list(value: list[object], limit: int) -> object:
    result: list[object] = []
    total_items = len(value)
    for index, item in enumerate(value):
        candidate = [*result, item]
        if _json_size(candidate) <= limit:
            result.append(item)
            continue

        remaining = total_items - index
        shrunk_item = _truncate_snapshot_json(item, limit)
        candidate = [*result, shrunk_item]
        if _json_size(candidate) <= limit:
            result = candidate
            remaining -= 1

        if remaining <= 0:
            return result

        marker = f"...[{remaining} more item(s) truncated]"
        while True:
            candidate = [*result, marker]
            if _json_size(candidate) <= limit:
                return candidate
            if not result:
                return _truncate_text_to_limit(marker, limit)
            result = result[:-1]

    return result


def _truncate_snapshot_dict(value: dict[str, object], limit: int) -> object:
    result: dict[str, object] = {}
    items = list(value.items())
    total_items = len(items)
    for index, (key, item) in enumerate(items):
        key_text = str(key)
        candidate = {**result, key_text: item}
        if _json_size(candidate) <= limit:
            result[key_text] = item
            continue

        shrunk_item = _truncate_snapshot_json(item, limit)
        candidate = {**result, key_text: shrunk_item}
        if _json_size(candidate) <= limit:
            result[key_text] = shrunk_item
            remaining = total_items - index - 1
        else:
            remaining = total_items - index

        if remaining <= 0:
            return result

        marker_value = f"{remaining} more item(s) truncated"
        while True:
            candidate = {**result, _TRUNCATED_DICT_KEY: marker_value}
            if _json_size(candidate) <= limit:
                return candidate
            if not result:
                return _truncate_text_to_limit(marker_value, limit)
            result.popitem()

    return result


def _default_tool_result_limit() -> int | None:
    instance = get_instance()
    if instance is None:
        return None
    return _normalize_tool_result_limit(instance.tool_result_limit)


def _normalize_tool_result_limit(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise TypeError("result_limit must be an integer number of bytes or None")
    limit = int(value)
    if limit < 0:
        raise ValueError("result_limit must be >= 0")
    return limit


def _can_consume_generic_limit_kwarg(func: Callable[..., object]) -> bool:
    try:
        signature = inspect.signature(func)
    except (TypeError, ValueError):
        return False
    for parameter in signature.parameters.values():
        if parameter.kind == inspect.Parameter.VAR_KEYWORD:
            return False
    return "limit" not in signature.parameters


def _extract_tool_result_limit(
    func: Callable[..., object],
    kwargs: dict[str, object],
) -> tuple[int | None, dict[str, object]]:
    next_kwargs = dict(kwargs)
    raw_limit = _RESULT_LIMIT_UNSET
    if "result_limit" in next_kwargs:
        raw_limit = next_kwargs.pop("result_limit")
    elif "limit" in next_kwargs and _can_consume_generic_limit_kwarg(func):
        raw_limit = next_kwargs.pop("limit")
    if raw_limit is _RESULT_LIMIT_UNSET:
        raw_limit = _default_tool_result_limit()
    return _normalize_tool_result_limit(raw_limit), next_kwargs


def _snapshot_runtime_value(value: object) -> object:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, bytes):
        return value.decode(errors="replace")
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, BaseModel):
        try:
            return _snapshot_runtime_value(value.model_dump(mode="json"))
        except Exception:
            try:
                return _snapshot_runtime_value(value.model_dump(mode="python"))
            except Exception:
                return repr(value)
    if isinstance(value, subprocess.CompletedProcess):
        return {
            "args": _snapshot_runtime_value(value.args),
            "returncode": value.returncode,
            "stdout": _snapshot_runtime_value(value.stdout),
            "stderr": _snapshot_runtime_value(value.stderr),
        }
    if isinstance(value, subprocess.Popen):
        return {
            "args": _snapshot_runtime_value(value.args),
            "pid": value.pid,
            "returncode": value.returncode,
        }
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        return _snapshot_runtime_value(model_dump())
    if isinstance(value, dict):
        return {str(key): _snapshot_runtime_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_snapshot_runtime_value(item) for item in value]
    return repr(value)


def _snapshot_tool_result(value: object, limit: int | None) -> object:
    snapshot = _snapshot_runtime_value(value)
    if limit is None:
        return snapshot
    return _truncate_snapshot_json(snapshot, limit)


def _snapshot_call_args(args: tuple[object, ...], kwargs: dict[str, object]) -> tuple[list[object], dict[str, object]]:
    return (
        [_snapshot_runtime_value(item) for item in args],
        {key: _snapshot_runtime_value(value) for key, value in kwargs.items()},
    )


def _code_assigns_name(code: str, target_name: str) -> bool:
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return False

    def _matches(target: ast.AST) -> bool:
        if isinstance(target, ast.Name):
            return target.id == target_name
        if isinstance(target, (ast.Tuple, ast.List)):
            return any(_matches(item) for item in target.elts)
        return False

    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(_matches(target) for target in node.targets):
            return True
        if isinstance(node, ast.AnnAssign) and _matches(node.target):
            return True
        if isinstance(node, ast.AugAssign) and _matches(node.target):
            return True
        if isinstance(node, ast.NamedExpr) and _matches(node.target):
            return True
    return False


def _begin_tool_trace() -> tuple[Token, Token, Token]:
    trace_token = _tool_trace_buffer.set([])
    stack_token = _tool_call_stack.set(())
    spec_stack_token = _tool_call_spec_stack.set(())
    return trace_token, stack_token, spec_stack_token


def _end_tool_trace(tokens: tuple[Token, Token, Token]) -> list[ToolCallTrace]:
    trace_token, stack_token, spec_stack_token = tokens
    trace = _tool_trace_buffer.get() or []
    _tool_call_spec_stack.reset(spec_stack_token)
    _tool_call_stack.reset(stack_token)
    _tool_trace_buffer.reset(trace_token)
    return trace


def _begin_tool_call(
    spec: ToolCallSpec,
    args: tuple[object, ...],
    kwargs: dict[str, object],
) -> _ToolCallScope:
    stack = _tool_call_stack.get()
    call_id = uuid4().hex
    token = _tool_call_stack.set((*stack, call_id))
    spec_token = _tool_call_spec_stack.set((*_tool_call_spec_stack.get(), spec))
    args_snapshot, kwargs_snapshot = _snapshot_call_args(args, kwargs)
    return _ToolCallScope(
        call_id=call_id,
        parent_call_id=stack[-1] if stack else None,
        depth=len(stack),
        spec=spec,
        args_snapshot=args_snapshot,
        kwargs_snapshot=kwargs_snapshot,
        started_at=perf_counter(),
        result_limit=_default_tool_result_limit(),
        token=token,
        spec_token=spec_token,
    )


def _finish_tool_call(
    scope: _ToolCallScope,
    *,
    result: object | None = None,
    error: str = "",
) -> ToolCallTrace | None:
    duration_ms = int((perf_counter() - scope.started_at) * 1000)
    record = ToolCallTrace(
        call_id=scope.call_id,
        parent_call_id=scope.parent_call_id,
        depth=scope.depth,
        namespace=scope.spec.namespace,
        toolset=scope.spec.toolset,
        tool_name=scope.spec.tool_name,
        qualified_name=scope.spec.qualified_name,
        infra_type=scope.spec.infra_type,
        args=scope.args_snapshot,
        kwargs=scope.kwargs_snapshot,
        result=_snapshot_tool_result(result, scope.result_limit),
        error=error,
        duration_ms=duration_ms,
    )
    _tool_call_spec_stack.reset(scope.spec_token)
    _tool_call_stack.reset(scope.token)
    trace = _tool_trace_buffer.get()
    if trace is not None:
        trace.append(record)
    return record


def current_tool_call_stack() -> tuple[ToolCallSpec, ...]:
    """Return the active MTP tool call stack for the current runtime context."""
    return _tool_call_spec_stack.get()


def current_tool_call_spec() -> ToolCallSpec | None:
    """Return the innermost active MTP tool call, if any."""
    stack = _tool_call_spec_stack.get()
    return stack[-1] if stack else None


def _tool_hook_payload(
    scope: _ToolCallScope,
    *,
    result: object | None = None,
    error: str = "",
    duration_ms: int | None = None,
) -> MtpToolCallPayload | MtpToolCallAfterPayload:
    exec_cwd = get_exec_cwd()
    payload: MtpToolCallPayload = {
        "call_id": scope.call_id,
        "parent_call_id": scope.parent_call_id,
        "call_depth": scope.depth,
        "namespace": scope.spec.namespace,
        "toolset": scope.spec.toolset,
        "tool_name": scope.spec.tool_name,
        "qualified_name": scope.spec.qualified_name,
        "infra_type": scope.spec.infra_type,
        "cwd": str(exec_cwd) if exec_cwd is not None else "",
        "args": list(scope.args_snapshot),
        "kwargs": dict(scope.kwargs_snapshot),
    }
    if result is not None or error:
        after: MtpToolCallAfterPayload = {
            **payload,
            "result": _snapshot_tool_result(result, scope.result_limit),
            "error": error,
            "duration_ms": duration_ms or 0,
        }
        return after
    if duration_ms is not None:
        after = {
            **payload,
            "result": None,
            "error": error,
            "duration_ms": duration_ms,
        }
        return after
    return payload


def _command_token(value: object) -> str:
    if isinstance(value, bytes):
        return value.decode(errors="replace")
    if isinstance(value, Path):
        return str(value)
    return str(value)


def _format_command(command: object) -> str:
    if isinstance(command, str):
        return command
    if isinstance(command, bytes):
        return command.decode(errors="replace")
    if isinstance(command, Path):
        return str(command)
    if isinstance(command, (list, tuple)):
        parts = [_command_token(part) for part in command]
        if not parts:
            return ""
        return subprocess.list2cmdline(parts) if os.name == "nt" else shlex.join(parts)
    return str(command)


def _python_exec_tool_spec(toolset: str, tool_name: str) -> ToolCallSpec:
    return ToolCallSpec.from_parts(
        namespace="python_exec",
        toolset=toolset,
        tool_name=tool_name,
        infra_type=InfraType.PYTHON,
    )


def _run_sync_traced_payload_call(
    spec: ToolCallSpec,
    payload: dict[str, object],
    func: Callable[[dict[str, object]], object],
) -> object:
    scope = _begin_tool_call(spec, (), payload)
    try:
        before = invoke_exec_hook_sync("before_mtp_tool_call", _tool_hook_payload(scope))
        if before and before.get("action") == "block":
            reason = str(before.get("reason", "blocked by hook"))
            _finish_tool_call(scope, error=f"blocked: {reason}")
            raise ToolCallBlockedError(reason)
        _, payload = _apply_tool_hook_overrides(before, (), payload)
        scope.args_snapshot, scope.kwargs_snapshot = _snapshot_call_args((), payload)

        result = func(payload)

        duration_ms = int((perf_counter() - scope.started_at) * 1000)
        invoke_exec_hook_sync(
            "after_mtp_tool_call",
            _tool_hook_payload(scope, result=result, duration_ms=duration_ms),
        )
        _finish_tool_call(scope, result=result)
        return result
    except ToolCallBlockedError:
        raise
    except Exception as exc:
        duration_ms = int((perf_counter() - scope.started_at) * 1000)
        invoke_exec_hook_sync(
            "after_mtp_tool_call",
            _tool_hook_payload(
                scope,
                error=f"{type(exc).__name__}: {exc}",
                duration_ms=duration_ms,
            ),
        )
        _finish_tool_call(scope, error=f"{type(exc).__name__}: {exc}")
        raise


async def _run_async_traced_payload_call(
    spec: ToolCallSpec,
    payload: dict[str, object],
    func: Callable[[dict[str, object]], Awaitable[object]],
) -> object:
    scope = _begin_tool_call(spec, (), payload)
    try:
        before = await invoke_exec_hook("before_mtp_tool_call", _tool_hook_payload(scope))
        if before and before.get("action") == "block":
            reason = str(before.get("reason", "blocked by hook"))
            _finish_tool_call(scope, error=f"blocked: {reason}")
            raise ToolCallBlockedError(reason)
        _, payload = _apply_tool_hook_overrides(before, (), payload)
        scope.args_snapshot, scope.kwargs_snapshot = _snapshot_call_args((), payload)

        result = await func(payload)

        duration_ms = int((perf_counter() - scope.started_at) * 1000)
        await invoke_exec_hook(
            "after_mtp_tool_call",
            _tool_hook_payload(scope, result=result, duration_ms=duration_ms),
        )
        _finish_tool_call(scope, result=result)
        return result
    except ToolCallBlockedError:
        raise
    except Exception as exc:
        duration_ms = int((perf_counter() - scope.started_at) * 1000)
        await invoke_exec_hook(
            "after_mtp_tool_call",
            _tool_hook_payload(
                scope,
                error=f"{type(exc).__name__}: {exc}",
                duration_ms=duration_ms,
            ),
        )
        _finish_tool_call(scope, error=f"{type(exc).__name__}: {exc}")
        raise


def _subprocess_payload(
    popenargs: tuple[object, ...],
    options: dict[str, object],
) -> dict[str, object]:
    argv = list(popenargs)
    next_options = dict(options)
    if not argv and "args" in next_options:
        argv = [next_options.pop("args")]
    command = argv[0] if argv else ""
    return {
        "command": _format_command(command),
        "argv": argv,
        "options": next_options,
    }


def _subprocess_exec_from_payload(
    original: Callable[..., object],
    payload: dict[str, object],
) -> object:
    raw_argv = payload.get("argv")
    options_value = payload.get("options")
    argv = list(raw_argv) if isinstance(raw_argv, list) else []
    options = dict(options_value) if isinstance(options_value, dict) else {}
    if argv:
        return original(*tuple(argv), **options)
    return original(payload.get("command", ""), **options)


def _asyncio_exec_payload(
    program: object,
    argv: tuple[object, ...],
    options: dict[str, object],
) -> dict[str, object]:
    parts = [program, *argv]
    return {
        "command": _format_command(parts),
        "argv": parts,
        "options": dict(options),
    }


def _system_payload(command: object) -> dict[str, object]:
    return {"command": _format_command(command)}


def _popen_payload(command: object, mode: str, buffering: int) -> dict[str, object]:
    return {
        "command": _format_command(command),
        "mode": mode,
        "buffering": buffering,
    }


@contextlib.contextmanager
def _patch_python_exec_process_calls():
    original_run = subprocess.run
    original_call = subprocess.call
    original_check_call = subprocess.check_call
    original_check_output = subprocess.check_output
    original_system = os.system
    original_os_popen = os.popen
    original_create_exec = asyncio.create_subprocess_exec
    original_create_shell = asyncio.create_subprocess_shell

    def traced_run(*popenargs, **kwargs):
        return _run_sync_traced_payload_call(
            _python_exec_tool_spec("subprocess", "run"),
            _subprocess_payload(popenargs, kwargs),
            lambda payload: _subprocess_exec_from_payload(original_run, payload),
        )

    def traced_call(*popenargs, **kwargs):
        return _run_sync_traced_payload_call(
            _python_exec_tool_spec("subprocess", "call"),
            _subprocess_payload(popenargs, kwargs),
            lambda payload: _subprocess_exec_from_payload(original_call, payload),
        )

    def traced_check_call(*popenargs, **kwargs):
        return _run_sync_traced_payload_call(
            _python_exec_tool_spec("subprocess", "check_call"),
            _subprocess_payload(popenargs, kwargs),
            lambda payload: _subprocess_exec_from_payload(original_check_call, payload),
        )

    def traced_check_output(*popenargs, **kwargs):
        return _run_sync_traced_payload_call(
            _python_exec_tool_spec("subprocess", "check_output"),
            _subprocess_payload(popenargs, kwargs),
            lambda payload: _subprocess_exec_from_payload(original_check_output, payload),
        )

    def traced_system(command: str) -> int:
        return _run_sync_traced_payload_call(
            _python_exec_tool_spec("os", "system"),
            _system_payload(command),
            lambda payload: original_system(str(payload.get("command", ""))),
        )

    def traced_os_popen(command: str, mode: str = "r", buffering: int = -1):
        return _run_sync_traced_payload_call(
            _python_exec_tool_spec("os", "popen"),
            _popen_payload(command, mode, buffering),
            lambda payload: original_os_popen(
                str(payload.get("command", "")),
                str(payload.get("mode", "r")),
                int(payload.get("buffering", -1)),
            ),
        )

    async def traced_create_exec(program, *args, **kwargs):
        return await _run_async_traced_payload_call(
            _python_exec_tool_spec("asyncio", "create_subprocess_exec"),
            _asyncio_exec_payload(program, args, kwargs),
            lambda payload: original_create_exec(
                *(list(payload.get("argv")) if isinstance(payload.get("argv"), list) else [payload.get("command", "")]),
                **(dict(payload.get("options")) if isinstance(payload.get("options"), dict) else {}),
            ),
        )

    async def traced_create_shell(command, **kwargs):
        return await _run_async_traced_payload_call(
            _python_exec_tool_spec("asyncio", "create_subprocess_shell"),
            {
                "command": _format_command(command),
                "options": dict(kwargs),
            },
            lambda payload: original_create_shell(
                str(payload.get("command", "")),
                **(dict(payload.get("options")) if isinstance(payload.get("options"), dict) else {}),
            ),
        )

    subprocess.run = traced_run
    subprocess.call = traced_call
    subprocess.check_call = traced_check_call
    subprocess.check_output = traced_check_output
    os.system = traced_system
    os.popen = traced_os_popen
    asyncio.create_subprocess_exec = traced_create_exec
    asyncio.create_subprocess_shell = traced_create_shell
    try:
        yield
    finally:
        subprocess.run = original_run
        subprocess.call = original_call
        subprocess.check_call = original_check_call
        subprocess.check_output = original_check_output
        os.system = original_system
        os.popen = original_os_popen
        asyncio.create_subprocess_exec = original_create_exec
        asyncio.create_subprocess_shell = original_create_shell


def _apply_tool_hook_overrides(
    overrides: ExecHookResult,
    args: tuple[object, ...],
    kwargs: dict[str, object],
) -> tuple[tuple[object, ...], dict[str, object]]:
    if not overrides:
        return args, kwargs
    next_args = args
    next_kwargs = kwargs
    if "args" in overrides:
        raw_args = overrides["args"]
        if not isinstance(raw_args, (list, tuple)):
            raise TypeError("before_mtp_tool_call hook must return 'args' as a list or tuple")
        next_args = tuple(raw_args)
    if "kwargs" in overrides:
        raw_kwargs = overrides["kwargs"]
        if not isinstance(raw_kwargs, dict):
            raise TypeError("before_mtp_tool_call hook must return 'kwargs' as a dict")
        next_kwargs = {str(key): value for key, value in raw_kwargs.items()}
    return next_args, next_kwargs


def _context_allows_tool_call(spec: ToolCallSpec) -> bool:
    """Return whether *spec* is visible in the active context registry.

    A context registry is an explicit tool surface. When it is active, stale
    wrappers imported from previously loaded Python modules must not bypass it.
    """
    if spec.namespace == "python_exec":
        return True

    instance = get_instance()
    blocked_names = instance._blocked_tool_names if instance is not None else set()
    if spec.tool_name in blocked_names:
        return False

    from mtp.infra import get_context_registry

    registry = get_context_registry()
    if registry is None:
        return True

    namespace = registry.get_namespace(spec.namespace)
    if namespace is None:
        return False

    if (
        namespace.infra_type in {"mcp", "openapi", "grpc"}
        and namespace.infra_entry is not None
        and not namespace.tools
        and not namespace.toolsets
    ):
        return True

    if spec.toolset:
        toolset = namespace.toolsets.get(spec.toolset)
        return toolset is not None and spec.tool_name in toolset.tools

    if spec.tool_name in namespace.tools:
        return True
    if any(spec.tool_name in toolset.tools for toolset in namespace.toolsets.values()):
        return True

    return namespace.infra_type in {"mcp", "openapi", "grpc"} and namespace.infra_entry is not None


def _context_tool_scope_error(spec: ToolCallSpec) -> str | None:
    if _context_allows_tool_call(spec):
        return None
    name = spec.qualified_name or ".".join(
        part for part in (spec.namespace, spec.toolset, spec.tool_name) if part
    )
    return f"Tool '{name}' is not available in the active tool scope"


async def invoke_exec_hook(event: str, payload: ExecHookPayload) -> ExecHookResult:
    instance = get_instance()
    if instance is None or instance.exec_hook is None:
        return None
    return await instance._call_exec_hook(event, payload)


def invoke_exec_hook_sync(event: str, payload: ExecHookPayload) -> ExecHookResult:
    instance = get_instance()
    if instance is None or instance.exec_hook is None:
        return None
    from mtp.core.aio import run_sync

    return run_sync(invoke_exec_hook(event, payload))


async def run_async_tool_call(
    spec: ToolCallSpec,
    func: Callable[..., object],
    args: tuple[object, ...],
    kwargs: dict[str, object],
    *,
    is_async: bool,
) -> object:
    from mtp.core.aio import run_in_threadpool

    scope = _begin_tool_call(spec, args, kwargs)
    try:
        scope_error = _context_tool_scope_error(spec)
        if scope_error is not None:
            _finish_tool_call(scope, error=f"blocked: {scope_error}")
            raise ToolCallBlockedError(scope_error)
        before = await invoke_exec_hook("before_mtp_tool_call", _tool_hook_payload(scope))
        if before and before.get("action") == "block":
            reason = str(before.get("reason", "blocked by hook"))
            _finish_tool_call(scope, error=f"blocked: {reason}")
            raise ToolCallBlockedError(reason)
        args, kwargs = _apply_tool_hook_overrides(before, args, kwargs)
        scope.result_limit, kwargs = _extract_tool_result_limit(func, kwargs)
        scope.args_snapshot, scope.kwargs_snapshot = _snapshot_call_args(args, kwargs)

        if is_async:
            result = await func(*args, **kwargs)
        else:
            result = await run_in_threadpool(func, *args, **kwargs)

        duration_ms = int((perf_counter() - scope.started_at) * 1000)
        await invoke_exec_hook(
            "after_mtp_tool_call",
            _tool_hook_payload(scope, result=result, duration_ms=duration_ms),
        )
        _finish_tool_call(scope, result=result)
        return result
    except ToolCallBlockedError:
        raise
    except Exception as exc:
        duration_ms = int((perf_counter() - scope.started_at) * 1000)
        await invoke_exec_hook(
            "after_mtp_tool_call",
            _tool_hook_payload(
                scope,
                error=f"{type(exc).__name__}: {exc}",
                duration_ms=duration_ms,
            ),
        )
        _finish_tool_call(scope, error=f"{type(exc).__name__}: {exc}")
        raise


def run_sync_tool_call(
    spec: ToolCallSpec,
    func: Callable[..., object],
    args: tuple[object, ...],
    kwargs: dict[str, object],
    *,
    is_async: bool,
) -> object:
    from mtp.core.aio import run_sync

    scope = _begin_tool_call(spec, args, kwargs)
    try:
        scope_error = _context_tool_scope_error(spec)
        if scope_error is not None:
            _finish_tool_call(scope, error=f"blocked: {scope_error}")
            raise ToolCallBlockedError(scope_error)
        before = invoke_exec_hook_sync("before_mtp_tool_call", _tool_hook_payload(scope))
        if before and before.get("action") == "block":
            reason = str(before.get("reason", "blocked by hook"))
            _finish_tool_call(scope, error=f"blocked: {reason}")
            raise ToolCallBlockedError(reason)
        args, kwargs = _apply_tool_hook_overrides(before, args, kwargs)
        scope.result_limit, kwargs = _extract_tool_result_limit(func, kwargs)
        scope.args_snapshot, scope.kwargs_snapshot = _snapshot_call_args(args, kwargs)

        if is_async:
            result = run_sync(func(*args, **kwargs))
        else:
            result = func(*args, **kwargs)

        duration_ms = int((perf_counter() - scope.started_at) * 1000)
        invoke_exec_hook_sync(
            "after_mtp_tool_call",
            _tool_hook_payload(scope, result=result, duration_ms=duration_ms),
        )
        _finish_tool_call(scope, result=result)
        return result
    except ToolCallBlockedError:
        raise
    except Exception as exc:
        duration_ms = int((perf_counter() - scope.started_at) * 1000)
        invoke_exec_hook_sync(
            "after_mtp_tool_call",
            _tool_hook_payload(
                scope,
                error=f"{type(exc).__name__}: {exc}",
                duration_ms=duration_ms,
            ),
        )
        _finish_tool_call(scope, error=f"{type(exc).__name__}: {exc}")
        raise


def _current_heap() -> dict[str, HeapValue]:
    """Return active heap: current Instance's if set, else _global_heap."""
    inst = _current_instance.get()
    return inst.heap if inst is not None else _global_heap


def _current_heap_descriptions() -> dict[str, str]:
    """Return active heap description map."""
    inst = _current_instance.get()
    if inst is not None:
        return inst._heap_descriptions
    return _heap_descriptions


def get_exec_cwd() -> Path | None:
    value = _current_exec_cwd.get()
    return Path(value) if value else None


def set_exec_cwd(path: str | Path | None) -> Token:
    if path is None:
        return _current_exec_cwd.set(None)
    return _current_exec_cwd.set(str(Path(path).expanduser().resolve()))


def reset_exec_cwd(token: Token) -> None:
    _current_exec_cwd.reset(token)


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


def heap_set(key: str, value: T, description: str = "") -> T:
    _current_heap()[key] = value
    if description:
        _current_heap_descriptions()[key] = description
    return value


def heap_delete(key: str) -> bool:
    _current_heap_descriptions().pop(key, None)
    return _current_heap().pop(key, None) is not None


def heap_keys() -> list[str]:
    return list(_current_heap().keys())


def heap_descriptions() -> dict[str, str]:
    """Return a copy of the heap description map (key → description)."""
    return dict(_current_heap_descriptions())


def heap_clear() -> None:
    _current_heap().clear()
    _current_heap_descriptions().clear()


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

    model_config = ConfigDict(arbitrary_types_allowed=True, extra="forbid")

    heap: dict[str, HeapValue] = Field(default_factory=dict)
    builtins: dict[str, object] = Field(default_factory=dict, exclude=True)
    description: str = Field(
        default="",
        exclude=True,
        description="Free-form note about this instance's purpose (set via new_instance).",
    )
    notebook_path: str | None = Field(default=None, exclude=True)
    tool_result_limit: int | None = Field(default=_DEFAULT_TOOL_RESULT_LIMIT, exclude=True)
    exec_hook: ExecHook | None = Field(default=None, exclude=True)
    session_id: str | None = Field(default=None, exclude=True)
    notebook_mode: str = Field(default="session", exclude=True)
    serialize_exec: bool = Field(default=False, exclude=True)
    _shell: InteractiveShell | None = PrivateAttr(default=None)
    _notebook: NotebookNode | None = PrivateAttr(default=None)
    _held_locks: set[str] = PrivateAttr(default_factory=set)
    _user_ns: dict[str, object] = PrivateAttr(default_factory=dict)
    _locks: dict[str, ThreadLock] = PrivateAttr(default_factory=dict)
    _exec_cwd_override: Path | None = PrivateAttr(default=None)
    _exec_lock: ThreadLock | None = PrivateAttr(default=None)
    _instance_id: str | None = PrivateAttr(default=None)
    _context_registry: Registry | None = PrivateAttr(default=None)
    _blocked_tool_names: set[str] = PrivateAttr(default_factory=set)
    _heap_descriptions: dict[str, str] = PrivateAttr(default_factory=dict)
    _aide_tool_services: object | None = PrivateAttr(default=None)
    _intent_runtime_context: object | None = PrivateAttr(default=None)
    # Ids of background jobs started by this instance (tracked for ownership
    # and cleanup on close_instance). Actual Job objects live in the global
    # registry in mtp.tools.builtins.job — see _cancel_owned_jobs().
    _owned_jobs: set[str] = PrivateAttr(default_factory=set)

    def __init__(self, **data: object) -> None:
        super().__init__(**data)
        if "heap" not in data or data.get("heap") is None:
            self.heap = _global_heap
        self.register_builtin("doc", _mtp_doc)
        if self._shell is None:
            self._shell = InteractiveShell()
        # Enable autoawait so `await` works inside cells
        self._shell.autoawait = True
        self._user_ns = dict(self._shell.user_ns)
        if self._exec_lock is None:
            self._exec_lock = threading.Lock()
        if self.notebook_path:
            self._load_notebook()

    def get_heap(self, key: str) -> object | None:
        return self.heap.get(key)

    async def aclose(self) -> None:
        """Async cleanup hook (no-op for local instances)."""
        pass

    def register_builtin(self, name: str, value: object) -> None:
        self.builtins[name] = value

    def get_builtin(self, name: str) -> object | None:
        return self.builtins.get(name)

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
            instance.use("mtp", toolsets=["builtin"], tools=["job_start", "edit"])
            instance.use("mtp", tools=["job_start"])                # from any toolset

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
                wrapped = t_model.wrap_callable(infra_type=ns.infra_type or InfraType.NONE)
                wrapped = self._ensure_sync_builtin(wrapped)
                self.builtins.setdefault(t_name, wrapped)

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
                wrapped = t_model.wrap_callable(func, infra_type=ns.infra_type or InfraType.NONE)
                wrapped = self._ensure_sync_builtin(wrapped)
                self.builtins.setdefault(t_name, wrapped)

        return self

    @staticmethod
    def _ensure_sync_builtin(fn: object) -> object:
        """Wrap async callables so they work without ``await`` in IPython cells.

        IPython's ``autoawait`` only handles top-level ``await expr``
        statements. Wrapping async builtins with ``sync_variant`` lets callers
        invoke ``fetch_data(...)`` synchronously inside cells.
        """
        if not inspect.iscoroutinefunction(fn):
            return fn

        from mtp.core.aio import sync_variant

        return sync_variant(fn, name=getattr(fn, "__name__", None))  # type: ignore[arg-type]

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

    # --- background job ownership tracking --------------------------------

    def register_owned_job(self, job_id: str) -> None:
        """Mark *job_id* as owned by this instance.

        The actual Job object lives in the process-level registry in
        ``mtp.tools.builtins.job``. close_instance() will ask that module
        to cancel all non-persistent jobs this instance owns.
        """
        self._owned_jobs.add(job_id)

    def drop_owned_job(self, job_id: str) -> None:
        self._owned_jobs.discard(job_id)

    def owned_job_ids(self) -> list[str]:
        return list(self._owned_jobs)

    def kill_all_jobs(self) -> None:
        """Cancel all non-persistent jobs owned by this instance.

        Delegates to ``mtp.tools.builtins.job._cancel_owned_jobs``.
        Persistent jobs remain in the registry to be read by other
        instances.
        """
        from mtp.tools.builtins.job import _cancel_owned_jobs
        owned = set(self._owned_jobs)
        self._owned_jobs.clear()
        _cancel_owned_jobs(self._instance_id or "<anonymous>", owned)

    def set_exec_cwd_override(self, cwd: Path | None) -> None:
        self._exec_cwd_override = cwd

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
        timeout: float | None = None,
    ) -> BlockingOutput:
        trace_tokens: tuple[Token, Token] | None = None
        # Hook: before_tool_use (async-first; sync callables run in thread)
        if self.exec_hook:
            hr = await self._call_exec_hook("before_tool_use", {"code": code})
            if hr and hr.get("action") == "block":
                return BlockingOutput(
                    stdout="",
                    stderr=str(hr.get("reason", "blocked by hook")),
                    instance_id=self._instance_id,
                    result=None, traceback=None,
                )
            code_override = hr.get("code") if hr else None
            if isinstance(code_override, str):
                code = code_override

        trace_tokens = _begin_tool_trace()
        exec_lock = self._exec_lock
        if exec_lock is None:
            exec_lock = threading.Lock()
            self._exec_lock = exec_lock
        if not exec_lock.acquire(blocking=False):
            error = InstanceBusyError(
                "Runtime instance is busy; create another instance or wait for the current execution to finish.",
            )
            return BlockingOutput(
                stdout="",
                stderr=str(error),
                instance_id=self._instance_id,
                result=None,
                tool_calls=_end_tool_trace(trace_tokens),
                traceback=Traceback.from_exception(error),
            )

        token = _current_instance.set(self)
        shell = self._shell or InteractiveShell()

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
        exec_result = None
        captured = None
        effective_timeout = timeout if timeout is not None else 120.0
        exec_cwd = get_exec_cwd()
        try:
            saved_ns = shell.user_ns
            exec_cwd = self._exec_cwd_override or get_exec_cwd()
            exec_cwd_str = str(exec_cwd) if exec_cwd is not None else None
            from mtp.infra import get_context_registry

            context_registry = get_context_registry() or self._context_registry
            shell.user_ns = self._user_ns
            try:
                # Run the cell in a worker thread so sync tools called from
                # within the cell can safely use run_sync() -> bg_loop without
                # deadlocking the main event loop.
                #
                # We schedule the task and wait via asyncio.wait() with a
                # timeout, *not* asyncio.wait_for() — because wait_for() on a
                # to_thread future blocks on the underlying thread finishing
                # even after the timeout fires (Python cannot cancel a running
                # thread). asyncio.wait() simply returns {done, pending} and
                # lets us proceed regardless. The pending task (and its thread)
                # is intentionally abandoned: the cell is detached and keeps
                # running in the ThreadPoolExecutor until it exits on its own.
                cell_task = asyncio.create_task(
                    asyncio.to_thread(
                        self._run_cell_in_thread,
                        shell,
                        code,
                        exec_cwd_str,
                        context_registry,
                    )
                )
                done, _pending = await asyncio.wait(
                    {cell_task}, timeout=effective_timeout,
                )
                if cell_task in done:
                    exec_result, captured = cell_task.result()
                    error = exec_result.error_in_exec or exec_result.error_before_exec if exec_result else None
                    stdout_text = captured.stdout if captured else ""
                    stderr_text = captured.stderr if captured else ""
                else:
                    # Cell thread is still running; surface a TimeoutError and
                    # return so the caller (e.g. pydantic-ai CallToolsNode) can
                    # proceed. The detached thread will keep running in the
                    # executor — Python cannot kill it. For long-running
                    # commands use job_start() + shell() / job_emit instead.
                    error = TimeoutError(
                        f"python_exec exceeded wall-clock timeout of {effective_timeout:.1f}s. "
                        f"The cell thread is detached and may still be running; "
                        f"use job_start(shell('...')) or job_start(callable, ...) for "
                        f"long-running work, and new_instance() if subsequent calls misbehave."
                    )
            except Exception as exc:
                error = exc
            finally:
                shell.user_ns = saved_ns
        finally:
            _current_instance.reset(token)
            exec_lock.release()

        # Last expression value (IPython semantics)
        result_value = exec_result.result if exec_result is not None else None
        if result_value is None and _code_assigns_name(code, "result"):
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

        tool_calls = _end_tool_trace(trace_tokens) if trace_tokens is not None else []
        output = BlockingOutput(
            stdout=stdout_text,
            stderr=stderr_text,
            instance_id=self._instance_id,
            result=result_value,
            tool_calls=tool_calls,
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

    def _run_cell_in_thread(
        self,
        shell: "InteractiveShell",
        code: str,
        exec_cwd_str: str | None,
        context_registry: object | None,
    ) -> tuple:
        """Execute a cell synchronously in a worker thread.

        Called via ``asyncio.to_thread`` so the bg_loop remains free to
        process ``run_sync`` submissions from tools called within the cell.
        Returns ``(exec_result, captured)``.
        """
        import asyncio as _asyncio

        original_cwd: str | None = None
        added_sys_path = False
        instance_token = _current_instance.set(self)
        registry_token = None
        try:
            if context_registry is not None:
                from mtp.infra import set_context_registry

                registry_token = set_context_registry(context_registry)
            if exec_cwd_str:
                original_cwd = os.getcwd()
                os.chdir(exec_cwd_str)
                if exec_cwd_str not in sys.path:
                    sys.path.insert(0, exec_cwd_str)
                    added_sys_path = True

            with capture_output() as captured:
                # Create a temporary event loop for IPython's async cell runner.
                # run_sync() calls from tools will submit to bg_loop (different
                # thread) — no deadlock.
                loop = _asyncio.new_event_loop()
                try:
                    exec_result = loop.run_until_complete(
                        shell.run_cell_async(code, store_history=True)
                    )
                finally:
                    loop.close()
            return exec_result, captured
        finally:
            if added_sys_path:
                try:
                    sys.path.remove(exec_cwd_str)
                except ValueError:
                    pass
            if original_cwd is not None:
                os.chdir(original_cwd)
            if registry_token is not None:
                from mtp.infra import reset_context_registry

                reset_context_registry(registry_token)
            _current_instance.reset(instance_token)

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

        Always routes through the shared background loop so concurrent
        callers from different threads share the same scheduling path.
        """
        from mtp.core.aio import run_sync
        return run_sync(self.exec(code=code, builtins=builtins))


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


def register_instance(
    instance: Instance,
    *,
    instance_id: str | None = None,
    description: str = "",
    bind: bool = False,
) -> str:
    resolved_id = instance_id or instance._instance_id or uuid4().hex
    with _instance_registry_lock:
        # Only raise on conflict when caller supplied an explicit id. Auto-
        # generated uuids won't collide in practice; self-reregistering an
        # existing instance (same object, same id) is tolerated.
        if instance_id is not None:
            existing = _registered_instances.get(resolved_id)
            if existing is not None and existing is not instance:
                raise InstanceIdConflictError(
                    f"instance id {resolved_id!r} already exists; use it "
                    f"directly via python_exec(instance_id={resolved_id!r}), "
                    f"inspect with list_instances(), or choose a different id."
                )
        _registered_instances[resolved_id] = instance
    instance._instance_id = resolved_id
    if description:
        instance.description = description
    if bind:
        set_instance(instance)
    return resolved_id


def get_registered_instance(instance_id: str, *, bind: bool = False) -> Instance:
    with _instance_registry_lock:
        instance = _registered_instances.get(instance_id)
    if instance is None:
        raise KeyError(f"Runtime instance '{instance_id}' not found")
    if bind:
        set_instance(instance)
    return instance


def list_registered_instances() -> list[str]:
    """Return all currently registered runtime instance ids (ids only)."""
    with _instance_registry_lock:
        return list(_registered_instances.keys())


def list_registered_instance_info() -> list["InstanceInfo"]:
    """Return rich info for all currently registered runtime instances."""
    with _instance_registry_lock:
        items = list(_registered_instances.items())
    result: list[InstanceInfo] = []
    for inst_id, inst in items:
        lock = inst._exec_lock
        busy = bool(lock is not None and lock.locked())
        job_count = len(inst._owned_jobs)
        result.append(
            InstanceInfo(
                id=inst_id,
                description=inst.description or "",
                busy=busy,
                job_count=job_count,
                notebook_path=inst.notebook_path,
            )
        )
    return result


def ensure_instance(instance: Instance | None = None) -> Instance:
    if instance is not None:
        return instance
    current = get_instance()
    if current is None:
        raise RuntimeError(
            "No active runtime instance. Create one with new_instance() or bind one with set_instance().",
        )
    return current


def new_instance(
    *,
    id: str | None = None,
    description: str = "",
) -> str:
    instance = Instance()
    return register_instance(
        instance, instance_id=id, description=description, bind=True,
    )


def close_instance(instance_id: str | None = None) -> bool:
    current = get_instance()
    target: Instance | None = None

    if instance_id is not None:
        with _instance_registry_lock:
            target = _registered_instances.pop(instance_id, None)
    else:
        target = current
        if target is not None and target._instance_id is not None:
            with _instance_registry_lock:
                _registered_instances.pop(target._instance_id, None)

    if target is None:
        if instance_id is None:
            clear_instance()
        return False

    target.kill_all_jobs()
    target.release_locks()
    target._instance_id = None
    if current is target:
        clear_instance()
    return True
