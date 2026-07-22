"""Unified doc generation for OpenAPI, MCP, and manual doc registries."""

from __future__ import annotations

import inspect
import json
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from mtp.infra.models import InfraManager, McpInfra, OpenApiInfra, load_infra
from mtp.infra.registry import (
    DocModel,
    ToolModel,
    iter_infra_namespaces,
    NamespaceModel,
    Registry,
)
from mtp.infra import registry
from mtp.core.markdown import md_section as _md_section, md_code as _md_code
from mtp.core.openapi_doc import (
    InfraToolDoc,
    infer_sdk_type as _infer_sdk_type,
    openapi_tool_docs as _openapi_tool_docs,
    _iter_openapi_operations,
    _load_openapi_spec,
    _openapi_tag_descriptions,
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

ToolCallable = Callable[..., object]


def _resolve_registry(registry_override: Registry | None) -> Registry:
    if registry_override is not None:
        return registry_override
    from mtp.infra import get_registry

    return get_registry()


def _is_manual_namespace(namespace_name: str, registry_override: Registry | None = None) -> bool:
    namespace = _resolve_registry(registry_override).get_namespace(namespace_name)
    return namespace is not None and namespace.infra_type is None


def _is_local_namespace(namespace_name: str, registry_override: Registry | None = None) -> bool:
    namespace = _resolve_registry(registry_override).get_namespace(namespace_name)
    return namespace is not None and namespace.infra_type in {None, "python", "cmd"}


def _infra_namespace(
    namespace_name: str,
    *,
    registry_override: Registry | None = None,
    infra_types: set[str] | None = None,
) -> NamespaceModel | None:
    namespace = _resolve_registry(registry_override).get_namespace(namespace_name)
    if namespace is None or namespace.infra_type is None:
        return None
    if infra_types is not None and namespace.infra_type not in infra_types:
        return None
    return namespace


def render_sections(sections: list[tuple[str, str]]) -> str:
    rendered: list[str] = []
    for title, content in sections:
        if not content:
            continue
        rendered.append(_md_section(1, title, content))
    return "\n\n".join(rendered)


def _ensure_registry_loaded(
    infra: InfraManager | None = None,
    registry_override: Registry | None = None,
) -> Registry:
    from mtp.core.loader import load_all

    resolved = _resolve_registry(registry_override)
    if infra is not None:
        load_all(infra, registry=resolved)
    elif registry_override is None:
        load_all(None, registry=resolved)
    return resolved


def _export_scope_error(namespace_name: str, toolset_name: str | None, tool_name: str) -> str:
    name = ".".join(part for part in (namespace_name, toolset_name or "", tool_name) if part)
    return f"Tool '{name}' is not available in the active tool scope"


def _resolve_exported_tool(
    namespace_name: str,
    toolset_name: str | None,
    tool_name: str,
):
    from mtp.infra import get_registry
    from mtp.runtime import ToolCallBlockedError

    registry = get_registry()
    namespace_model = registry.get_namespace(namespace_name)
    tool_model = None
    if namespace_model is not None:
        if toolset_name:
            toolset_model = namespace_model.toolsets.get(toolset_name)
            if toolset_model is not None:
                tool_model = toolset_model.tools.get(tool_name)
        else:
            tool_model = namespace_model.tools.get(tool_name)
            if tool_model is None:
                for toolset_model in namespace_model.toolsets.values():
                    tool_model = toolset_model.tools.get(tool_name)
                    if tool_model is not None:
                        break
    if tool_model is None:
        raise ToolCallBlockedError(_export_scope_error(namespace_name, toolset_name, tool_name))
    return tool_model, namespace_model.infra_type or ""


def _copy_tool_attrs(target: ToolCallable, source: ToolCallable) -> ToolCallable:
    target.__tool_name__ = source.__tool_name__
    target.__is_tool__ = source.__is_tool__
    target.__is_async__ = source.__is_async__
    target.__docmodel__ = source.__docmodel__
    target.__doc__ = source.__doc__
    target.man = source.man
    return target


def _exported_tool_callable(
    raw: ToolCallable,
    *,
    namespace_name: str,
    toolset_name: str | None,
    tool_name: str,
    is_async: bool,
) -> ToolCallable:
    from functools import wraps

    if is_async:
        @wraps(raw)
        async def _async_export(*args: object, **kwargs: object) -> object:
            tool_model, infra_type = _resolve_exported_tool(
                namespace_name,
                toolset_name,
                tool_name,
            )
            return await tool_model.wrap_callable(raw, infra_type=infra_type)(*args, **kwargs)

        exported = _copy_tool_attrs(_async_export, raw)
        exported.__namespace_name__ = namespace_name
        exported.__toolset_name__ = toolset_name
        return exported

    @wraps(raw)
    def _sync_export(*args: object, **kwargs: object) -> object:
        tool_model, infra_type = _resolve_exported_tool(
            namespace_name,
            toolset_name,
            tool_name,
        )
        return tool_model.wrap_callable(raw, infra_type=infra_type)(*args, **kwargs)

    exported = _copy_tool_attrs(_sync_export, raw)
    exported.__namespace_name__ = namespace_name
    exported.__toolset_name__ = toolset_name
    return exported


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
    resolved = _ensure_registry_loaded(infra, registry_override)
    if toolset is None and tool is None and isinstance(namespace, str) and "." in namespace:
        # Inline: split dotted path into (namespace, toolset, tool)
        parts = [part for part in namespace.split(".") if part]
        if parts:
            all_ns = resolved.list_namespaces()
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
        return combined_docs(infra=infra, tool=tool, full=full, registry_override=resolved)
    if _is_local_namespace(namespace, resolved):
        return manual_docs(namespace, toolset, tool, full=full, registry_override=registry_override)
    namespace_model = _infra_namespace(namespace, registry_override=resolved)
    if namespace_model is None:
        return f"Unknown namespace: {namespace}"
    if namespace_model.infra_type == "mcp":
        return mcp_docs(namespace, toolset, tool, infra=infra, full=full, registry_override=resolved)
    return openapi_docs(namespace, toolset, tool, infra=infra, registry_override=resolved)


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

def register_namespace(name: str, obj: object | None = None, *, registry_override: Registry | None = None) -> None:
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
    func: ToolCallable,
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
    func: ToolCallable,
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
    func: ToolCallable
    docmodel: DocModel
    toolset_obj: type | None = None


InfraEntry = tuple[str, str, str | None, list[ToolModel | InfraToolDoc]]


def iter_registered_tools(
    infra: InfraManager | None = None,
    registry_override: Registry | None = None,
) -> Iterator[RegisteredTool]:
    resolved_registry = _ensure_registry_loaded(infra, registry_override)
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

    if parent_ns and (name == parent_ns or name.startswith(f"{parent_ns}.")):
        full_name = name
    else:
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
        def __init__(self, func: ToolCallable) -> None:
            # func is always the wrapped function from tool().wrap() with attrs set at lines 371-375
            self._func = func
            self.__name__ = func.__name__
            self.__qualname__ = func.__qualname__
            self.__doc__ = func.__doc__
            self.__tool_name__ = func.__tool_name__
            self.__is_tool__ = func.__is_tool__
            self.__is_async__ = func.__is_async__
            self.__docmodel__ = func.__docmodel__
            self.man = func.man

        def __call__(self, *a: object, **k: object) -> object:
            exported = self._export(self._func)
            return exported(*a, **k)

        def __get__(self, instance: object, owner: type) -> object:
            bound = self._func.__get__(instance, owner)
            return self._export(bound)

        def _export(self, func: ToolCallable) -> ToolCallable:
            namespace_name = getattr(self, "__namespace_name__", "")
            toolset_name = getattr(self, "__toolset_name__", None)
            if not namespace_name:
                return func
            return _exported_tool_callable(
                func,
                namespace_name=namespace_name,
                toolset_name=toolset_name,
                tool_name=self.__tool_name__,
                is_async=self.__is_async__,
            )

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
            self.__namespace_name__ = namespace_name
            self.__toolset_name__ = toolset_name

    def wrap(func: ToolCallable):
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
                return _exported_tool_callable(
                    wrapped,
                    namespace_name=namespace_name,
                    toolset_name=resolved_toolset,
                    tool_name=tool_name,
                    is_async=wrapped.__is_async__,
                )
            namespace_name = cast(str, namespace_name)
            resolved_toolset = toolset or getattr(module, "__toolset__", None)  # set by toolset()
            if resolved_toolset:
                resolved_registry.register_toolset(namespace_name, resolved_toolset, None)
                resolved_registry.register_tool(namespace_name, resolved_toolset, tool_name, wrapped)
            else:
                resolved_registry.register_namespace_tool(namespace_name, tool_name, wrapped)
            return _exported_tool_callable(
                wrapped,
                namespace_name=namespace_name,
                toolset_name=resolved_toolset,
                tool_name=tool_name,
                is_async=wrapped.__is_async__,
            )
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
    resolved = _ensure_registry_loaded(registry_override=registry_override)
    return [
        name
        for name in resolved.list_namespaces()
        if _is_manual_namespace(name, registry_override)
    ]


def manual_list_toolsets(namespace_name: str, registry_override: Registry | None = None) -> list[str]:
    resolved = _ensure_registry_loaded(registry_override=registry_override)
    if not _is_local_namespace(namespace_name, resolved):
        return []
    return resolved.list_toolsets(namespace_name)


def manual_list_tools(
    namespace_name: str,
    toolset_name: str,
    registry_override: Registry | None = None,
) -> list[str]:
    resolved = _ensure_registry_loaded(registry_override=registry_override)
    if not _is_local_namespace(namespace_name, resolved):
        return []
    return resolved.list_tools(namespace_name, toolset_name)


def manual_docs(
    namespace_name: str | None = None,
    toolset_name: str | None = None,
    tool_name: str | None = None,
    full: bool = False,
    registry_override: Registry | None = None,
) -> str:
    resolved_registry = _ensure_registry_loaded(registry_override=registry_override)
    if namespace_name and toolset_name and tool_name:
        tool = resolved_registry.get_tool(namespace_name, toolset_name, tool_name)
        if tool is None:
            return f"Unknown tool: {namespace_name}.{toolset_name}.{tool_name}"
        return tool.man()
    if namespace_name and toolset_name:
        if not _is_local_namespace(namespace_name, resolved_registry):
            return f"Unknown toolset: {namespace_name}.{toolset_name}"
        toolset = resolved_registry.get_toolset(namespace_name, toolset_name)
        if toolset is None:
            return f"Unknown toolset: {namespace_name}.{toolset_name}"
        return toolset.man()
    if namespace_name:
        if not _is_local_namespace(namespace_name, resolved_registry):
            return f"Unknown namespace: {namespace_name}"
        namespace = resolved_registry.get_namespace(namespace_name)
        if namespace is None:
            return f"Unknown namespace: {namespace_name}"
        return namespace.man(registry=resolved_registry)
    return "\n\n".join(
        resolved_registry.get_namespace(ns).man(registry=resolved_registry)
        for ns in manual_list_namespaces(registry_override=registry_override)
    )


# ── Internal helpers for combined_docs ────────────────────────────────

def _append_tool_doc(lines: list[str], tool: ToolModel, *, summary: bool = False) -> None:
    if summary:
        desc = (tool.docmodel.description or "").split("\n")[0].strip()
        lines.append(f"- {tool.name}: {desc}" if desc else f"- {tool.name}")
        return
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
    """Generate combined documentation for all registered tools.

    When full=False (default): summary mode — namespace + toolset desc + tool name:one-line.
    When full=True: complete signatures, docstrings, and runtime prompt.
    """
    summary = not full
    resolved_registry = _ensure_registry_loaded(infra, registry_override)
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
                    _append_tool_doc(lines, t, summary=summary)
                if summary:
                    lines.append("")

            ns_tools = list(mtp_ns.tools.values())
            if tool is not None:
                ns_tools = [t for t in ns_tools if _tool_filter_match(tool, t)]
            if ns_tools:
                for tool_item in sorted(ns_tools, key=lambda item: item.name):
                    _append_tool_doc(lines, tool_item, summary=summary)
                if summary:
                    lines.append("")

            if not all_mtp_tools and tool is None:
                lines.append("No builtin tools registered.")
                lines.append("")

    lines.append("# infra")
    lines.append("Registered external tools from infra.yaml.")
    lines.append("")

    entries: list[InfraEntry] = []

    for namespace_model in iter_infra_namespaces(
        resolved_registry,
        infra_types={"python", "cmd", "mcp", "openapi", "grpc"},
    ):
        entry_name = namespace_model.name
        entry_type = namespace_model.infra_type or "unknown"
        desc = namespace_model.docmodel.description
        tools: list[ToolModel | InfraToolDoc] = []

        if entry_type in {"python", "cmd"}:
            tools = _get_infra_tools(entry_name, registry_override=resolved_registry)
        elif entry_type in {"openapi", "grpc"}:
            entry = namespace_model.infra_entry
            if isinstance(entry, OpenApiInfra):
                entry_type = entry.type or _infer_sdk_type(entry)
                desc = f"source: {entry.source}"
                try:
                    tools = _openapi_tool_docs(entry)
                except Exception:
                    tools = []
        elif entry_type == "mcp":
            entry = namespace_model.infra_entry
            if isinstance(entry, McpInfra):
                desc = entry.description or f"transport: {entry.transport}"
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
            if not tools and entry_name != tool:
                continue
        entries.append((entry_name, entry_type, desc, tools))

    if not entries:
        if tool is None:
            lines.append("No infra tools registered. Run `mtp add ...` first.")
        else:
            lines.append(f"No infra tools matched: {tool}")
        return "\n".join(lines).strip()

    for name, entry_type, desc, tools in sorted(entries, key=lambda item: item[0]):
        lines.append(f"## {name}")
        if not summary:
            lines.append(f"type: {entry_type}")
            lines.append(f"import: from mtp.tools import {name}")
        if desc:
            lines.append(desc)
        lines.append("")
        if not tools:
            lines.append("No tools discovered.")
            lines.append("")
            continue

        if summary:
            # Summary mode: just tool name + first line of description
            for tool_item in sorted(tools, key=lambda item: item.name):
                first_line = (tool_item.description or "").split("\n")[0].strip()
                lines.append(f"- {tool_item.name}: {first_line}" if first_line else f"- {tool_item.name}")
            lines.append("")
        elif any(tool_item.toolset for tool_item in tools):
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

def mcp_list_namespaces(
    infra: InfraManager | None = None,
    registry_override: Registry | None = None,
) -> list[str]:
    resolved = _ensure_registry_loaded(infra, registry_override)
    return sorted(
        namespace.name
        for namespace in iter_infra_namespaces(resolved, infra_types={"mcp"})
    )


def mcp_list_toolsets(
    namespace_name: str,
    infra: InfraManager | None = None,
    registry_override: Registry | None = None,
) -> list[str]:
    resolved = _ensure_registry_loaded(infra, registry_override)
    if _infra_namespace(namespace_name, registry_override=resolved, infra_types={"mcp"}) is None:
        return []
    return [namespace_name]


def mcp_list_tools(
    namespace_name: str,
    toolset_name: str | None = None,
    infra: InfraManager | None = None,
    registry_override: Registry | None = None,
) -> list[str]:
    resolved = _ensure_registry_loaded(infra, registry_override)
    namespace = _infra_namespace(namespace_name, registry_override=resolved, infra_types={"mcp"})
    entry = namespace.infra_entry if namespace is not None else None
    if not isinstance(entry, McpInfra):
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
    registry_override: Registry | None = None,
) -> str:
    resolved = _ensure_registry_loaded(infra, registry_override)
    if tool is None and toolset is not None:
        tool = toolset
        toolset = None
    entries = [
        namespace_model.infra_entry
        for namespace_model in iter_infra_namespaces(resolved, infra_types={"mcp"})
        if isinstance(namespace_model.infra_entry, McpInfra)
    ]
    if namespace:
        namespace_model = _infra_namespace(namespace, registry_override=resolved, infra_types={"mcp"})
        entry = namespace_model.infra_entry if namespace_model is not None else None
        if not isinstance(entry, McpInfra):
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


def openapi_list_namespaces(
    infra: InfraManager | None = None,
    registry_override: Registry | None = None,
) -> list[str]:
    resolved = _ensure_registry_loaded(infra, registry_override)
    names: list[str] = []
    for namespace in iter_infra_namespaces(resolved, infra_types={"openapi", "grpc"}):
        entry = namespace.infra_entry
        if not isinstance(entry, OpenApiInfra):
            continue
        if (entry.type or _infer_sdk_type(entry)) != "openapi":
            continue
        names.append(namespace.name)
    return sorted(set(names))


def openapi_list_toolsets(
    namespace_name: str,
    infra: InfraManager | None = None,
    registry_override: Registry | None = None,
) -> list[str]:
    resolved = _ensure_registry_loaded(infra, registry_override)
    namespace = _infra_namespace(namespace_name, registry_override=resolved, infra_types={"openapi", "grpc"})
    entry = namespace.infra_entry if namespace is not None else None
    if not isinstance(entry, OpenApiInfra):
        return []
    if (entry.type or _infer_sdk_type(entry)) != "openapi":
        return []
    spec = _load_openapi_spec(entry.source)
    tag_descriptions = _openapi_tag_descriptions(spec)
    operations = _iter_openapi_operations(spec)
    tags = [tag for tag in tag_descriptions.keys()]
    tags.extend({tag for op in operations for tag in op["tags"] if tag not in tag_descriptions})
    if not tags and operations:
        return ["default"]
    return sorted(set(tags))


def openapi_list_tools(
    namespace_name: str,
    toolset_name: str,
    infra: InfraManager | None = None,
    registry_override: Registry | None = None,
) -> list[str]:
    resolved = _ensure_registry_loaded(infra, registry_override)
    namespace = _infra_namespace(namespace_name, registry_override=resolved, infra_types={"openapi", "grpc"})
    entry = namespace.infra_entry if namespace is not None else None
    if not isinstance(entry, OpenApiInfra):
        return []
    if (entry.type or _infer_sdk_type(entry)) != "openapi":
        return []
    return sorted(
        {
            tool_doc.name
            for tool_doc in _openapi_tool_docs(entry)
            if tool_doc.toolset == toolset_name
        }
    )


def openapi_docs(
    namespace: str | None = None,
    toolset: str | None = None,
    tool: str | None = None,
    infra: InfraManager | None = None,
    registry_override: Registry | None = None,
) -> str:
    resolved = _ensure_registry_loaded(infra, registry_override)
    sections: list[str] = []
    namespaces = [namespace] if namespace else openapi_list_namespaces(infra=infra, registry_override=resolved)
    for ns in namespaces:
        namespace_model = _infra_namespace(ns, registry_override=resolved, infra_types={"openapi", "grpc"})
        entry = namespace_model.infra_entry if namespace_model is not None else None
        if not isinstance(entry, OpenApiInfra):
            continue
        spec = _load_openapi_spec(entry.source)
        info = spec.get("info") or {}
        ns_desc = info.get("description") or info.get("title") or ""
        sections.append(f"# {ns}")
        if ns_desc:
            sections.append(ns_desc)
        else:
            sections.append(f"source: {entry.source}")
        sections.append("")

        if (entry.type or _infer_sdk_type(entry)) != "openapi":
            sections.append("No tools discovered.")
            sections.append("")
            continue

        tag_descriptions = _openapi_tag_descriptions(spec)
        operations = _iter_openapi_operations(spec)
        toolsets = openapi_list_toolsets(ns, infra=infra, registry_override=resolved)
        for ts_name in toolsets:
            if toolset and ts_name != toolset:
                continue
            sections.append(f"## {ts_name}")
            ts_desc = tag_descriptions.get(ts_name, "")
            if ts_desc:
                sections.append(ts_desc)
                sections.append("")
            for op in operations:
                if ts_name not in op["tags"]:
                    continue
                if tool and op["name"] != tool:
                    continue
                sections.append(f"### {op['name']}")
                sections.append(_md_code(f"def {op['name']}({', '.join(op['params'])})"))
                description_parts = [f"{op['method'].upper()} {op['path']}"]
                if op["summary"]:
                    description_parts.append(op["summary"])
                if op["description"]:
                    description_parts.append(op["description"])
                description = "\n\n".join(description_parts)
                if description:
                    sections.append(description)
                sections.append("")
            sections.append("")
    return "\n".join(s for s in sections if s is not None)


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
        return gen.list_namespaces(infra=infra, registry_override=registry_override)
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
        return gen.list_toolsets(namespace, infra=infra, registry_override=registry_override)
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
        return gen.list_tools(namespace, toolset, infra=infra, registry_override=registry_override)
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
        return gen.docs(namespace=namespace, toolset=toolset, tool=tool, infra=infra, registry_override=registry_override)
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
