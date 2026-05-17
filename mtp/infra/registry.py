"""Tool hierarchy models and Registry.

This module defines the core tool hierarchy: DocModel, ToolModel, ToolsetModel,
NamespaceModel, and the Registry class.  Infrastructure configuration models
(InfraManager, McpInfra, etc.) live in ``mtp.infra.models``.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable
from functools import wraps

from pydantic import BaseModel, ConfigDict, Field

from mtp.core.markdown import md_section as _md_section, md_code as _md_code
from mtp.infra.models import CmdInfra, McpInfra, OpenApiInfra, PythonInfra
from mtp.runtime.runtime import ToolCallSpec, run_async_tool_call, run_sync_tool_call
from mtp.types import InfraType

__all__ = [
    "DocModel",
    "ToolModel",
    "ToolsetModel",
    "NamespaceModel",
    "iter_infra_namespaces",
    "Registry",
    "registry",
]

ToolCallable = Callable[..., object]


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
    def from_function(cls, func: ToolCallable) -> "DocModel":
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

        parts: list[str] = []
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
    model_config = ConfigDict(arbitrary_types_allowed=True)

    name: str
    namespace: str = ""
    toolset: str = ""
    func: ToolCallable = Field(exclude=True)
    is_async: bool = False
    docmodel: DocModel = Field(default_factory=DocModel)

    @property
    def description(self) -> str:
        return self.docmodel.description

    @property
    def signature(self) -> str:
        return self.docmodel.signature

    def man(self) -> str:
        return self.docmodel.man(self.name)

    @property
    def qualified_name(self) -> str:
        parts = [part for part in (self.namespace, self.toolset, self.name) if part]
        return ".".join(parts)

    def call_spec(self, *, infra_type: InfraType = InfraType.NONE) -> ToolCallSpec:
        return ToolCallSpec(
            namespace=self.namespace,
            toolset=self.toolset,
            tool_name=self.name,
            qualified_name=self.qualified_name,
            infra_type=infra_type,
        )

    def wrap_callable(
        self,
        func: ToolCallable | None = None,
        *,
        infra_type: InfraType = InfraType.NONE,
    ) -> ToolCallable:
        target = func or self.func
        spec = self.call_spec(infra_type=infra_type)

        if self.is_async:
            @wraps(target)
            async def _async_wrapped(*args: object, **kwargs: object) -> object:
                return await run_async_tool_call(
                    spec,
                    target,
                    args,
                    kwargs,
                    is_async=True,
                )

            return _async_wrapped

        @wraps(target)
        def _sync_wrapped(*args: object, **kwargs: object) -> object:
            return run_sync_tool_call(
                spec,
                target,
                args,
                kwargs,
                is_async=False,
            )

        return _sync_wrapped

    async def acall(self, *args: object, **kwargs: object) -> object:
        """Async dispatch with hook-aware wrapping."""
        return await run_async_tool_call(
            self.call_spec(),
            self.func,
            args,
            kwargs,
            is_async=self.is_async,
        )

    def call(self, *args: object, **kwargs: object) -> object:
        """Sync dispatch with hook-aware wrapping."""
        return run_sync_tool_call(
            self.call_spec(),
            self.func,
            args,
            kwargs,
            is_async=self.is_async,
        )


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
    model_config = ConfigDict(arbitrary_types_allowed=True)

    name: str
    obj: object | None = Field(default=None, exclude=True)
    toolsets: dict[str, ToolsetModel] = Field(default_factory=dict)
    tools: dict[str, ToolModel] = Field(default_factory=dict)
    docmodel: DocModel = Field(default_factory=DocModel)
    infra_type: InfraType | None = None
    infra_entry: PythonInfra | CmdInfra | McpInfra | OpenApiInfra | None = Field(default=None, exclude=True)

    def man(self, registry: "Registry | None" = None) -> str:
        from mtp.infra import registry as _default
        reg = registry or _default

        sections = [_md_section(1, self.name, self.docmodel.description)]

        sub_namespaces = [
            n
            for n in reg.list_namespaces()
            if n.startswith(f"{self.name}.") and n.count(".") == self.name.count(".") + 1
        ]
        if sub_namespaces:
            sections.append(_md_section(2, "namespace"))
            for sub_ns in sub_namespaces:
                ns_model = reg.get_namespace(sub_ns)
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


def iter_infra_namespaces(
    registry: "Registry",
    *,
    infra_types: set[str] | None = None,
) -> list[NamespaceModel]:
    namespaces: list[NamespaceModel] = []
    for name in registry.list_namespaces():
        namespace = registry.get_namespace(name)
        if namespace is None or namespace.infra_type is None:
            continue
        if infra_types is not None and namespace.infra_type not in infra_types:
            continue
        namespaces.append(namespace)
    return namespaces


class Registry:
    def __init__(self) -> None:
        self._namespaces: dict[str, NamespaceModel] = {}

    def namespace(self, name: str | None = None):
        import inspect

        frame = inspect.currentframe().f_back
        caller_module = frame.f_globals["__name__"]
        from mtp.core import docgen as _docgen

        return _docgen.namespace(name, _registry=self, _caller_module=caller_module)

    def tool(self, name: str | None = None, desc: str | None = None):
        from mtp.core import docgen as _docgen

        return _docgen.tool(name, desc, _registry=self)

    def toolset(self, name: str | None = None):
        from mtp.core import docgen as _docgen

        return _docgen.toolset(name, _registry=self)

    def register_namespace(self, name: str, obj: object | None) -> None:
        if name in self._namespaces:
            existing = self._namespaces[name]
            if obj is not None and existing.obj is None:
                existing.obj = obj
            docstring = inspect.getdoc(obj) or ""
            if docstring and not existing.docmodel.description:
                existing.docmodel = DocModel.from_docstring(docstring, name)
            return
        docmodel = DocModel.from_docstring(inspect.getdoc(obj) or "", name)
        self._namespaces[name] = NamespaceModel(name=name, obj=obj, docmodel=docmodel)

    def register_toolset(self, namespace_name: str, name: str, obj: type | None) -> None:
        self.register_namespace(namespace_name, None)
        if name in self._namespaces[namespace_name].toolsets:
            existing = self._namespaces[namespace_name].toolsets[name]
            if obj and existing.obj is None:
                existing.obj = obj
            if obj and obj.__doc__ and (
                not existing.docmodel.description or existing.docmodel.description == name
            ):
                existing.docmodel = DocModel.from_docstring(obj.__doc__, name)
            return
        docmodel = DocModel.from_docstring(obj.__doc__ if obj else "", name)
        self._namespaces[namespace_name].toolsets[name] = ToolsetModel(
            name=name, obj=obj, docmodel=docmodel
        )

    def register_tool(self, namespace_name: str, toolset_name: str, name: str, func: ToolCallable) -> None:
        self._register_tool_explicit(namespace_name, toolset_name, name, func)

    def _register_tool_explicit(self, namespace_name: str, toolset_name: str, name: str, func: ToolCallable) -> None:
        from mtp.core.aio import is_async_callable

        self.register_namespace(namespace_name, None)
        if toolset_name not in self._namespaces[namespace_name].toolsets:
            self.register_toolset(namespace_name, toolset_name, None)
        docmodel = getattr(func, "__docmodel__", DocModel(description=name))  # decorator-set attr
        is_async = getattr(func, "__is_async__", is_async_callable(func))
        self._namespaces[namespace_name].toolsets[toolset_name].tools[name] = ToolModel(
            name=name,
            namespace=namespace_name,
            toolset=toolset_name,
            func=func,
            is_async=is_async,
            docmodel=docmodel
        )

    def register_function(
        self,
        func: ToolCallable,
        *,
        name: str | None = None,
        namespace: str | None = None,
        toolset: str | None = None,
        desc: str | None = None,
    ) -> None:
        import sys

        tool_name = name or getattr(func, "__tool_name__", None) or func.__name__  # decorator-set attr
        docmodel = getattr(func, "__docmodel__", None)  # decorator-set attr
        if docmodel is None:
            docmodel = DocModel(description=desc) if desc else DocModel.from_function(func)
            func.__docmodel__ = docmodel

        module = sys.modules.get(func.__module__)
        namespace_name = namespace or (getattr(module, "__namespace__", None) if module else None)  # set by @namespace decorator
        if not namespace_name:
            namespace_name = "mtp"
            if module:
                module.__namespace__ = namespace_name

        if toolset:
            self.register_toolset(namespace_name, toolset, None)
            self._register_tool_explicit(namespace_name, toolset, tool_name, func)
        else:
            self.register_namespace_tool(namespace_name, tool_name, func)

    def register_namespace_tool(self, namespace_name: str, name: str, func: ToolCallable) -> None:
        from mtp.core.aio import is_async_callable

        self.register_namespace(namespace_name, None)
        docmodel = getattr(func, "__docmodel__", DocModel(description=name))  # decorator-set attr
        is_async = getattr(func, "__is_async__", is_async_callable(func))
        self._namespaces[namespace_name].tools[name] = ToolModel(
            name=name,
            namespace=namespace_name,
            toolset="",
            func=func,
            is_async=is_async,
            docmodel=docmodel
        )

    def remove_toolset(self, namespace_name: str, toolset_name: str) -> None:
        ns = self._namespaces.get(namespace_name)
        if not ns:
            return
        ns.toolsets.pop(toolset_name, None)

    def remove_tool(self, namespace_name: str, toolset_name: str, tool_name: str) -> bool:
        """Remove a single tool from a toolset. Returns True if removed."""
        ts = self.get_toolset(namespace_name, toolset_name)
        if ts is None:
            return False
        return ts.tools.pop(tool_name, None) is not None

    def remove_namespace_tool(self, namespace_name: str, tool_name: str) -> bool:
        """Remove a namespace-level tool. Returns True if removed."""
        ns = self._namespaces.get(namespace_name)
        if ns is None:
            return False
        return ns.tools.pop(tool_name, None) is not None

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

    def describe_tools(self) -> list[dict[str, str]]:
        """Return serializable tool metadata from this registry."""
        tools: list[dict[str, str]] = []
        for namespace_name in sorted(self._namespaces):
            namespace = self._namespaces[namespace_name]

            for tool_name in sorted(namespace.tools):
                tool = namespace.tools[tool_name]
                tools.append({
                    "namespace": namespace.name,
                    "namespace_description": namespace.docmodel.description,
                    "toolset": "",
                    "toolset_description": "",
                    "name": tool.name,
                    "qualified_name": tool.qualified_name,
                    "description": tool.description,
                    "signature": tool.signature,
                    "type": namespace.infra_type or "",
                })

            for toolset_name in sorted(namespace.toolsets):
                toolset = namespace.toolsets[toolset_name]
                for tool_name in sorted(toolset.tools):
                    tool = toolset.tools[tool_name]
                    tools.append({
                        "namespace": namespace.name,
                        "namespace_description": namespace.docmodel.description,
                        "toolset": toolset.name,
                        "toolset_description": toolset.docmodel.description,
                        "name": tool.name,
                        "qualified_name": tool.qualified_name,
                        "description": tool.description,
                        "signature": tool.signature,
                        "type": namespace.infra_type or "",
                    })
        return tools

    def register_mcp(self, name: str, entry: McpInfra) -> None:
        """Register an MCP infra entry by name."""
        self._register_infra_namespace(
            name,
            infra_type="mcp",
            entry=entry,
            description=entry.description,
        )

    def register_sdk(self, name: str, entry: OpenApiInfra) -> None:
        """Register an SDK (OpenAPI/gRPC) infra entry by name."""
        self._register_infra_namespace(
            name,
            infra_type=entry.type,
            entry=entry,
            description=f"source: {entry.source}",
        )

    def register_python(self, name: str, entry: PythonInfra) -> None:
        """Register Python infra metadata on an existing namespace."""
        self._register_infra_namespace(
            name,
            infra_type="python",
            entry=entry,
            description=entry.description or f"path: {entry.path}",
        )

    def register_cmd(self, name: str, entry: CmdInfra) -> None:
        """Register command infra metadata on an existing namespace."""
        self._register_infra_namespace(
            name,
            infra_type="cmd",
            entry=entry,
            description=entry.description,
        )

    def _register_infra_namespace(
        self,
        name: str,
        *,
        infra_type: InfraType,
        entry: PythonInfra | CmdInfra | McpInfra | OpenApiInfra,
        description: str | None = None,
    ) -> None:
        self.register_namespace(name, None)
        namespace = self._namespaces[name]
        namespace.infra_type = infra_type
        namespace.infra_entry = entry
        if description:
            namespace.docmodel = DocModel(description=description)

    def filter(
        self,
        namespaces: list[str] | None = None,
        toolsets: list[str] | None = None,
        tools: list[str] | None = None,
    ) -> Registry:
        """Create a filtered copy of this registry.

        Args:
            namespaces: Whitelist of namespace names. None = all.
            toolsets: Whitelist of "namespace.toolset" patterns. None = all.
            tools: Whitelist of "namespace.toolset.tool" or "namespace.tool" patterns. None = all.
        """
        filtered = Registry()
        for ns_name, ns_model in self._namespaces.items():
            if namespaces is not None and ns_name not in namespaces:
                continue
            new_ns = NamespaceModel(
                name=ns_model.name, obj=ns_model.obj,
                docmodel=ns_model.docmodel,
                infra_type=ns_model.infra_type,
                infra_entry=ns_model.infra_entry,
            )
            for ts_name, ts_model in ns_model.toolsets.items():
                ts_key = f"{ns_name}.{ts_name}"
                if toolsets is not None and ts_key not in toolsets:
                    continue
                new_ts = ToolsetModel(
                    name=ts_model.name, obj=ts_model.obj,
                    docmodel=ts_model.docmodel,
                )
                for t_name, t_model in ts_model.tools.items():
                    t_key = f"{ns_name}.{ts_name}.{t_name}"
                    if tools is not None and t_key not in tools:
                        continue
                    new_ts.tools[t_name] = t_model
                if new_ts.tools:
                    new_ns.toolsets[ts_name] = new_ts
            for t_name, t_model in ns_model.tools.items():
                t_key = f"{ns_name}.{t_name}"
                if tools is not None and t_key not in tools:
                    continue
                new_ns.tools[t_name] = t_model
            if new_ns.toolsets or new_ns.tools or new_ns.infra_entry is not None:
                filtered._namespaces[ns_name] = new_ns
        return filtered


_default_registry = Registry()
