"""
Shared help text for tooling adapters.
"""

from __future__ import annotations

from .core import exec_doc

__all__ = [
    "tool_descriptions",
    "exec_description",
]


def tool_descriptions() -> dict[str, str]:
    return {
        "exec": exec_description(),
    }


def exec_description() -> str:
    return exec_doc()
