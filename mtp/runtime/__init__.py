"""
Runtime primitives for MTP.

Provides Instance, heap functions, and runtime tools for executing Python code.
For AI usage guide, see prompt.md in this directory.
"""

from __future__ import annotations

from .io import (
    BlockingInput,
    BlockingOutput,
    InstanceStatus,
    ToolCallTrace,
    Traceback,
    TracebackFrame,
)
from .runtime import (
    ExecHook,
    ExecHookPayload,
    ExecHookResult,
    Instance,
    InstanceBusyError,
    ToolCallBlockedError,
    get_instance,
    get_registered_instance,
    get_exec_cwd,
    register_instance,
    set_instance,
    set_exec_cwd,
    reset_instance,
    reset_exec_cwd,
    clear_instance,
    ensure_instance,
    new_instance,
    close_instance,
    get_exec_cwd,
    set_exec_cwd,
    reset_exec_cwd,
    get_global_heap,
    heap_get,
    heap_set,
    heap_delete,
    heap_keys,
    heap_clear,
    heap_release,
    heap_lock,
    heap_try_lock,
    Token,
)

__all__ = [
    "BlockingInput",
    "BlockingOutput",
    "InstanceStatus",
    "ToolCallBlockedError",
    "ToolCallTrace",
    "Traceback",
    "TracebackFrame",
    "Instance",
    "InstanceBusyError",
    "get_instance",
    "get_registered_instance",
    "get_exec_cwd",
    "register_instance",
    "set_instance",
    "set_exec_cwd",
    "reset_instance",
    "reset_exec_cwd",
    "clear_instance",
    "ensure_instance",
    "new_instance",
    "close_instance",
    "get_exec_cwd",
    "set_exec_cwd",
    "reset_exec_cwd",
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
    "register_runtime_tools",
]


def register_runtime_tools() -> None:
    """Register mtp.runtime tools for docs and in-process use."""
    from . import runtime_tools as _runtime_tools

    return None
