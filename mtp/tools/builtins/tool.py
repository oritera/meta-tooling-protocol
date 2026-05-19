"""Tool management tools: tool_register, tool_unregister, tool_search."""

from __future__ import annotations

from typing import Any

from mtp.core.docgen import namespace, toolset, tool

namespace("mtp")
toolset("tool")


@tool()
def tool_register(
    code: str,
    *,
    namespace: str = "dynamic",
    toolset: str | None = None,
    name: str | None = None,
    persist: bool = True,
) -> dict[str, Any]:
    """Register a Python function as a reusable MTP tool.

    Code must contain a function definition. The function is registered
    into the MTP registry and becomes immediately available via
    ``from mtp.tools import <namespace>``.

    Args:
        code: Python source with function definition(s).
        namespace: Target namespace (default "dynamic").
        toolset: Optional toolset within namespace.
        name: Override tool name (defaults to function name).
        persist: Save to ~/.mtp/tools/ for cross-session reuse.

    Returns:
        Dict with namespace, name, description, path.
    """
    from mtp.infra.dynamic_tools import register_dynamic_tool

    return register_dynamic_tool(
        code, namespace=namespace, toolset=toolset, name=name, persist=persist,
    )


@tool()
def tool_unregister(
    namespace: str,
    name: str,
    *,
    toolset: str | None = None,
) -> dict[str, Any]:
    """Remove a dynamically registered tool.

    Args:
        namespace: Namespace the tool belongs to.
        name: Tool name to remove.
        toolset: Optional toolset within namespace.

    Returns:
        Dict with removal status.
    """
    from mtp.infra.dynamic_tools import unregister_dynamic_tool

    return unregister_dynamic_tool(namespace, name, toolset=toolset)


@tool()
def tool_search(
    query: str | None = None,
    *,
    namespace: str | None = None,
) -> list[dict[str, Any]]:
    """Search dynamically registered tools by name or description.

    Args:
        query: Search term (matches name and description).
        namespace: Limit search to a specific namespace.

    Returns:
        List of dicts with namespace, toolset, name, description.
    """
    from mtp.infra.dynamic_tools import search_dynamic_tools

    return search_dynamic_tools(query=query, namespace=namespace)
