"""
Infra manager utilities (YAML-backed).
"""

from __future__ import annotations

import inspect
from pathlib import Path
from typing import Any, Annotated, Callable, Literal, Union, cast

from pydantic import BaseModel, ConfigDict, Field, model_validator
import yaml

__all__ = [
    "DocModel",
    "ToolModel",
    "ToolsetModel",
    "NamespaceModel",
    "Registry",
    "registry",
    "BaseInfraModel",
    "InfraConfig",
    "OpenApiInfra",
    "PythonInfra",
    "McpInfra",
    "CmdInfra",
    "CmdTool",
    "CmdToolEntry",
    "InfraItem",
    "InfraManager",
    "MTP_ROOT",
    "REGISTRY_PATH_DEFAULT",
    "resolve_infra_path",
    "load_infra",
    "save_infra",
]


def _md_section(level: int, title: str, *content: str) -> str:
    lines = [f"{'#' * level} {title}", ""]
    lines.extend(content)
    return "\n".join(lines)


def _md_code(code: str, lang: str = "python") -> str:
    return f"```{lang}\n{code}\n```"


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
    def from_function(cls, func: Any) -> "DocModel":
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
    name: str
    namespace: str = ""
    toolset: str = ""
    func: Any = Field(exclude=True)
    docmodel: DocModel = Field(default_factory=DocModel)

    @property
    def description(self) -> str:
        return self.docmodel.description

    @property
    def signature(self) -> str:
        return self.docmodel.signature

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
        self._mcp_entries: dict[str, McpInfra] = {}
        self._sdk_entries: dict[str, OpenApiInfra] = {}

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

    def register_namespace(self, name: str, obj: Any) -> None:
        if name in self._namespaces:
            return
        docmodel = DocModel.from_docstring(obj.__doc__ if obj else "", name)
        self._namespaces[name] = NamespaceModel(name=name, obj=obj, docmodel=docmodel)

    def register_toolset(self, namespace_name: str, name: str, obj: type | None) -> None:
        self.register_namespace(namespace_name, None)
        if name in self._namespaces[namespace_name].toolsets:
            return
        docmodel = DocModel.from_docstring(obj.__doc__ if obj else "", name)
        self._namespaces[namespace_name].toolsets[name] = ToolsetModel(
            name=name, obj=obj, docmodel=docmodel
        )

    def register_tool(self, namespace_name: str, toolset_name: str, name: str, func: Any) -> None:
        self._register_tool_explicit(namespace_name, toolset_name, name, func)

    def _register_tool_explicit(self, namespace_name: str, toolset_name: str, name: str, func: Any) -> None:
        self.register_namespace(namespace_name, None)
        if toolset_name not in self._namespaces[namespace_name].toolsets:
            self.register_toolset(namespace_name, toolset_name, None)
        docmodel = getattr(func, "__docmodel__", DocModel(description=name))
        self._namespaces[namespace_name].toolsets[toolset_name].tools[name] = ToolModel(
            name=name,
            namespace=namespace_name,
            toolset=toolset_name,
            func=func,
            docmodel=docmodel
        )

    def register_function(
        self,
        func: Callable[..., Any],
        *,
        name: str | None = None,
        namespace: str | None = None,
        toolset: str | None = None,
        desc: str | None = None,
    ) -> None:
        import sys

        tool_name = name or getattr(func, "__tool_name__", None) or func.__name__
        docmodel = getattr(func, "__docmodel__", None)
        if docmodel is None:
            docmodel = DocModel(description=desc) if desc else DocModel.from_function(func)
            func.__docmodel__ = docmodel

        module = sys.modules.get(func.__module__)
        namespace_name = namespace or (getattr(module, "__namespace__", None) if module else None)
        if not namespace_name:
            namespace_name = "mtp"
            if module:
                module.__namespace__ = namespace_name

        if toolset:
            self.register_toolset(namespace_name, toolset, None)
            self._register_tool_explicit(namespace_name, toolset, tool_name, func)
        else:
            self.register_namespace_tool(namespace_name, tool_name, func)

    def register_namespace_tool(self, namespace_name: str, name: str, func: Any) -> None:
        self.register_namespace(namespace_name, None)
        docmodel = getattr(func, "__docmodel__", DocModel(description=name))
        self._namespaces[namespace_name].tools[name] = ToolModel(
            name=name,
            namespace=namespace_name,
            toolset="",
            func=func,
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

    # ── MCP / SDK namespace-level entries ──────────────────────────

    def register_mcp(self, name: str, entry: McpInfra) -> None:
        """Register an MCP infra entry by name."""
        self._mcp_entries[name] = entry

    def register_sdk(self, name: str, entry: OpenApiInfra) -> None:
        """Register an SDK (OpenAPI/gRPC) infra entry by name."""
        self._sdk_entries[name] = entry

    def get_mcp_entry(self, name: str) -> McpInfra | None:
        """Look up an MCP entry by name."""
        return self._mcp_entries.get(name)

    def get_sdk_entry(self, name: str) -> OpenApiInfra | None:
        """Look up an SDK entry by name."""
        return self._sdk_entries.get(name)

    def mcp_entries(self) -> list[McpInfra]:
        """Return all registered MCP entries."""
        return list(self._mcp_entries.values())

    def sdk_entries(self) -> list[OpenApiInfra]:
        """Return all registered SDK entries."""
        return list(self._sdk_entries.values())

    def list_all_namespaces(self) -> list[str]:
        """Return the union of namespace, MCP, and SDK names."""
        names: set[str] = set(self._namespaces.keys())
        names.update(self._mcp_entries.keys())
        names.update(self._sdk_entries.keys())
        return sorted(names)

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
            if new_ns.toolsets or new_ns.tools:
                filtered._namespaces[ns_name] = new_ns
        # Filter MCP entries
        for name, entry in self._mcp_entries.items():
            if namespaces is not None and name not in namespaces:
                continue
            filtered._mcp_entries[name] = entry
        # Filter SDK entries
        for name, entry in self._sdk_entries.items():
            if namespaces is not None and name not in namespaces:
                continue
            filtered._sdk_entries[name] = entry
        return filtered


registry = Registry()


# Module-level constants for paths
MTP_ROOT = Path.home() / ".mtp"
REGISTRY_PATH_DEFAULT = MTP_ROOT / "infra.yaml"


def resolve_infra_path(path: Path | None = None) -> Path:
    if path is not None:
        return path
    local = Path.cwd() / "infra.yaml"
    if local.exists():
        return local
    return REGISTRY_PATH_DEFAULT


class BaseInfraModel(BaseModel):
    """Base model for all infra-related models with common config.

    Users can inherit from this class to create custom infra types.
    """
    model_config = ConfigDict(extra="forbid")


class InfraConfig(BaseInfraModel):
    default_generator: str = "openapi"


class OpenApiInfra(BaseInfraModel):
    type: Literal["openapi", "grpc"]
    name: str
    source: str
    generator: str | None = None
    auth_header_name: str | None = None
    auth_prefix: str | None = None


class PythonInfra(BaseInfraModel):
    type: Literal["python"]
    name: str
    path: str
    module: str | None = None
    description: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class McpInfra(BaseInfraModel):
    type: Literal["mcp"]
    name: str
    transport: str
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    url: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    server: str | None = None
    version: str | None = None
    description: str | None = None
    registry_type: str | None = None
    package: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class CmdTool(BaseInfraModel):
    name: str
    command: str
    args: list[str] = Field(default_factory=list)
    cwd: str | None = None
    env: dict[str, str] = Field(default_factory=dict)
    shell: bool = False
    description: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class CmdInfra(BaseInfraModel):

    type: Literal["cmd"]
    name: str
    tools: list[CmdTool] = Field(default_factory=list)
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    cwd: str | None = None
    env: dict[str, str] = Field(default_factory=dict)
    shell: bool = False
    description: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _ensure_tools(self) -> "CmdInfra":
        if self.tools:
            return self
        if not self.command:
            raise ValueError("cmd infra requires tools or command")
        self.tools = [
            CmdTool(
                name=self.name,
                command=self.command,
                args=self.args,
                cwd=self.cwd,
                env=self.env,
                shell=self.shell,
                description=self.description,
                metadata=self.metadata,
            )
        ]
        return self


class CmdToolEntry(BaseInfraModel):
    namespace: str
    toolset: str
    name: str
    command: str
    args: list[str] = Field(default_factory=list)
    cwd: str | None = None
    env: dict[str, str] = Field(default_factory=dict)
    shell: bool = False
    description: str | None = None

    @classmethod
    def from_infra(cls, infra: CmdInfra, tool: CmdTool) -> "CmdToolEntry":
        return cls(
            namespace=infra.name,
            toolset=infra.name,
            name=tool.name,
            command=tool.command,
            args=tool.args,
            cwd=tool.cwd,
            env=tool.env,
            shell=tool.shell,
            description=tool.description,
        )


InfraItem = Annotated[Union[OpenApiInfra, PythonInfra, McpInfra, CmdInfra], Field(discriminator="type")]


class InfraManager(BaseInfraModel):
    config: InfraConfig = Field(default_factory=InfraConfig)
    dependency: list[str] = Field(default_factory=list)
    infras: list[InfraItem] = Field(default_factory=list)

    def get(self, name: str) -> InfraItem | None:
        """Get infra item by name."""
        return next((item for item in self.infras if item.name == name), None)

    def upsert(self, item: InfraItem) -> None:
        """Insert or update infra item."""
        for idx, current in enumerate(self.infras):
            if current.name == item.name:
                self.infras[idx] = item
                return
        self.infras.append(item)

    def remove(self, name: str) -> None:
        """Remove infra item by name."""
        self.infras = [item for item in self.infras if item.name != name]

    def get_openapi(self, name: str) -> OpenApiInfra | None:
        """Get OpenAPI/gRPC SDK infra by name."""
        entry = self.get(name)
        if entry is None or entry.type not in {"openapi", "grpc"}:
            return None
        return cast(OpenApiInfra, entry)

    @property
    def sdks(self) -> list[OpenApiInfra]:
        """Get all OpenAPI/gRPC SDK infras."""
        return cast(
            list[OpenApiInfra],
            [item for item in self.infras if item.type in {"openapi", "grpc"}],
        )

    @property
    def python(self) -> list[PythonInfra]:
        """Get all Python infras."""
        return cast(
            list[PythonInfra],
            [item for item in self.infras if item.type == "python"],
        )

    @property
    def mcps(self) -> list[McpInfra]:
        """Get all MCP infras."""
        return cast(
            list[McpInfra],
            [item for item in self.infras if item.type == "mcp"],
        )

    @property
    def cmd(self) -> list[CmdInfra]:
        """Get all command-line tool infras."""
        return cast(
            list[CmdInfra],
            [item for item in self.infras if item.type == "cmd"],
        )

    def cmd_entries(self) -> list[CmdToolEntry]:
        """Get all command-line tool entries."""
        return [
            CmdToolEntry.from_infra(infra, tool)
            for infra in self.cmd
            for tool in infra.tools
        ]


def load_infra(path: Path | None = None) -> InfraManager:
    """Load infra manager from YAML file.

    Args:
        path: Path to infra.yaml file. Defaults to ./infra.yaml if present, else ~/.mtp/infra.yaml

    Returns:
        InfraManager instance
    """
    path = resolve_infra_path(path)
    if not path.exists():
        return InfraManager()
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return InfraManager.model_validate(data)


def save_infra(manager: InfraManager, path: Path | None = None) -> None:
    """Save infra manager to YAML file.

    Args:
        manager: InfraManager instance to save
        path: Path to infra.yaml file. Defaults to ./infra.yaml if present, else ~/.mtp/infra.yaml
    """
    path = resolve_infra_path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = manager.model_dump(exclude_none=True, exclude_defaults=True)
    path.write_text(
        yaml.safe_dump(payload, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
