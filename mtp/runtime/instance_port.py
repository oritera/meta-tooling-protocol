"""Compatibility shim: re-export runtime types under portable names."""

from __future__ import annotations

from mtp.runtime.runtime import (
    ExecHook,
    ExecHookPayload,
    ExecHookResult,
    Instance,
)

# Portable aliases expected by intent_core
RuntimeInstance = Instance
RuntimeExecResult = dict  # placeholder — exec results are plain dicts
RuntimeNotebookMode = str  # placeholder — notebook mode is a string enum

__all__ = [
    "ExecHook",
    "ExecHookPayload",
    "ExecHookResult",
    "RuntimeExecResult",
    "RuntimeInstance",
    "RuntimeNotebookMode",
]
