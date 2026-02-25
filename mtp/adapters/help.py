"""
Shared help text for MTP adapters.
"""

from __future__ import annotations

from mtp.core import exec_doc

__all__ = [
    "tool_descriptions",
    "exec_description",
]


def tool_descriptions(*, registry: "Registry | None" = None) -> dict[str, str]:
    return {
        "python_exec": exec_description(registry=registry),
    }


def exec_description(
    namespace: str | None = None,
    toolset: str | None = None,
    tool: str | None = None,
    registry: "Registry | None" = None,
) -> str:
    """Generate description for tool registration (used as tool.__doc__)."""
    return exec_doc(namespace, toolset, tool, registry=registry)
