"""Unified doc generation for OpenAPI, MCP, and manual doc registries."""

from __future__ import annotations

import inspect
import json
import sys
from pathlib import Path
from typing import Any, Callable

from pydantic import BaseModel, ConfigDict, Field

from mtp.infra.models import InfraManager, load_infra
from mtp.infra.registry import (
    DocModel,
    ToolModel,
    Registry,
    registry,
)
from mtp.core.markdown import md_section as _md_section, md_code as _md_code
from mtp.core.openapi_doc import (
    InfraToolDoc,
    infer_sdk_type as _infer_sdk_type,
    openapi_tool_docs as _openapi_tool_docs,
    openapi_list_namespaces,
    openapi_list_toolsets,
    openapi_list_tools,
    openapi_docs,
)
from .python_tools import name_module
from .mcp_client import list_tools_sync

__all__ = [
    "RegisteredTool",
    "render_sections",
    "gendoc",
    "namespace",
    "tool",
    "toolset",
    "register_namespace",
    "register_toolset",
    "register_tool",
    "register_namespace_tool",
    "iter_registered_tools",
    "DocGenerator",
    "register_generator",
    "get_generator",
    "list_generators",
    "list_namespaces",
    "list_toolsets",
    "list_tools",
    "docs",
    "help_doc",
]

def _resolve_registry(registry_override: Registry | None) -> Registry:
    if registry_override is not None:
        return registry_override
    from mtp.infra import get_registry

    return get_registry()


def render_sections(sections: list[tuple[str, str]]) -> str:
    rendered: list[str] = []
    for title, content in sections:
        if not content:
            continue
        rendered.append(_md_section(1, title, content))
    return "\n\n".join(rendered)


def _load_infra(infra: InfraManager | None = None, registry_override: Registry | None = None) -> None:
    from mtp.core.loader import load_all

    load_all(infra, registry=registry_override)


def doc(
    namespace: str | None = None,
    toolset: str | None = None,
    tool: str | None = None,
    infra: InfraManager | None = None,
    full: bool = False,
    registry_override: Registry | None = None,
) -> str:
    """Get documentation for MTP tools.

    Args:
        namespace: Namespace name (e.g., 'mtp', 'github')
        toolset: Toolset name within namespace
        tool: Tool name within toolset
        infra: InfraManager instance (optional)
        full: Include full documentation with runtime prompt

    Returns:
        Formatted documentation string

    Examples:
        doc()                    # All tools
        doc('mtp')              # MTP namespace
        doc('mtp', 'runtime')   # MTP runtime toolset
        doc(tool='python_exec') # Specific tool
    """
    infra = infra or load_infra()
    _load_infra(infra, registry_override)
    resolved = _resolve_registry(registry_override)
    if toolset is None and tool is None and isinstance(namespace, str) and "." in namespace:
        # Inline: split dotted path into (namespace, toolset, tool)
        parts = [part for part in namespace.split(".") if part]
        if parts:
            all_ns = resolved.list_all_namespaces()
            namespace, toolset, tool = None, None, None
            for idx in range(len(parts), 0, -1):
                candidate = ".".join(parts[:idx])
                if candidate in all_ns:
                    remainder = parts[idx:]
                    namespace = candidate
                    toolset = remainder[0] if len(remainder) > 0 else None
                    tool = remainder[1] if len(remainder) > 1 else None
                    break
            else:
                namespace = parts[0]
                toolset = parts[1] if len(parts) > 1 else None
                tool = parts[2] if len(parts) > 2 else None
    if namespace is None:
        if tool is None and toolset is not None:
            tool = toolset
            toolset = None
        return combined_docs(infra, tool=tool, full=full, registry_override=registry_override)
    if resolved.get_namespace(namespace) is not None:
        return manual_docs(namespace, toolset, tool, full=full, registry_override=registry_override)
    if resolved.get_mcp_entry(namespace) is not None or namespace in mcp_list_namespaces(infra):
        return mcp_docs(namespace, toolset, tool, infra=infra, full=full)
    if namespace not in openapi_list_namespaces(infra):
        return f"Unknown namespace: {namespace}"
    return openapi_docs(namespace, toolset, tool, infra=infra)


def help_doc(
    namespace: str | None = None,
    toolset: str | None = None,
    tool: str | None = None,
    infra: InfraManager | None = None,
    full: bool = False,
    registry_override: Registry | None = None,
) -> str:
    """Backwards-compatible alias for doc()."""
    return doc(
        namespace=namespace,
        toolset=toolset,
        tool=tool,
        infra=infra,
        full=full,
        registry_override=registry_override,
    )


def gendoc(infra: InfraManager | None = None) -> str:
    infra = infra or load_infra()
    return docs(generator="openapi", infra=infra)


# ── Registration API ──────────────────────────────────────────────────

def register_namespace(name: str, obj: Any = None, *, registry_override: Registry | None = None) -> None:
    """Register a namespace without using decorators.

    Args:
        name: Namespace name
        obj: Optional namespace object (module or class)
    """
    _resolve_registry(registry_override).register_namespace(name, obj)


def register_toolset(
    namespace_name: str,
    name: str,
    obj: type | None = None,
    *,
    registry_override: Registry | None = None,
) -> None:
    """Register a toolset without using decorators.

    Args:
        namespace_name: Parent namespace name
        name: Toolset name
        obj: Optional toolset class
    """
    _resolve_registry(registry_override).register_toolset(namespace_name, name, obj)


def register_tool(
    namespace_name: str,
    toolset_name: str,
    name: str,
    func: Callable[..., Any],
    *,
    registry_override: Registry | None = None,
) -> None:
    """Register a tool without using decorators.

    Args:
        namespace_name: Parent namespace name
        toolset_name: Parent toolset name
        name: Tool name
        func: Tool function
    """
    _resolve_registry(registry_override).register_tool(namespace_name, toolset_name, name, func)


def register_namespace_tool(
    namespace_name: str,
    name: str,
    func: Callable[..., Any],
    *,
    registry_override: Registry | None = None,
) -> None:
    """Register a tool at namespace level without using decorators.

    Args:
        namespace_name: Parent namespace name
        name: Tool name
        func: Tool function
    """
    _resolve_registry(registry_override).register_namespace_tool(namespace_name, name, func)


class RegisteredTool(BaseModel):
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    namespace: str
    toolset: str | None
    name: str
    func: Any
    docmodel: DocModel
    toolset_obj: type | None = None


InfraEntry = tuple[str, str, str | None, list[ToolModel | InfraToolDoc]]


def iter_registered_tools(infra: InfraManager | None = None, registry_override: Registry | None = None):
    infra = infra or load_infra()
    _load_infra(infra, registry_override)
    resolved_registry = _resolve_registry(registry_override)
    for ns_name in resolved_registry.list_namespaces():
        ns = resolved_registry.get_namespace(ns_name)
        if ns is None:
            continue
        for tool in ns.tools.values():
            yield RegisteredTool(
                namespace=ns_name,
                toolset=None,
                name=tool.name,
                func=tool.func,
                docmodel=tool.docmodel,
                toolset_obj=None,
            )
        for ts_name, ts in ns.toolsets.items():
            for tool in ts.tools.values():
                yield RegisteredTool(
                    namespace=ns_name,
                    toolset=ts_name,
                    name=tool.name,
                    func=tool.func,
                    docmodel=tool.docmodel,
                    toolset_obj=ts.obj,
                )


# ── Decorators ────────────────────────────────────────────────────────

def namespace(
    name: str | None = None,
    *,
    _registry: Registry | None = None,
    _caller_module: str | None = None,
):
    import inspect as _inspect
    import sys as _sys

    if _caller_module is None:
        frame = _inspect.currentframe().f_back
        caller_module = frame.f_globals["__name__"]
    else:
        caller_module = _caller_module
    name = name or caller_module.split(".")[-1]

    parent_ns = None
    if "." in caller_module:
        parent_module = _sys.modules.get(caller_module.rsplit(".", 1)[0])
        if parent_module:
            parent_ns = getattr(parent_module, "__namespace__", None)  # set by @namespace decorator

    full_name = f"{parent_ns}.{name}" if parent_ns else name
    current_module = _sys.modules[caller_module]
    current_module.__namespace__ = full_name
    resolved_registry = _resolve_registry(_registry)
    resolved_registry.register_namespace(full_name, current_module)
    current_module.man = lambda: resolved_registry.get_namespace(full_name).man(registry=resolved_registry)

    return full_name


def tool(name: str | None = None, desc: str | None = None, *, toolset: str | None = None, _registry: Registry | None = None):
    from functools import wraps
    from typing import cast

    class _ToolDescriptor:
        def __init__(self, func: Callable[..., Any]) -> None:
            # func is always the wrapped function from tool().wrap() with attrs set at lines 371-375
            self._func = func
            self.__name__ = func.__name__
            self.__qualname__ = func.__qualname__
            self.__doc__ = func.__doc__
            self.__tool_name__ = func.__tool_name__
            self.__is_tool__ = func.__is_tool__
            self.__docmodel__ = func.__docmodel__
            self.man = func.man

        def __call__(self, *a, **k):
            return self._func(*a, **k)

        def __get__(self, instance, owner):
            return self._func.__get__(instance, owner)

        def __set_name__(self, owner, name: str) -> None:
            if "<locals>" in self.__qualname__:
                return
            import sys as _sys

            module = _sys.modules[owner.__module__]
            namespace_name = getattr(module, "__namespace__", None)  # set by @namespace decorator
            if not namespace_name:
                parent_ns = None
                if "." in module.__name__:
                    parent_module = _sys.modules.get(module.__name__.rsplit(".", 1)[0])
                    if parent_module:
                        parent_ns = getattr(parent_module, "__namespace__", None)  # set by @namespace decorator
                namespace_name = parent_ns or module.__name__
                module.__namespace__ = namespace_name
                resolved_registry = _resolve_registry(_registry)
                resolved_registry.register_namespace(namespace_name, module)
                module.man = lambda: resolved_registry.get_namespace(namespace_name).man(registry=resolved_registry)

            toolset_name = getattr(owner, "__toolset_name__", None) or owner.__name__  # set by prior @tool.__set_name__
            owner.__toolset_name__ = toolset_name
            if not getattr(owner, "__namespace__", None):  # set by prior @tool.__set_name__
                owner.__namespace__ = namespace_name
            tools = getattr(owner, "__tools__", None)  # set by prior @tool.__set_name__
            if tools is None:
                tools = []
                owner.__tools__ = tools
            if name not in tools:
                tools.append(name)
            if not getattr(owner, "__docmodel__", None):  # set by prior @tool.__set_name__
                owner.__docmodel__ = DocModel.from_docstring(owner.__doc__ or "", toolset_name)

            resolved_registry = _resolve_registry(_registry)
            resolved_registry.register_toolset(namespace_name, toolset_name, owner)
            resolved_registry.register_tool(namespace_name, toolset_name, self._func.__tool_name__, self._func)
            owner.man = classmethod(lambda c: resolved_registry.get_toolset(namespace_name, toolset_name).man())

    def wrap(func: Callable[..., Any]):
        tool_name = name or func.__name__
        doc_model = DocModel(description=desc) if desc else DocModel.from_function(func)

        @wraps(func)
        async def async_wrapped(*a, **k):
            return await func(*a, **k)

        @wraps(func)
        def sync_wrapped(*a, **k):
            return func(*a, **k)

        wrapped = async_wrapped if inspect.iscoroutinefunction(func) else sync_wrapped
        wrapped.__tool_name__ = tool_name
        wrapped.__is_tool__ = True
        wrapped.__is_async__ = inspect.iscoroutinefunction(func)
        wrapped.__docmodel__ = doc_model
        wrapped.__doc__ = doc_model.man(tool_name)
        wrapped.man = lambda: doc_model.man(tool_name)

        qualname = func.__qualname__
        if "." not in qualname or "<locals>" in qualname:
            import sys as _sys

            module = _sys.modules[func.__module__]
            resolved_registry = _resolve_registry(_registry)
            namespace_name = getattr(module, "__namespace__", None)  # set by @namespace decorator
            if not namespace_name:
                namespace_name = "mtp"
                module.__namespace__ = namespace_name
                resolved_registry.register_namespace(namespace_name, module)
                module.man = lambda: resolved_registry.get_namespace(namespace_name).man(registry=resolved_registry)
                resolved_toolset = toolset or getattr(module, "__toolset__", None) or module.__name__.split(".")[-1]  # set by toolset()
                resolved_registry.register_toolset(namespace_name, resolved_toolset, None)
                resolved_registry.register_tool(namespace_name, resolved_toolset, tool_name, wrapped)
                return wrapped
            namespace_name = cast(str, namespace_name)
            resolved_toolset = toolset or getattr(module, "__toolset__", None)  # set by toolset()
            if resolved_toolset:
                resolved_registry.register_toolset(namespace_name, resolved_toolset, None)
                resolved_registry.register_tool(namespace_name, resolved_toolset, tool_name, wrapped)
            else:
                resolved_registry.register_namespace_tool(namespace_name, tool_name, wrapped)
            return wrapped
        return _ToolDescriptor(wrapped)

    if callable(name) and desc is None and not isinstance(name, str):
        func = name
        name = None
        return wrap(func)

    return wrap


def toolset(name: str | None = None, *, _registry: Registry | None = None):
    import inspect as _inspect
    import sys as _sys

    # Module-level statement: ``toolset("fs")`` — set __toolset__ on caller module
    # and pre-register the toolset in the registry so subsequent @tool() calls
    # can resolve it.
    if name is not None:
        frame = _inspect.currentframe().f_back
        caller_module = _sys.modules.get(frame.f_globals["__name__"])
        if caller_module is not None:
            caller_module.__toolset__ = name
            ns = getattr(caller_module, "__namespace__", None)  # set by @namespace decorator
            if ns:
                _resolve_registry(_registry).register_toolset(ns, name, None)

    def wrap(cls: type) -> type:
        tools = [n for n in dir(cls) if not n.startswith("_") and getattr(getattr(cls, n), "__is_tool__", False)]  # @tool-decorated methods
        toolset_name = name or cls.__name__
        from typing import cast

        module = _sys.modules[cls.__module__]
        resolved_registry = _resolve_registry(_registry)
        ns = getattr(module, "__namespace__", None)  # set by @namespace decorator
        if not ns:
            parent_ns = None
            if "." in module.__name__:
                parent_module = _sys.modules.get(module.__name__.rsplit(".", 1)[0])
                if parent_module:
                    parent_ns = getattr(parent_module, "__namespace__", None)  # set by @namespace decorator
            ns = parent_ns or module.__name__
            module.__namespace__ = ns
            resolved_registry.register_namespace(ns, module)
            module.man = lambda: resolved_registry.get_namespace(ns).man(registry=resolved_registry)
        ns = cast(str, ns)

        cls.__toolset_name__ = toolset_name
        cls.__namespace__ = ns
        cls.__tools__ = tools
        cls.__docmodel__ = DocModel.from_docstring(cls.__doc__ or "", toolset_name)

        if toolset_name != cls.__name__:
            resolved_registry.remove_toolset(ns, cls.__name__)

        resolved_registry.register_toolset(ns, toolset_name, cls)
        for t in tools:
            tool_attr = getattr(cls, t)  # @tool-decorated method
            resolved_registry.register_tool(ns, toolset_name, tool_attr.__tool_name__, tool_attr)

        cls.man = classmethod(lambda c: resolved_registry.get_toolset(ns, toolset_name).man())
        return cls

    return wrap


# ── Manual doc helpers ────────────────────────────────────────────────

def manual_list_namespaces(registry_override: Registry | None = None) -> list[str]:
    _load_infra(registry_override=registry_override)
    return _resolve_registry(registry_override).list_namespaces()


def manual_list_toolsets(namespace_name: str, registry_override: Registry | None = None) -> list[str]:
    _load_infra(registry_override=registry_override)
    return _resolve_registry(registry_override).list_toolsets(namespace_name)


def manual_list_tools(
    namespace_name: str,
    toolset_name: str,
    registry_override: Registry | None = None,
) -> list[str]:
    _load_infra(registry_override=registry_override)
    return _resolve_registry(registry_override).list_tools(namespace_name, toolset_name)


def manual_docs(
    namespace_name: str | None = None,
    toolset_name: str | None = None,
    tool_name: str | None = None,
    full: bool = False,
    registry_override: Registry | None = None,
) -> str:
    _load_infra(registry_override=registry_override)
    resolved_registry = _resolve_registry(registry_override)
    if namespace_name and toolset_name and tool_name:
        tool = resolved_registry.get_tool(namespace_name, toolset_name, tool_name)
        if tool is None:
            return f"Unknown tool: {namespace_name}.{toolset_name}.{tool_name}"
        return tool.man()
    if namespace_name and toolset_name:
        toolset = resolved_registry.get_toolset(namespace_name, toolset_name)
        if toolset is None:
            return f"Unknown toolset: {namespace_name}.{toolset_name}"
        return toolset.man()
    if namespace_name:
        namespace = resolved_registry.get_namespace(namespace_name)
        if namespace is None:
            return f"Unknown namespace: {namespace_name}"
        return namespace.man(registry=resolved_registry)
    return "\n\n".join(
        resolved_registry.get_namespace(ns).man(registry=resolved_registry)
        for ns in resolved_registry.list_namespaces()
    )


# ── Internal helpers for combined_docs ────────────────────────────────

def _append_tool_doc(lines: list[str], tool: ToolModel) -> None:
    lines.append(f"### {tool.name}")
    if tool.docmodel.description:
        lines.append(tool.docmodel.description)
    if tool.docmodel.signature:
        lines.append(_md_code(tool.docmodel.signature))
    lines.append("")


def _tool_filter_match(tool_filter: str, tool: ToolModel | InfraToolDoc) -> bool:
    """Check if a tool matches the given filter string."""
    name = tool.name
    toolset = tool.toolset or ""

    if name == tool_filter:
        return True
    if toolset and name and tool_filter in {toolset, f"{toolset}.{name}"}:
        return True
    if "." in name and name.split(".")[-1] == tool_filter:
        return True
    return False


def _get_infra_tools(namespace: str, registry_override: Registry | None = None) -> list[ToolModel]:
    """Get all tools for a namespace from registry."""
    ns_model = _resolve_registry(registry_override).get_namespace(namespace)
    if not ns_model:
        return []
    tools: list[ToolModel] = []
    for toolset in sorted(ns_model.toolsets.values(), key=lambda item: item.name):
        for tool_item in sorted(toolset.tools.values(), key=lambda item: item.name):
            tools.append(tool_item)
    for tool_item in sorted(ns_model.tools.values(), key=lambda item: item.name):
        tools.append(tool_item)
    return tools


# ── Combined docs ─────────────────────────────────────────────────────

def combined_docs(
    infra: InfraManager | None = None,
    tool: str | None = None,
    full: bool = False,
    registry_override: Registry | None = None,
) -> str:
    infra = infra or load_infra()
    _load_infra(infra, registry_override)
    lines: list[str] = []

    # Add MTP runtime prompt when full mode is enabled
    if full and tool is None:
        prompt_file = Path(__file__).parent.parent / "runtime" / "prompt.md"
        if prompt_file.exists():
            prompt_content = prompt_file.read_text(encoding="utf-8").strip()
            if prompt_content:
                lines.append(prompt_content)
                lines.append("")
                lines.append("---")
                lines.append("")

    resolved_registry = _resolve_registry(registry_override)
    mtp_ns = resolved_registry.get_namespace("mtp")
    if mtp_ns:
        all_mtp_tools: list[ToolModel] = []
        non_runtime_toolsets = {
            ts_name: ts for ts_name, ts in mtp_ns.toolsets.items() if ts_name != "runtime"
        }
        for ts in non_runtime_toolsets.values():
            all_mtp_tools.extend(ts.tools.values())
        all_mtp_tools.extend(mtp_ns.tools.values())

        runtime_toolset = mtp_ns.toolsets.get("runtime")
        if tool is not None:
            all_mtp_tools = [t for t in all_mtp_tools if _tool_filter_match(tool, t)]

        if tool is None or all_mtp_tools:
            lines.append("# mtp")
            if not full and mtp_ns.docmodel.description:
                lines.append(mtp_ns.docmodel.description)
            lines.append("")

            if runtime_toolset:
                lines.append("## runtime")
                if runtime_toolset.docmodel.description:
                    lines.append(runtime_toolset.docmodel.description)
                lines.append("")

            for ts_name in sorted(non_runtime_toolsets):
                ts = non_runtime_toolsets[ts_name]
                ts_tools = list(ts.tools.values())
                if tool is not None:
                    ts_tools = [t for t in ts_tools if _tool_filter_match(tool, t)]
                if not ts_tools and tool is not None:
                    continue
                lines.append(f"## {ts.name}")
                if ts.docmodel.description:
                    lines.append(ts.docmodel.description)
                lines.append("")
                for t in sorted(ts_tools, key=lambda item: item.name):
                    _append_tool_doc(lines, t)

            ns_tools = list(mtp_ns.tools.values())
            if tool is not None:
                ns_tools = [t for t in ns_tools if _tool_filter_match(tool, t)]
            if ns_tools:
                for tool_item in sorted(ns_tools, key=lambda item: item.name):
                    _append_tool_doc(lines, tool_item)

            if not all_mtp_tools and tool is None:
                lines.append("No builtin tools registered.")
                lines.append("")

    lines.append("# infra")
    lines.append("Registered external tools from infra.yaml.")
    lines.append("")

    entries: list[InfraEntry] = []

    # Merge SDK entries from infra + registry, deduplicate by name
    _seen_sdk: set[str] = set()
    sdk_list = list(infra.sdks) + [e for e in resolved_registry.sdk_entries() if e.name not in {s.name for s in infra.sdks}]
    for entry in sdk_list:
        if entry.name in _seen_sdk:
            continue
        _seen_sdk.add(entry.name)
        entry_type = entry.type or _infer_sdk_type(entry)
        desc = f"source: {entry.source}"
        tools: list[InfraToolDoc] = []
        try:
            tools = _openapi_tool_docs(entry)
        except Exception:
            tools = []
        if tool is not None:
            tools = [t for t in tools if _tool_filter_match(tool, t)]
            if not tools and entry.name != tool:
                continue
        entries.append((entry.name, entry_type, desc, tools))

    # Merge MCP entries from infra + registry, deduplicate by name
    _seen_mcp: set[str] = set()
    mcp_list = list(infra.mcps) + [e for e in resolved_registry.mcp_entries() if e.name not in {m.name for m in infra.mcps}]
    for entry in mcp_list:
        if entry.name in _seen_mcp:
            continue
        _seen_mcp.add(entry.name)
        desc = entry.description or f"transport: {entry.transport}"
        tools: list[InfraToolDoc] = []
        try:
            tool_items = list_tools_sync(entry)
            for tool_item in tool_items:
                if not tool_item.name:
                    continue
                tools.append(
                    InfraToolDoc(
                        name=tool_item.name,
                        toolset=entry.name,
                        description=tool_item.description,
                    )
                )
        except Exception:
            tools = []
        if tool is not None:
            tools = [t for t in tools if _tool_filter_match(tool, t)]
            if not tools and entry.name != tool:
                continue
        entries.append((entry.name, "mcp", desc, tools))

    for entry in infra.python:
        desc = entry.description or f"path: {entry.path}"
        module_name = entry.module or name_module(entry.name)
        module = sys.modules.get(module_name)
        ns_name = getattr(module, "__namespace__", module_name) if module else module_name  # set by @namespace decorator
        tools = _get_infra_tools(ns_name, registry_override=registry_override)
        if tool is not None:
            tools = [t for t in tools if _tool_filter_match(tool, t)]
            if not tools and entry.name != tool:
                continue
        entries.append((entry.name, "python", desc, tools))

    # Get CMD namespaces from infra and fetch tools from registry
    cmd_namespaces = {entry.namespace or entry.name for entry in infra.cmd_entries()}
    for namespace in sorted(cmd_namespaces):
        tools = _get_infra_tools(namespace, registry_override=registry_override)
        if tool is not None:
            tools = [t for t in tools if _tool_filter_match(tool, t)]
            if not tools:
                continue
        entries.append((namespace, "cmd", None, tools))

    if not entries:
        if tool is None:
            lines.append("No infra tools registered. Run `mtp add ...` first.")
        else:
            lines.append(f"No infra tools matched: {tool}")
        return "\n".join(lines).strip()

    for name, entry_type, desc, tools in sorted(entries, key=lambda item: item[0]):
        lines.append(f"## {name}")
        lines.append(f"type: {entry_type}")
        lines.append(f"import: from mtp.tools import {name}")
        if desc:
            lines.append(desc)
        lines.append("")
        if not tools:
            lines.append("No tools discovered.")
            lines.append("")
            continue
        if any(tool_item.toolset for tool_item in tools):
            toolsets: dict[str, list[InfraToolDoc]] = {}
            for tool_item in tools:
                toolsets.setdefault(tool_item.toolset or "default", []).append(tool_item)
            for toolset_name, tool_items in sorted(toolsets.items()):
                lines.append(f"### {toolset_name}")
                lines.append("")
                for tool_item in sorted(tool_items, key=lambda item: item.name):
                    lines.append(f"#### {tool_item.name}")
                    if tool_item.description:
                        lines.append(tool_item.description)
                    if tool_item.signature:
                        lines.append(_md_code(tool_item.signature))
                    lines.append("")
        else:
            for tool_item in tools:
                lines.append(f"### {tool_item.name}")
                if tool_item.description:
                    lines.append(tool_item.description)
                if tool_item.signature:
                    lines.append(_md_code(tool_item.signature))
                lines.append("")

    return "\n".join(lines).strip()


# ── MCP doc helpers ───────────────────────────────────────────────────

def _get_mcp_entry(namespace_name: str, infra: InfraManager) -> Any | None:
    for entry in infra.mcps:
        if entry.name == namespace_name:
            return entry
    return None


def mcp_list_namespaces(infra: InfraManager | None = None) -> list[str]:
    infra = infra or load_infra()
    return sorted({entry.name for entry in infra.mcps if entry.name})


def mcp_list_toolsets(namespace_name: str, infra: InfraManager | None = None) -> list[str]:
    return [namespace_name]


def mcp_list_tools(
    namespace_name: str,
    toolset_name: str | None = None,
    infra: InfraManager | None = None,
) -> list[str]:
    infra = infra or load_infra()
    entry = _get_mcp_entry(namespace_name, infra)
    if entry is None:
        return []
    try:
        tools = list_tools_sync(entry)
    except Exception:
        return []
    return [tool.name for tool in tools if tool.name]


def mcp_docs(
    namespace: str | None = None,
    toolset: str | None = None,
    tool: str | None = None,
    infra: InfraManager | None = None,
    full: bool = False,
) -> str:
    infra = infra or load_infra()
    if tool is None and toolset is not None:
        tool = toolset
        toolset = None
    entries = infra.mcps
    if namespace:
        entry = _get_mcp_entry(namespace, infra)
        if entry is None:
            return f"Unknown namespace: {namespace}"
        entries = [entry]
    if not entries:
        return "No MCP servers registered. Run `mtp add <name>` first."

    sections: list[str] = []
    for entry in entries:
        sections.append(f"# {entry.name}")
        if entry.description:
            sections.append(entry.description)
        if entry.server or entry.version:
            server_desc = entry.server or "unknown"
            version_desc = entry.version or "unknown"
            sections.append(f"Registry: {server_desc}@{version_desc}")
        sections.append(f"Transport: {entry.transport}")
        sections.append("")
        try:
            tools = list_tools_sync(entry)
        except Exception as exc:
            sections.append(f"Failed to fetch tools: {exc}")
            sections.append("")
            continue
        for tool_item in tools:
            tool_name = tool_item.name
            if not tool_name:
                continue
            if tool and tool_name != tool:
                continue
            sections.append(f"## {tool_name}")
            if tool_item.description:
                sections.append(tool_item.description)
            schema = tool_item.input_schema
            if schema:
                sections.append(_md_section(3, "Input Schema", _md_code(json.dumps(schema, indent=2), lang="json")))
            sections.append("")
        sections.append("")
    return "\n".join(section for section in sections if section is not None)


# ── DocGenerator plugin system ────────────────────────────────────────

class DocGenerator(BaseModel):
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    list_namespaces: Callable[..., list[str]]
    list_toolsets: Callable[..., list[str]]
    list_tools: Callable[..., list[str]]
    docs: Callable[..., str]


_GENERATORS: dict[str, DocGenerator] = {}


def register_generator(name: str, generator: DocGenerator) -> None:
    _GENERATORS[name] = generator


def get_generator(name: str) -> DocGenerator:
    if name not in _GENERATORS:
        raise KeyError(f"Unknown doc generator: {name}")
    return _GENERATORS[name]


def list_generators() -> list[str]:
    return sorted(_GENERATORS.keys())


def list_namespaces(
    generator: str = "openapi",
    infra: InfraManager | None = None,
    registry_override: Registry | None = None,
) -> list[str]:
    gen = get_generator(generator)
    if generator in {"openapi", "mcp"}:
        return gen.list_namespaces(infra=infra)
    if generator == "manual" and registry_override is not None:
        return manual_list_namespaces(registry_override=registry_override)
    return gen.list_namespaces()


def list_toolsets(
    namespace: str,
    generator: str = "openapi",
    infra: InfraManager | None = None,
    registry_override: Registry | None = None,
) -> list[str]:
    gen = get_generator(generator)
    if generator in {"openapi", "mcp"}:
        return gen.list_toolsets(namespace, infra=infra)
    if generator == "manual" and registry_override is not None:
        return manual_list_toolsets(namespace, registry_override=registry_override)
    return gen.list_toolsets(namespace)


def list_tools(
    namespace: str,
    toolset: str,
    generator: str = "openapi",
    infra: InfraManager | None = None,
    registry_override: Registry | None = None,
) -> list[str]:
    gen = get_generator(generator)
    if generator in {"openapi", "mcp"}:
        return gen.list_tools(namespace, toolset, infra=infra)
    if generator == "manual" and registry_override is not None:
        return manual_list_tools(namespace, toolset, registry_override=registry_override)
    return gen.list_tools(namespace, toolset)


def docs(
    namespace: str | None = None,
    toolset: str | None = None,
    tool: str | None = None,
    generator: str = "openapi",
    infra: InfraManager | None = None,
    registry_override: Registry | None = None,
) -> str:
    gen = get_generator(generator)
    if generator in {"openapi", "mcp"}:
        return gen.docs(namespace=namespace, toolset=toolset, tool=tool, infra=infra)
    if generator == "manual" and registry_override is not None:
        return manual_docs(
            namespace_name=namespace,
            toolset_name=toolset,
            tool_name=tool,
            registry_override=registry_override,
        )
    return gen.docs(namespace_name=namespace, toolset_name=toolset, tool_name=tool)


register_generator(
    "openapi",
    DocGenerator(
        list_namespaces=openapi_list_namespaces,
        list_toolsets=openapi_list_toolsets,
        list_tools=openapi_list_tools,
        docs=openapi_docs,
    ),
)
register_generator(
    "manual",
    DocGenerator(
        list_namespaces=manual_list_namespaces,
        list_toolsets=manual_list_toolsets,
        list_tools=manual_list_tools,
        docs=manual_docs,
    ),
)
register_generator(
    "mcp",
    DocGenerator(
        list_namespaces=mcp_list_namespaces,
        list_toolsets=mcp_list_toolsets,
        list_tools=mcp_list_tools,
        docs=mcp_docs,
    ),
)
