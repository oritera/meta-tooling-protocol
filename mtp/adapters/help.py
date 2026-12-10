"""
Shared help text for MTP adapters.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from mtp.core import exec_doc

if TYPE_CHECKING:
    from mtp.infra.registry import Registry

__all__ = [
    "tool_descriptions",
    "exec_description",
]


def tool_descriptions(*, registry: "Registry | None" = None) -> dict[str, str]:
    return {
        "new_instance": (
            "Create a new runtime instance and return its instance_id. "
            "Accepts optional `id` (must be unique; raises on collision) and "
            "`description` (free-form note shown by list_instances)."
        ),
        "close_instance": "Close a runtime instance and release any held locks.",
        "list_instances": (
            "List currently registered runtime instances with descriptive metadata: "
            "`[{id, description, busy, job_count, notebook_path}]`."
        ),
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
