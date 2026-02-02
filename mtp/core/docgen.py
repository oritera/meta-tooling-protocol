"""Unified doc generation for OpenAPI, MCP, and manual doc registries."""

from __future__ import annotations

import inspect
import json
import re
import sys
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse
from urllib.request import url2pathname

import httpx
import yaml
from pydantic import BaseModel, ConfigDict, Field

from .registry import InfraManager, OpenApiInfra, load_infra
from .python_tools import load_tools, name_module
from .mcp_client import list_tools_sync

__all__ = [
    "DocModel",
    "ToolModel",
    "ToolsetModel",
    "NamespaceModel",
    "Registry",
    "registry",
    "RegisteredTool",
    "render_sections",
    "help_doc",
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
]



def _md_section(level: int, title: str, *content: str) -> str:
    lines = [f"{'#' * level} {title}", ""]
    lines.extend(content)
    return "\n".join(lines)


def _md_code(code: str, lang: str = "python") -> str:
    return f"```{lang}\n{code}\n```"


def render_sections(sections: list[tuple[str, str]]) -> str:
    rendered: list[str] = []
    for title, content in sections:
        if not content:
            continue
        rendered.append(_md_section(1, title, content))
    return "\n\n".join(rendered)


class DocModel(BaseModel):
    description: str = ""
    signature: str = ""

    def get_short_description(self) -> str:
        return self.description.split("\n\n####")[0].strip()

    @classmethod
    def from_docstring(cls, docstring: str, fallback: str = "") -> "DocModel":
        from docstring_parser import parse

        if not docstring:
            return cls(description=fallback)

        parsed = parse(docstring)
        parts = [p for p in [parsed.short_description, parsed.long_description] if p]
        return cls(description="\n\n".join(parts) or fallback)

    @classmethod
    def from_function(cls, func: Callable[..., Any]) -> "DocModel":
        from docstring_parser import parse

        if not func.__doc__:
            return cls(description=func.__name__, signature=f"def {func.__name__}{inspect.signature(func)}")

        parsed = parse(func.__doc__)
        parts = [p for p in [parsed.short_description, parsed.long_description] if p]

        for meta in parsed.meta:
            if type(meta).__name__ == "DocstringExample" and meta.description:
                parts.append(f"#### Example\n\n{meta.description}")

        description = "\n\n".join(parts) if parts else func.__name__
        signature = f"def {func.__name__}{inspect.signature(func)}"
        return cls(description=description, signature=signature)

    def _split_sections(self) -> tuple[str, list[tuple[str, str]]]:
        description = self.description or ""
        if "\n\n#### " not in description:
            return description.strip(), []
        parts = description.split("\n\n#### ")
        short_desc = parts[0].strip()
        sections: list[tuple[str, str]] = []
        for section in parts[1:]:
            title, _, body = section.partition("\n\n")
            title = title.strip() or "Details"
            sections.append((title, body.strip()))
        return short_desc, sections

    def man(self, tool_name: str = "") -> str:
        short_desc, sections = self._split_sections()

        parts = []
        if tool_name:
            parts.append(_md_section(1, tool_name, short_desc))
        else:
            parts.append(short_desc)

        if self.signature:
            parts.append(_md_section(2, "Signature", _md_code(self.signature)))

        for title, content in sections:
            if not content:
                continue
            parts.append(_md_section(2, title, content))

        return "\n\n".join(parts)


class ToolModel(BaseModel):
    name: str
    func: Any = Field(exclude=True)
    docmodel: DocModel = Field(default_factory=DocModel)

    def man(self) -> str:
        return self.docmodel.man(self.name)


class ToolsetModel(BaseModel):
    name: str
    obj: type | None = Field(default=None, exclude=True)
    tools: dict[str, ToolModel] = Field(default_factory=dict)
    docmodel: DocModel = Field(default_factory=DocModel)

    def man(self) -> str:
        sections = [_md_section(1, self.name, self.docmodel.description), _md_section(2, "tool")]
        for tool in self.tools.values():
            content = [tool.docmodel.get_short_description()]
            if tool.docmodel.signature:
                content.extend(["", _md_code(tool.docmodel.signature)])
            sections.append(_md_section(3, tool.name, *content))
        return "\n\n".join(sections)


class NamespaceModel(BaseModel):
    name: str
    obj: Any = Field(default=None, exclude=True)
    toolsets: dict[str, ToolsetModel] = Field(default_factory=dict)
    tools: dict[str, ToolModel] = Field(default_factory=dict)
    docmodel: DocModel = Field(default_factory=DocModel)

    def man(self) -> str:
        sections = [_md_section(1, self.name, self.docmodel.description)]

        sub_namespaces = [
            n
            for n in registry.list_namespaces()
            if n.startswith(f"{self.name}.") and n.count(".") == self.name.count(".") + 1
        ]
        if sub_namespaces:
            sections.append(_md_section(2, "namespace"))
            for sub_ns in sub_namespaces:
                ns_model = registry.get_namespace(sub_ns)
                sections.append(_md_section(3, sub_ns.split(".")[-1], ns_model.docmodel.description))

        if self.toolsets:
            sections.append(_md_section(2, "toolset"))
            for ts in self.toolsets.values():
                sections.append(_md_section(3, ts.name, ts.docmodel.description))

        if self.tools:
            sections.append(_md_section(2, "tool"))
            for t in self.tools.values():
                content = [t.docmodel.description]
                if t.docmodel.signature:
                    content.extend(["", _md_code(t.docmodel.signature)])
                sections.append(_md_section(3, t.name, *content))

        return "\n\n".join(sections)


class Registry:
    def __init__(self) -> None:
        self._namespaces: dict[str, NamespaceModel] = {}

    def register_namespace(self, name: str, obj: Any) -> None:
        if name in self._namespaces:
            return
        docmodel = DocModel.from_docstring(obj.__doc__ if obj else "", name)
        self._namespaces[name] = NamespaceModel(name=name, obj=obj, docmodel=docmodel)

    def register_toolset(self, namespace_name: str, name: str, obj: type) -> None:
        self.register_namespace(namespace_name, None)
        if name in self._namespaces[namespace_name].toolsets:
            return
        docmodel = DocModel.from_docstring(obj.__doc__ if obj else "", name)
        self._namespaces[namespace_name].toolsets[name] = ToolsetModel(
            name=name, obj=obj, docmodel=docmodel
        )

    def register_tool(self, namespace_name: str, toolset_name: str, name: str, func: Any) -> None:
        self.register_namespace(namespace_name, None)
        if toolset_name not in self._namespaces[namespace_name].toolsets:
            self.register_toolset(namespace_name, toolset_name, None)
        docmodel = getattr(func, "__docmodel__", DocModel(description=name))
        self._namespaces[namespace_name].toolsets[toolset_name].tools[name] = ToolModel(
            name=name, func=func, docmodel=docmodel
        )

    def register_namespace_tool(self, namespace_name: str, name: str, func: Any) -> None:
        self.register_namespace(namespace_name, None)
        docmodel = getattr(func, "__docmodel__", DocModel(description=name))
        self._namespaces[namespace_name].tools[name] = ToolModel(name=name, func=func, docmodel=docmodel)

    def get_namespace(self, name: str) -> NamespaceModel | None:
        return self._namespaces.get(name)

    def get_toolset(self, namespace_name: str, toolset_name: str) -> ToolsetModel | None:
        ns = self._namespaces.get(namespace_name)
        return ns.toolsets.get(toolset_name) if ns else None

    def get_tool(self, namespace_name: str, toolset_name: str, tool_name: str) -> ToolModel | None:
        ts = self.get_toolset(namespace_name, toolset_name)
        return ts.tools.get(tool_name) if ts else None

    def list_namespaces(self) -> list[str]:
        return list(self._namespaces.keys())

    def list_toolsets(self, namespace_name: str) -> list[str]:
        return list(self._namespaces[namespace_name].toolsets.keys())

    def list_tools(self, namespace_name: str, toolset_name: str) -> list[str]:
        return list(self._namespaces[namespace_name].toolsets[toolset_name].tools.keys())


registry = Registry()


def _is_manual_namespace(name: str) -> bool:
    return registry.get_namespace(name) is not None


def _is_mcp_namespace(name: str, infra: InfraManager | None = None) -> bool:
    infra = infra or load_infra()
    return name in mcp_list_namespaces(infra)


def _load_infra(infra: InfraManager | None = None) -> None:
    load_tools(infra)
    from .infra import cmd as cmd_infra

    cmd_infra.load_cmds(infra)


def _all_namespaces(infra: InfraManager | None = None) -> list[str]:
    infra = infra or load_infra()
    _load_infra(infra)
    manual_namespaces = registry.list_namespaces()
    infra_namespaces = openapi_list_namespaces(infra)
    mcp_namespaces = mcp_list_namespaces(infra)
    return sorted(set(manual_namespaces + infra_namespaces + mcp_namespaces))


def _split_doc_path(
    path: str,
    infra: InfraManager | None = None,
) -> tuple[str | None, str | None, str | None]:
    parts = [part for part in path.split(".") if part]
    if not parts:
        return None, None, None
    namespaces = _all_namespaces(infra=infra)
    for idx in range(len(parts), 0, -1):
        candidate = ".".join(parts[:idx])
        if candidate in namespaces:
            remainder = parts[idx:]
            toolset = remainder[0] if len(remainder) > 0 else None
            tool = remainder[1] if len(remainder) > 1 else None
            return candidate, toolset, tool
    namespace = parts[0]
    toolset = parts[1] if len(parts) > 1 else None
    tool = parts[2] if len(parts) > 2 else None
    return namespace, toolset, tool


def help_doc(
    namespace: str | None = None,
    toolset: str | None = None,
    tool: str | None = None,
    infra: InfraManager | None = None,
) -> str:
    infra = infra or load_infra()
    _load_infra(infra)
    if toolset is None and tool is None and isinstance(namespace, str) and "." in namespace:
        namespace, toolset, tool = _split_doc_path(namespace, infra=infra)
    if namespace is None:
        if tool is None and toolset is not None:
            tool = toolset
            toolset = None
        return combined_docs(infra, tool=tool)
    if _is_manual_namespace(namespace):
        return manual_docs(namespace, toolset, tool)
    if _is_mcp_namespace(namespace, infra):
        return mcp_docs(namespace, toolset, tool, infra=infra)
    if namespace not in openapi_list_namespaces(infra):
        return f"Unknown namespace: {namespace}"
    return openapi_docs(namespace, toolset, tool, infra=infra)


def gendoc(infra: InfraManager | None = None) -> str:
    infra = infra or load_infra()
    return docs(generator="openapi", infra=infra)


def register_namespace(name: str, obj: Any = None) -> None:
    """Register a namespace without using decorators.
    
    Args:
        name: Namespace name
        obj: Optional namespace object (module or class)
    """
    registry.register_namespace(name, obj)


def register_toolset(namespace_name: str, name: str, obj: type | None = None) -> None:
    """Register a toolset without using decorators.
    
    Args:
        namespace_name: Parent namespace name
        name: Toolset name
        obj: Optional toolset class
    """
    registry.register_toolset(namespace_name, name, obj)


def register_tool(
    namespace_name: str, toolset_name: str, name: str, func: Callable[..., Any]
) -> None:
    """Register a tool without using decorators.
    
    Args:
        namespace_name: Parent namespace name
        toolset_name: Parent toolset name
        name: Tool name
        func: Tool function
    """
    registry.register_tool(namespace_name, toolset_name, name, func)


def register_namespace_tool(namespace_name: str, name: str, func: Callable[..., Any]) -> None:
    """Register a tool at namespace level without using decorators.
    
    Args:
        namespace_name: Parent namespace name
        name: Tool name
        func: Tool function
    """
    registry.register_namespace_tool(namespace_name, name, func)


class RegisteredTool(BaseModel):
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    namespace: str
    toolset: str | None
    name: str
    func: Any
    docmodel: DocModel
    toolset_obj: type | None = None


class InfraToolDoc(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    description: str | None = None
    signature: str | None = None
    toolset: str | None = None


InfraEntry = tuple[str, str, str | None, list[InfraToolDoc]]


def iter_registered_tools(infra: InfraManager | None = None):
    infra = infra or load_infra()
    _load_infra(infra)
    for ns_name in registry.list_namespaces():
        ns = registry.get_namespace(ns_name)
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



def namespace(name: str | None = None):
    import inspect as _inspect
    import sys as _sys

    frame = _inspect.currentframe().f_back
    caller_module = frame.f_globals["__name__"]
    name = name or caller_module.split(".")[-1]

    parent_ns = None
    if "." in caller_module:
        parent_module = _sys.modules.get(caller_module.rsplit(".", 1)[0])
        if parent_module:
            parent_ns = getattr(parent_module, "__namespace__", None)

    full_name = f"{parent_ns}.{name}" if parent_ns else name
    current_module = _sys.modules[caller_module]
    current_module.__namespace__ = full_name
    registry.register_namespace(full_name, current_module)
    current_module.man = lambda: registry.get_namespace(full_name).man()

    return full_name


def tool(name: str | None = None, desc: str | None = None):
    from functools import wraps
    from typing import cast

    class _ToolDescriptor:
        def __init__(self, func: Callable[..., Any]) -> None:
            self._func = func
            self.__name__ = func.__name__
            self.__qualname__ = func.__qualname__
            self.__doc__ = func.__doc__
            self.__tool_name__ = getattr(func, "__tool_name__", func.__name__)
            self.__is_tool__ = getattr(func, "__is_tool__", True)
            self.__docmodel__ = getattr(func, "__docmodel__", None)
            self.man = getattr(func, "man", None)

        def __call__(self, *a, **k):
            return self._func(*a, **k)

        def __get__(self, instance, owner):
            return self._func.__get__(instance, owner)

        def __set_name__(self, owner, name: str) -> None:
            if "<locals>" in self.__qualname__:
                return
            import sys as _sys

            module = _sys.modules[owner.__module__]
            namespace_name = getattr(module, "__namespace__", None)
            if not namespace_name:
                namespace_name = module.__name__
                module.__namespace__ = namespace_name
                registry.register_namespace(namespace_name, module)
                module.man = lambda: registry.get_namespace(namespace_name).man()

            toolset_name = getattr(owner, "__toolset_name__", None) or owner.__name__
            owner.__toolset_name__ = toolset_name
            if not getattr(owner, "__namespace__", None):
                owner.__namespace__ = namespace_name
            tools = getattr(owner, "__tools__", None)
            if tools is None:
                tools = []
                owner.__tools__ = tools
            if name not in tools:
                tools.append(name)
            if not getattr(owner, "__docmodel__", None):
                owner.__docmodel__ = DocModel.from_docstring(owner.__doc__ or "", toolset_name)

            registry.register_toolset(namespace_name, toolset_name, owner)
            tool_name = getattr(self._func, "__tool_name__", name)
            registry.register_tool(namespace_name, toolset_name, tool_name, self._func)
            owner.man = classmethod(lambda c: registry.get_toolset(namespace_name, toolset_name).man())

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
        wrapped.__docmodel__ = doc_model
        wrapped.__doc__ = doc_model.man(tool_name)
        wrapped.man = lambda: doc_model.man(tool_name)

        qualname = func.__qualname__
        if "." not in qualname or "<locals>" in qualname:
            import sys as _sys

            module = _sys.modules[func.__module__]
            namespace_name = getattr(module, "__namespace__", None)
            if not namespace_name:
                namespace_name = module.__name__
                module.__namespace__ = namespace_name
                registry.register_namespace(namespace_name, module)
                module.man = lambda: registry.get_namespace(namespace_name).man()
            namespace_name = cast(str, namespace_name)
            registry.register_namespace_tool(namespace_name, tool_name, wrapped)
            return wrapped
        return _ToolDescriptor(wrapped)

    if callable(name) and desc is None and not isinstance(name, str):
        func = name
        name = None
        return wrap(func)

    return wrap


def toolset(name: str | None = None):
    def wrap(cls: type) -> type:
        tools = [n for n in dir(cls) if not n.startswith("_") and getattr(getattr(cls, n), "__is_tool__", False)]
        toolset_name = name or cls.__name__
        import sys as _sys
        from typing import cast

        module = _sys.modules[cls.__module__]
        ns = getattr(module, "__namespace__", None)
        if not ns:
            ns = module.__name__
            module.__namespace__ = ns
            registry.register_namespace(ns, module)
            module.man = lambda: registry.get_namespace(ns).man()
        ns = cast(str, ns)

        cls.__toolset_name__ = toolset_name
        cls.__namespace__ = ns
        cls.__tools__ = tools
        cls.__docmodel__ = DocModel.from_docstring(cls.__doc__ or "", toolset_name)

        registry.register_toolset(ns, toolset_name, cls)
        for t in tools:
            registry.register_tool(ns, toolset_name, getattr(cls, t).__tool_name__, getattr(cls, t))

        cls.man = classmethod(lambda c: registry.get_toolset(ns, toolset_name).man())
        return cls

    return wrap


def manual_list_namespaces() -> list[str]:
    _load_infra()
    return registry.list_namespaces()


def manual_list_toolsets(namespace_name: str) -> list[str]:
    _load_infra()
    return registry.list_toolsets(namespace_name)


def manual_list_tools(namespace_name: str, toolset_name: str) -> list[str]:
    _load_infra()
    return registry.list_tools(namespace_name, toolset_name)


def manual_docs(
    namespace_name: str | None = None,
    toolset_name: str | None = None,
    tool_name: str | None = None,
) -> str:
    _load_infra()
    if namespace_name and toolset_name and tool_name:
        tool = registry.get_tool(namespace_name, toolset_name, tool_name)
        if tool is None:
            return f"Unknown tool: {namespace_name}.{toolset_name}.{tool_name}"
        return tool.man()
    if namespace_name and toolset_name:
        toolset = registry.get_toolset(namespace_name, toolset_name)
        if toolset is None:
            return f"Unknown toolset: {namespace_name}.{toolset_name}"
        return toolset.man()
    if namespace_name:
        namespace = registry.get_namespace(namespace_name)
        if namespace is None:
            return f"Unknown namespace: {namespace_name}"
        return namespace.man()
    return "\n\n".join(registry.get_namespace(ns).man() for ns in registry.list_namespaces())


def _infer_sdk_type(entry: Any) -> str:
    source = entry.source or ""
    return "grpc" if source.lower().endswith(".proto") else "openapi"


def _append_tool_doc(lines: list[str], tool: ToolModel) -> None:
    lines.append(f"### {tool.name}")
    if tool.docmodel.description:
        lines.append(tool.docmodel.description)
    if tool.docmodel.signature:
        lines.append(_md_code(tool.docmodel.signature))
    lines.append("")


def _append_toolset_docs(lines: list[str], toolset: ToolsetModel) -> None:
    lines.append(f"## {toolset.name}")
    if toolset.docmodel.description:
        lines.append(toolset.docmodel.description)
    lines.append("")
    for tool in sorted(toolset.tools.values(), key=lambda item: item.name):
        _append_tool_doc(lines, tool)


def _tool_filter_match(tool_filter: str, tool: Any) -> bool:
    name = getattr(tool, "name", None)
    toolset = getattr(tool, "toolset", None)
    if name == tool_filter:
        return True
    if toolset and name and tool_filter in {toolset, f"{toolset}.{name}"}:
        return True
    if isinstance(name, str) and "." in name and name.split(".")[-1] == tool_filter:
        return True
    return False


def combined_docs(infra: InfraManager | None = None, tool: str | None = None) -> str:
    infra = infra or load_infra()
    _load_infra(infra)
    lines: list[str] = []

    mtp_ns = registry.get_namespace("mtp")
    if mtp_ns:
        runtime_toolset = mtp_ns.toolsets.get("runtime")
        builtin_tools: list[ToolModel] = []
        if runtime_toolset:
            builtin_tools.extend(runtime_toolset.tools.values())
        builtin_tools.extend(mtp_ns.tools.values())
        if tool is not None:
            builtin_tools = [t for t in builtin_tools if _tool_filter_match(tool, t)]

        if tool is None or builtin_tools:
            lines.append("# mtp")
            if mtp_ns.docmodel.description:
                lines.append(mtp_ns.docmodel.description)
            lines.append("")

            if runtime_toolset:
                lines.append("## runtime")
                if runtime_toolset.docmodel.description:
                    lines.append(runtime_toolset.docmodel.description)
                lines.append("")

            lines.append("## builtin")
            lines.append("")
            if builtin_tools:
                for tool_item in sorted(builtin_tools, key=lambda item: item.name):
                    _append_tool_doc(lines, tool_item)
            elif tool is None:
                lines.append("No builtin tools registered.")
                lines.append("")

    lines.append("# infra")
    lines.append("Registered external tools from infra.yaml.")
    lines.append("")

    entries: list[InfraEntry] = []

    for entry in infra.sdks:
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

    for entry in infra.mcps:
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
        tools: list[InfraToolDoc] = []
        module_name = entry.module or name_module(entry.name)
        module = sys.modules.get(module_name)
        ns_name = getattr(module, "__namespace__", module_name) if module else module_name
        ns_model = registry.get_namespace(ns_name)
        if ns_model:
            for toolset in sorted(ns_model.toolsets.values(), key=lambda item: item.name):
                for tool in sorted(toolset.tools.values(), key=lambda item: item.name):
                    tools.append(
                        InfraToolDoc(
                            name=tool.name,
                            toolset=toolset.name,
                            description=tool.docmodel.description,
                            signature=tool.docmodel.signature,
                        )
                    )
            for tool in sorted(ns_model.tools.values(), key=lambda item: item.name):
                tools.append(
                    InfraToolDoc(
                        name=tool.name,
                        toolset=entry.name,
                        description=tool.docmodel.description,
                        signature=tool.docmodel.signature,
                    )
                )
        if tool is not None:
            tools = [t for t in tools if _tool_filter_match(tool, t)]
            if not tools and entry.name != tool:
                continue
        entries.append((entry.name, "python", desc, tools))

    cmd_groups: dict[str, list[InfraToolDoc]] = {}
    for entry in infra.cmd_entries():
        namespace = entry.namespace or entry.name
        toolset = entry.toolset or namespace
        tool_name = entry.name
        tools = cmd_groups.setdefault(namespace, [])
        tools.append(InfraToolDoc(name=tool_name, toolset=toolset, description=entry.description))
    for namespace, tools in cmd_groups.items():
        if tool is not None and namespace != tool:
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
        lines.append(f"import: from mtp import {name}")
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


def _first_line(doc: str | None) -> str:
    if not doc:
        return ""
    return doc.strip().splitlines()[0]


_OPENAPI_HTTP_METHODS = ("get", "post", "put", "delete", "patch", "options", "head", "trace")
_OPENAPI_SPEC_CACHE: dict[str, dict[str, Any]] = {}


def _parse_openapi_text(raw: str, suffix: str | None = None) -> dict[str, Any]:
    text = raw.strip()
    if suffix and suffix.lower() == ".json":
        data = json.loads(text) if text else {}
    elif text.startswith("{") or text.startswith("["):
        data = json.loads(text)
    else:
        data = yaml.safe_load(text) or {}
    if not isinstance(data, dict):
        raise ValueError("OpenAPI spec must be a JSON/YAML object")
    return data


def _find_openapi_spec_file(spec_root: Path) -> Path:
    candidates = [
        spec_root / "openapi.yaml",
        spec_root / "openapi.yml",
        spec_root / "openapi.json",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    matches: list[Path] = []
    for pattern in ("*.yaml", "*.yml", "*.json"):
        matches.extend(spec_root.glob(pattern))
    if len(matches) == 1:
        return matches[0]
    raise ValueError(f"OpenAPI spec must be a file (found directory: {spec_root})")


def _load_openapi_spec(source: str) -> dict[str, Any]:
    if source in _OPENAPI_SPEC_CACHE:
        return _OPENAPI_SPEC_CACHE[source]
    parsed = urlparse(source)
    scheme = parsed.scheme.lower()
    if scheme in {"http", "https"}:
        response = httpx.get(source, timeout=60)
        response.raise_for_status()
        suffix = Path(parsed.path).suffix.lower()
        spec = _parse_openapi_text(response.text, suffix=suffix)
    elif scheme == "file":
        if parsed.netloc not in {"", "."}:
            raise ValueError("file URL must be local (file://...)")
        local_raw = parsed.path
        if parsed.netloc == ".":
            local_raw = local_raw.lstrip("/")
        elif len(local_raw) >= 3 and local_raw[2] == ":":
            local_raw = local_raw.lstrip("/")
        local_path = Path(url2pathname(local_raw))
        spec_path = _find_openapi_spec_file(local_path) if local_path.is_dir() else local_path
        spec = _parse_openapi_text(spec_path.read_text(encoding="utf-8"), suffix=spec_path.suffix)
    elif not scheme:
        local_path = Path(source)
        spec_path = _find_openapi_spec_file(local_path) if local_path.is_dir() else local_path
        spec = _parse_openapi_text(spec_path.read_text(encoding="utf-8"), suffix=spec_path.suffix)
    else:
        raise ValueError("source must be a URL (http/https) or file URL (file://...)")

    _OPENAPI_SPEC_CACHE[source] = spec
    return spec


def _openapi_tag_descriptions(spec: dict[str, Any]) -> dict[str, str]:
    tags = spec.get("tags") or []
    descriptions: dict[str, str] = {}
    for tag in tags:
        if not isinstance(tag, dict):
            continue
        name = tag.get("name")
        desc = tag.get("description")
        if isinstance(name, str) and isinstance(desc, str) and desc:
            descriptions[name] = desc
    return descriptions


def _safe_identifier(value: str) -> str:
    normalized = re.sub(r"[^0-9A-Za-z_]+", "_", value).strip("_")
    if not normalized:
        return "operation"
    if normalized[0].isdigit():
        normalized = f"op_{normalized}"
    return normalized.lower()


def _operation_fallback_name(method: str, path: str) -> str:
    cleaned = path.replace("{", "").replace("}", "")
    return _safe_identifier(f"{method}_{cleaned}")


def _collect_param_names(param_defs: list[dict[str, Any]] | None) -> list[str]:
    names: list[str] = []
    for param in param_defs or []:
        if not isinstance(param, dict):
            continue
        name = param.get("name")
        if isinstance(name, str) and name:
            names.append(name)
    return names


def _iter_openapi_operations(spec: dict[str, Any]) -> list[dict[str, Any]]:
    operations: list[dict[str, Any]] = []
    paths = spec.get("paths") or {}
    if not isinstance(paths, dict):
        return operations
    for path, item in paths.items():
        if not isinstance(item, dict):
            continue
        path_params = _collect_param_names(item.get("parameters"))
        for method in _OPENAPI_HTTP_METHODS:
            operation = item.get(method)
            if not isinstance(operation, dict):
                continue
            tags = operation.get("tags") or ["default"]
            if not isinstance(tags, list) or not tags:
                tags = ["default"]
            op_id = operation.get("operationId")
            name = op_id if isinstance(op_id, str) and op_id else _operation_fallback_name(method, path)
            op_params = path_params + _collect_param_names(operation.get("parameters"))
            if operation.get("requestBody"):
                op_params.append("body")
            operations.append(
                {
                    "name": _safe_identifier(name),
                    "method": method,
                    "path": path,
                    "tags": [t for t in tags if isinstance(t, str) and t] or ["default"],
                    "summary": operation.get("summary") or "",
                    "description": operation.get("description") or "",
                    "params": op_params,
                }
            )
    return operations


def _operation_signature(name: str, params: list[str]) -> str:
    safe_params = [_safe_identifier(p) for p in params]
    args = ", ".join([p for p in safe_params if p])
    return f"def {name}({args})"


def _openapi_tool_docs(entry: OpenApiInfra) -> list[InfraToolDoc]:
    if (entry.type or _infer_sdk_type(entry)) != "openapi":
        return []
    spec = _load_openapi_spec(entry.source)
    operations = _iter_openapi_operations(spec)
    tools: list[InfraToolDoc] = []
    for op in operations:
        description_parts = [f"{op['method'].upper()} {op['path']}"]
        if op["summary"]:
            description_parts.append(op["summary"])
        if op["description"]:
            description_parts.append(op["description"])
        description = "\n\n".join(description_parts)
        signature = _operation_signature(op["name"], op["params"])
        for tag in op["tags"]:
            tools.append(
                InfraToolDoc(
                    name=op["name"],
                    toolset=tag,
                    description=description,
                    signature=signature,
                )
            )
    return tools


def openapi_list_namespaces(infra: InfraManager | None = None) -> list[str]:
    infra = infra or load_infra()
    names: set[str] = set()
    for entry in infra.sdks:
        if not entry.name:
            continue
        entry_type = entry.type or _infer_sdk_type(entry)
        if entry_type != "openapi":
            continue
        names.add(entry.name)
    return sorted(names)


def openapi_list_toolsets(namespace_name: str, infra: InfraManager | None = None) -> list[str]:
    entry = (infra or load_infra()).get(namespace_name)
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


def openapi_list_tools(namespace_name: str, toolset_name: str, infra: InfraManager | None = None) -> list[str]:
    entry = (infra or load_infra()).get(namespace_name)
    if not isinstance(entry, OpenApiInfra):
        return []
    if (entry.type or _infer_sdk_type(entry)) != "openapi":
        return []
    spec = _load_openapi_spec(entry.source)
    operations = _iter_openapi_operations(spec)
    tools = [op["name"] for op in operations if toolset_name in op["tags"]]
    return sorted(set(tools))


def openapi_docs(
    namespace: str | None = None,
    toolset: str | None = None,
    tool: str | None = None,
    infra: InfraManager | None = None,
) -> str:
    infra = infra or load_infra()
    sections: list[str] = []
    namespaces = [namespace] if namespace else openapi_list_namespaces(infra)
    for ns in namespaces:
        entry = infra.get(ns)
        if not isinstance(entry, OpenApiInfra):
            continue
        if (entry.type or _infer_sdk_type(entry)) != "openapi":
            continue
        spec = _load_openapi_spec(entry.source)
        info = spec.get("info") or {}
        ns_desc = info.get("description") or info.get("title") or ""
        sections.append(f"# {ns}")
        if ns_desc:
            sections.append(ns_desc)
        sections.append("")

        tag_descriptions = _openapi_tag_descriptions(spec)
        operations = _iter_openapi_operations(spec)
        toolsets = openapi_list_toolsets(ns, infra)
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
                sections.append(_md_code(_operation_signature(op["name"], op["params"])))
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


def list_namespaces(generator: str = "openapi", infra: InfraManager | None = None) -> list[str]:
    gen = get_generator(generator)
    if generator in {"openapi", "mcp"}:
        return gen.list_namespaces(infra=infra)
    return gen.list_namespaces()


def list_toolsets(
    namespace: str, generator: str = "openapi", infra: InfraManager | None = None
) -> list[str]:
    gen = get_generator(generator)
    if generator in {"openapi", "mcp"}:
        return gen.list_toolsets(namespace, infra=infra)
    return gen.list_toolsets(namespace)


def list_tools(
    namespace: str,
    toolset: str,
    generator: str = "openapi",
    infra: InfraManager | None = None,
) -> list[str]:
    gen = get_generator(generator)
    if generator in {"openapi", "mcp"}:
        return gen.list_tools(namespace, toolset, infra=infra)
    return gen.list_tools(namespace, toolset)


def docs(
    namespace: str | None = None,
    toolset: str | None = None,
    tool: str | None = None,
    generator: str = "openapi",
    infra: InfraManager | None = None,
) -> str:
    gen = get_generator(generator)
    if generator in {"openapi", "mcp"}:
        return gen.docs(namespace=namespace, toolset=toolset, tool=tool, infra=infra)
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
