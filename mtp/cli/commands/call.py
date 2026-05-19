from __future__ import annotations

import argparse
import inspect
import json
import os
import re
import types
from contextlib import contextmanager
from enum import Enum
from pathlib import Path
from typing import Callable, Literal, get_args, get_origin, get_type_hints
from urllib.parse import urljoin, urlparse

import httpx
import typer
from pydantic import BaseModel, ConfigDict, Field

from mtp.core.aio import run_sync
from mtp.core.loader import load_all
from mtp.core.mcp_client import ToolInfo, call_tool_sync, list_tools_sync, with_session_sync
from mtp.core.openapi_doc import (
    OpenApiObject,
    OpenApiOperationDoc,
    _iter_openapi_operations,
    _load_openapi_spec,
    _openapi_tag_descriptions,
    infer_sdk_type,
)
from mtp.core.session_manager import SessionContext
from mtp.infra import reset_context_registry, set_context_registry
from mtp.infra.models import InfraManager, McpInfra, OpenApiInfra, load_infra
from mtp.infra.registry import NamespaceModel, Registry, ToolModel, ToolsetModel
from mtp.runtime.runtime import ToolCallSpec, run_async_tool_call, run_sync_tool_call
from ...types import JsonArray, JsonObject, JsonValue, ToolArguments, ToolResult

from ..shared import console, fail, resolve_infra_path


class CallError(RuntimeError):
    pass


class CallUsageError(CallError):
    pass


class _CallArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        raise CallUsageError(message)


class ParamDef(BaseModel):
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    cli_name: str
    field_name: str
    argument_name: str
    parser: Callable[[str], object]
    description: str = ""
    required: bool = False
    choices: tuple[object, ...] | None = None
    boolean: bool = False
    metavar: str | None = None
    expects_json: bool = False
    location: str = "arg"
    parameter_kind: inspect._ParameterKind | None = None

    @property
    def dest(self) -> str:
        return self.cli_name.replace("-", "_")


class ChildDef(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    kind: str
    description: str = ""
    callable: bool = False


class TargetDef(BaseModel):
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    kind: Literal["local", "mcp", "openapi"]
    cli_path: tuple[str, ...]
    invoker: Callable[..., object]
    description: str = ""
    params: tuple[ParamDef, ...] = ()
    local_tool: ToolModel | None = None
    local_toolset: ToolsetModel | None = None
    mcp_entry: McpInfra | None = None
    mcp_tool_name: str | None = None
    openapi_entry: OpenApiInfra | None = None
    openapi_operation: OpenApiOperationDoc | None = None


class NodeDef(BaseModel):
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    kind: Literal["root", "namespace", "toolset"]
    path: tuple[str, ...]
    description: str = ""
    children: tuple[ChildDef, ...] = ()
    callable_target: TargetDef | None = None


class ResolveResult(BaseModel):
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    node: NodeDef | None = None
    target: TargetDef | None = None


class CallState(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    infra_path: Path
    infra: InfraManager
    registry: Registry
    mcp_tools: dict[str, list[ToolInfo]] = Field(default_factory=dict)
    openapi_specs: dict[str, OpenApiObject] = Field(default_factory=dict)
    openapi_operations: dict[str, list[OpenApiOperationDoc]] = Field(default_factory=dict)
    openapi_tag_descriptions: dict[str, dict[str, str]] = Field(default_factory=dict)
    session_context: SessionContext | None = None


class CallRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    path_parts: tuple[str, ...] = ()
    json_payload: str | None = None
    cli_args: tuple[str, ...] = ()
    headers: dict[str, str] = Field(default_factory=dict)
    base_url: str | None = None
    session_id: str | None = None


class ResolvedCall(BaseModel):
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    target: TargetDef
    arguments: ToolArguments
    headers: dict[str, str] = Field(default_factory=dict)
    base_url: str | None = None


class ToolResolveRequest(BaseModel):
    session_id: str = Field(min_length=1)
    path_parts: list[str] = Field(default_factory=list)
    mode: Literal["list", "help"] = "list"
    headers: dict[str, str] = Field(default_factory=dict)


class ToolResolveResponse(BaseModel):
    content: str


class ToolCallRequest(BaseModel):
    session_id: str = Field(min_length=1)
    path_parts: list[str] = Field(default_factory=list)
    json_payload: str | None = None
    cli_args: list[str] = Field(default_factory=list)
    headers: dict[str, str] = Field(default_factory=dict)
    base_url: str | None = None


class ToolCallResponse(BaseModel):
    result: ToolResult | None = None


class SessionCloseRequest(BaseModel):
    session_id: str = Field(min_length=1)


class SessionCloseResponse(BaseModel):
    closed: bool


def _mcp_node(name: str, description: str, tools: list[ToolInfo]) -> NodeDef:
    children = tuple(
        sorted(
            [
                ChildDef(
                    name=tool.name or "unknown",
                    kind="tool",
                    description=_short_description(tool.description),
                    callable=True,
                )
                for tool in tools
                if tool.name
            ],
            key=lambda item: item.name,
        )
    )
    return NodeDef(
        kind="root",
        path=(),
        description=description,
        children=children,
    )


def _kebab(value: str) -> str:
    normalized = re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", value)
    return normalized.replace("_", "-").lower()


def _short_description(value: str | None) -> str:
    if not value:
        return ""
    return value.split("\n\n", 1)[0].strip()


def _normalize_http_url(value: str, *, label: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise CallError(f"{label} is required")
    parsed = urlparse(normalized)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise CallError(f"{label} must be an http:// or https:// URL")
    return normalized.rstrip("/")


def _api_base_url(value: str) -> str:
    normalized = _normalize_http_url(value, label="--api-url")
    if normalized.endswith("/openapi.json"):
        return normalized[: -len("/openapi.json")]
    return normalized


def _api_openapi_url(value: str) -> str:
    normalized = _normalize_http_url(value, label="--api-url")
    if normalized.endswith("/openapi.json"):
        return normalized
    return f"{normalized}/openapi.json"


def _parse_bool(value: str) -> bool:
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise argparse.ArgumentTypeError("expected true/false")


def _parse_json_value(value: str) -> JsonValue:
    try:
        return json.loads(value)
    except json.JSONDecodeError as exc:
        raise argparse.ArgumentTypeError(f"invalid JSON: {exc.msg}") from exc


def _parse_json_array(value: str) -> JsonArray:
    parsed = _parse_json_value(value)
    if not isinstance(parsed, list):
        raise argparse.ArgumentTypeError("expected a JSON array")
    return parsed


def _parse_json_object_value(value: str) -> JsonObject:
    parsed = _parse_json_value(value)
    if not isinstance(parsed, dict):
        raise argparse.ArgumentTypeError("expected a JSON object")
    return parsed


def _parse_json_arguments(raw: str | None) -> JsonObject:
    if raw is None:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise CallError(f"Invalid JSON arguments: {exc.msg}") from exc
    if not isinstance(parsed, dict):
        raise CallError("JSON arguments must be an object")
    return parsed


def _parse_header_item(item: str) -> tuple[str, str]:
    if "=" in item:
        key, value = item.split("=", 1)
    elif ":" in item:
        key, value = item.split(":", 1)
    else:
        raise CallError(f"Invalid header format: {item}")
    key = key.strip()
    value = value.strip()
    if not key:
        raise CallError(f"Invalid header format: {item}")
    return key, value


def _parse_headers(items: list[str] | None) -> dict[str, str]:
    headers: dict[str, str] = {}
    for item in items or []:
        key, value = _parse_header_item(item)
        headers[key] = value
    return headers


def _parser_from_schema(
    schema: OpenApiObject,
) -> tuple[Callable[[str], object], tuple[object, ...] | None, bool, str | None, bool]:
    schema_type = schema.get("type")
    choices = tuple(schema.get("enum") or []) or None
    if schema_type == "boolean":
        return _parse_bool, choices, True, "BOOL", False
    if schema_type == "integer":
        return int, choices, False, None, False
    if schema_type == "number":
        return float, choices, False, None, False
    if schema_type == "array":
        return _parse_json_array, choices, False, "JSON", True
    if schema_type == "object":
        return _parse_json_object_value, choices, False, "JSON", True
    return str, choices, False, None, False


def _literal_parser(
    choices: tuple[object, ...],
) -> tuple[Callable[[str], object], tuple[object, ...] | None, bool, str | None, bool]:
    if not choices:
        return str, None, False, None, False
    first = choices[0]
    if isinstance(first, bool):
        return _parse_bool, choices, True, "BOOL", False
    parser = type(first)
    if parser in {int, float, str}:
        return parser, choices, False, None, False
    return str, choices, False, None, False


def _enum_parser(
    enum_cls: type[Enum],
) -> tuple[Callable[[str], object], tuple[object, ...] | None, bool, str | None, bool]:
    values = tuple(item.value for item in enum_cls)

    def parse(value: str) -> Enum:
        for item in enum_cls:
            if str(item.value) == value or item.name == value:
                return item
        raise argparse.ArgumentTypeError(f"expected one of: {', '.join(str(v) for v in values)}")

    boolean = bool(values) and all(isinstance(item, bool) for item in values)
    return parse, None, boolean, "BOOL" if boolean else None, False


def _container_parser(
    origin: object,
) -> tuple[Callable[[str], object], tuple[object, ...] | None, bool, str | None, bool]:
    if origin is dict:
        return _parse_json_object_value, None, False, "JSON", True
    if origin is list:
        return _parse_json_array, None, False, "JSON", True
    if origin is set:
        return lambda value: set(_parse_json_array(value)), None, False, "JSON", True
    if origin is tuple:
        return lambda value: tuple(_parse_json_array(value)), None, False, "JSON", True
    return str, None, False, None, False


def _model_parser(
    model_cls: type[BaseModel],
) -> tuple[Callable[[str], object], tuple[object, ...] | None, bool, str | None, bool]:
    def parse(value: str) -> BaseModel:
        payload = _parse_json_value(value)
        return model_cls.model_validate(payload)

    return parse, None, False, "JSON", True


def _annotation_parser(
    annotation: object,
    default: object,
) -> tuple[Callable[[str], object], tuple[object, ...] | None, bool, str | None, bool]:
    if annotation is inspect.Signature.empty:
        if default is not inspect.Signature.empty and default is not None:
            annotation = type(default)
        else:
            return str, None, False, None, False

    origin = get_origin(annotation)
    if origin in {types.UnionType, getattr(types, "UnionType", None)} or str(origin) == "typing.Union":
        args = [item for item in get_args(annotation) if item is not type(None)]
        if len(args) == 1:
            return _annotation_parser(args[0], default)
        if args:
            return _annotation_parser(args[0], default)
        return str, None, False, None, False
    if origin is Literal:
        return _literal_parser(tuple(get_args(annotation)))
    if origin in {dict, list, set, tuple}:
        return _container_parser(origin)

    if inspect.isclass(annotation):
        if issubclass(annotation, BaseModel):
            return _model_parser(annotation)
        if issubclass(annotation, Enum):
            return _enum_parser(annotation)
        if issubclass(annotation, bool):
            return _parse_bool, None, True, "BOOL", False
        if issubclass(annotation, int):
            return int, None, False, None, False
        if issubclass(annotation, float):
            return float, None, False, None, False
        if issubclass(annotation, Path):
            return lambda value: Path(value), None, False, None, False
        if issubclass(annotation, str):
            return str, None, False, None, False

    return str, None, False, None, False


def _local_target(namespace: str, tool: ToolModel, toolset: ToolsetModel | None = None) -> TargetDef:
    func = inspect.unwrap(tool.func)
    try:
        type_hints = get_type_hints(func)
    except Exception:
        type_hints = {}

    params: list[ParamDef] = []
    for index, (name, parameter) in enumerate(inspect.signature(func).parameters.items()):
        if toolset is not None and index == 0 and name in {"self", "cls"}:
            continue
        annotation = type_hints.get(name, parameter.annotation)
        parser, choices, boolean, metavar, expects_json = _annotation_parser(annotation, parameter.default)
        required = parameter.default is inspect.Signature.empty and parameter.kind not in {
            inspect.Parameter.VAR_POSITIONAL,
            inspect.Parameter.VAR_KEYWORD,
        }
        description = name
        if parameter.kind == inspect.Parameter.VAR_POSITIONAL:
            parser = _parse_json_array
            metavar = "JSON"
            expects_json = True
            description = f"{name} (JSON array)"
        if parameter.kind == inspect.Parameter.VAR_KEYWORD:
            parser = _parse_json_object_value
            metavar = "JSON"
            expects_json = True
            description = f"{name} (JSON object)"
        params.append(
            ParamDef(
                cli_name=_kebab(name),
                field_name=name,
                argument_name=name,
                parser=parser,
                description=description,
                required=required,
                choices=choices,
                boolean=boolean,
                metavar=metavar,
                expects_json=expects_json,
                location="local",
                parameter_kind=parameter.kind,
            )
        )

    path_parts = [namespace]
    if toolset is not None:
        path_parts.append(toolset.name)
    if toolset is None or len(toolset.tools) != 1 or next(iter(toolset.tools.values())).name != tool.name:
        path_parts.append(tool.name)

    return TargetDef(
        kind="local",
        cli_path=tuple(path_parts),
        invoker=_invoke_local_target,
        description=_short_description(tool.docmodel.description),
        params=tuple(params),
        local_tool=tool,
        local_toolset=toolset,
    )


def _mcp_target(namespace: str, tool: ToolInfo, entry: McpInfra) -> TargetDef:
    schema = tool.input_schema or {}
    props = schema.get("properties")
    required = set(schema.get("required") or [])
    params: list[ParamDef] = []
    if isinstance(props, dict):
        for name, prop_schema in props.items():
            if not isinstance(prop_schema, dict):
                prop_schema = {}
            parser, choices, boolean, metavar, expects_json = _parser_from_schema(prop_schema)
            params.append(
                ParamDef(
                    cli_name=_kebab(name),
                    field_name=name,
                    argument_name=name,
                    parser=parser,
                    description=prop_schema.get("description") or name,
                    required=name in required,
                    choices=choices,
                    boolean=boolean,
                    metavar=metavar,
                    expects_json=expects_json,
                    location="tool_input",
                )
            )

    return TargetDef(
        kind="mcp",
        cli_path=(namespace, tool.name or "unknown"),
        invoker=_invoke_mcp_target,
        description=_short_description(tool.description),
        params=tuple(params),
        mcp_entry=entry,
        mcp_tool_name=tool.name,
    )


def _openapi_target(
    namespace: str,
    toolset: str,
    operation: OpenApiOperationDoc,
    entry: OpenApiInfra,
) -> TargetDef:
    params: list[ParamDef] = []
    used_cli: set[str] = set()
    used_fields: set[str] = set()
    for param in operation.get("parameters") or []:
        name = param.get("name")
        if not isinstance(name, str) or not name:
            continue
        location = str(param.get("location") or "query")
        field_name = name
        cli_name = _kebab(name)
        if cli_name in used_cli or field_name in used_fields:
            cli_name = f"{_kebab(location)}-{cli_name}"
            field_name = f"{location}:{name}"
        used_cli.add(cli_name)
        used_fields.add(field_name)
        schema = param.get("schema")
        if not isinstance(schema, dict):
            schema = {}
        parser, choices, boolean, metavar, expects_json = _parser_from_schema(schema)
        description = param.get("description") or name
        description = f"{description} [{location}]"
        params.append(
            ParamDef(
                cli_name=cli_name,
                field_name=field_name,
                argument_name=name,
                parser=parser,
                description=description,
                required=bool(param.get("required")),
                choices=choices,
                boolean=boolean,
                metavar=metavar,
                expects_json=expects_json,
                location=location,
            )
        )

    path_parts = [namespace, toolset, operation["name"]]
    description_parts = [f"{operation['method'].upper()} {operation['path']}"]
    if operation.get("summary"):
        description_parts.append(str(operation["summary"]))
    if operation.get("description"):
        description_parts.append(str(operation["description"]))
    return TargetDef(
        kind="openapi",
        cli_path=tuple(path_parts),
        invoker=_invoke_openapi_target,
        description="\n".join(description_parts),
        params=tuple(params),
        openapi_entry=entry,
        openapi_operation=operation,
    )


def _callable_target_for_namespace(namespace: str, model: NamespaceModel) -> TargetDef | None:
    if len(model.tools) == 1 and not model.toolsets:
        return _local_target(namespace, next(iter(model.tools.values())), None)
    if not model.tools and len(model.toolsets) == 1:
        toolset = next(iter(model.toolsets.values()))
        if len(toolset.tools) == 1:
            tool = next(iter(toolset.tools.values()))
            return _local_target(namespace, tool, toolset)
    return None


def _callable_target_for_toolset(namespace: str, toolset: ToolsetModel) -> TargetDef | None:
    if len(toolset.tools) != 1:
        return None
    return _local_target(namespace, next(iter(toolset.tools.values())), toolset)


def _namespace_children(state: CallState, namespace: str, model: NamespaceModel) -> tuple[ChildDef, ...]:
    children: list[ChildDef] = []
    prefix = f"{namespace}."
    for child_name in state.registry.list_namespaces():
        if not child_name.startswith(prefix):
            continue
        if child_name.count(".") != namespace.count(".") + 1:
            continue
        child_model = state.registry.get_namespace(child_name)
        children.append(
            ChildDef(
                name=child_name.split(".")[-1],
                kind="namespace",
                description=_short_description(child_model.docmodel.description if child_model else ""),
            )
        )
    for tool in model.tools.values():
        children.append(
            ChildDef(
                name=tool.name,
                kind="tool",
                description=_short_description(tool.docmodel.description),
                callable=True,
            )
        )
    for toolset in model.toolsets.values():
        children.append(
            ChildDef(
                name=toolset.name,
                kind="toolset",
                description=_short_description(toolset.docmodel.description),
                callable=len(toolset.tools) == 1,
            )
        )
    return tuple(sorted(children, key=lambda item: (item.kind, item.name)))


def _toolset_children(toolset: ToolsetModel) -> tuple[ChildDef, ...]:
    children = [
        ChildDef(
            name=tool.name,
            kind="tool",
            description=_short_description(tool.docmodel.description),
            callable=True,
        )
        for tool in toolset.tools.values()
    ]
    return tuple(sorted(children, key=lambda item: item.name))


def _sdk_kind(entry: OpenApiInfra) -> str:
    return entry.type or infer_sdk_type(entry)


def _namespace_infra_entry(
    state: CallState,
    name: str,
) -> tuple[str | None, McpInfra | OpenApiInfra | None]:
    model = state.registry.get_namespace(name)
    if model is None or model.infra_type is None:
        return None, None
    return model.infra_type, model.infra_entry


def _namespace_kind(state: CallState, name: str) -> str:
    model = state.registry.get_namespace(name)
    if model is not None and model.infra_type is not None:
        if model.infra_type in {"python", "cmd"}:
            return model.infra_type
        if model.infra_type == "mcp":
            return "mcp"
        if model.infra_type in {"openapi", "grpc"}:
            entry = model.infra_entry
            if isinstance(entry, OpenApiInfra):
                return _sdk_kind(entry)
            return model.infra_type
    return "python"


def _namespace_description(state: CallState, name: str) -> str:
    model = state.registry.get_namespace(name)
    if model is not None and model.infra_type in {None, "python", "cmd"}:
        return _short_description(model.docmodel.description)
    if model is not None and model.infra_type == "mcp":
        entry = model.infra_entry
        if isinstance(entry, McpInfra):
            return _short_description(entry.description) or f"transport: {entry.transport}"
    if model is not None and model.infra_type in {"openapi", "grpc"}:
        entry = model.infra_entry
        if isinstance(entry, OpenApiInfra):
            return f"source: {entry.source}"
    return ""


def _root_node(state: CallState) -> NodeDef:
    children = [
        ChildDef(
            name=name,
            kind=_namespace_kind(state, name),
            description=_namespace_description(state, name),
        )
        for name in state.registry.list_namespaces()
    ]
    return NodeDef(
        kind="root",
        path=(),
        description="Available registry namespaces.",
        children=tuple(children),
    )


def _mcp_tools(state: CallState, namespace: str) -> list[ToolInfo]:
    if namespace in state.mcp_tools:
        return state.mcp_tools[namespace]
    infra_type, entry = _namespace_infra_entry(state, namespace)
    if infra_type != "mcp" or not isinstance(entry, McpInfra):
        return []
    if state.session_context is not None:
        try:
            tools = run_sync(state.session_context.list_mcp_tools(namespace, entry))
        except Exception as exc:
            raise CallError(f"Failed to load MCP tools for '{namespace}': {exc}") from exc
        state.mcp_tools[namespace] = tools
        return tools
    try:
        tools = list_tools_sync(entry)
    except Exception as exc:
        raise CallError(f"Failed to load MCP tools for '{namespace}': {exc}") from exc
    state.mcp_tools[namespace] = tools
    return tools


def _resolve_direct_mcp_target(path_parts: list[str], tools: list[ToolInfo], entry: McpInfra) -> ResolveResult:
    node = _mcp_node("mcp", f"mcp-url: {entry.url}", tools)
    if not path_parts:
        return ResolveResult(node=node)
    tool_name = ".".join(path_parts)
    tool_map = {tool.name: tool for tool in tools if tool.name}
    tool = tool_map.get(tool_name)
    if tool is None and len(path_parts) == 1:
        tool = tool_map.get(path_parts[0])
    if tool is None:
        raise CallError(f"Unknown MCP tool: {tool_name}")
    return ResolveResult(target=_mcp_target("mcp", tool, entry))


def _direct_openapi_labels(
    operations: list[OpenApiOperationDoc],
) -> dict[str, OpenApiOperationDoc]:
    name_counts: dict[str, int] = {}
    for operation in operations:
        name = operation["name"]
        name_counts[name] = name_counts.get(name, 0) + 1

    labels: dict[str, OpenApiOperationDoc] = {}
    for operation in operations:
        name = operation["name"]
        tag = (operation.get("tags") or ["default"])[0]
        label = name if name_counts[name] == 1 else f"{tag}.{name}"
        labels[label] = operation
    return labels


def _direct_openapi_target(
    label: str,
    operation: OpenApiOperationDoc,
    entry: OpenApiInfra,
) -> TargetDef:
    tag = (operation.get("tags") or ["default"])[0]
    target = _openapi_target(entry.name, tag, operation, entry)
    cli_path = tuple(part for part in label.split(".") if part) or (operation["name"],)
    return target.model_copy(update={"cli_path": cli_path})


def _resolve_direct_openapi_target(
    path_parts: list[str],
    operations: list[OpenApiOperationDoc],
    entry: OpenApiInfra,
    *,
    description: str,
) -> ResolveResult:
    labels = _direct_openapi_labels(operations)
    children = tuple(
        sorted(
            [
                ChildDef(
                    name=label,
                    kind="tool",
                    description=_short_description(operation.get("summary") or operation.get("description") or ""),
                    callable=True,
                )
                for label, operation in labels.items()
            ],
            key=lambda item: item.name,
        )
    )
    callable_target = None
    if len(labels) == 1:
        label, operation = next(iter(labels.items()))
        callable_target = _direct_openapi_target(label, operation, entry)
    node = NodeDef(
        kind="root",
        path=(),
        description=description,
        children=children,
        callable_target=callable_target,
    )
    if not path_parts:
        return ResolveResult(node=node)

    label = ".".join(path_parts)
    operation = labels.get(label)
    if operation is None and len(path_parts) == 1:
        operation = labels.get(path_parts[0])
        label = path_parts[0]
    if operation is None:
        raise CallError(f"Unknown API operation: {label}")
    return ResolveResult(target=_direct_openapi_target(label, operation, entry))


def _openapi_state(
    state: CallState,
    namespace: str,
) -> tuple[OpenApiInfra, OpenApiObject, list[OpenApiOperationDoc], dict[str, str]]:
    infra_type, entry = _namespace_infra_entry(state, namespace)
    if infra_type not in {"openapi", "grpc"} or not isinstance(entry, OpenApiInfra):
        raise CallError(f"Unknown OpenAPI namespace: {namespace}")
    if _sdk_kind(entry) != "openapi":
        raise CallError(f"gRPC namespace '{namespace}' is not supported by 'mtp call'")
    if namespace not in state.openapi_specs:
        try:
            spec = _load_openapi_spec(entry.source)
        except Exception as exc:
            raise CallError(f"Failed to load OpenAPI spec for '{namespace}': {exc}") from exc
        state.openapi_specs[namespace] = spec
        state.openapi_operations[namespace] = _iter_openapi_operations(spec)
        state.openapi_tag_descriptions[namespace] = _openapi_tag_descriptions(spec)
    return (
        entry,
        state.openapi_specs[namespace],
        state.openapi_operations[namespace],
        state.openapi_tag_descriptions[namespace],
    )


def _resolve_local_namespace(state: CallState, namespace: str, model: NamespaceModel, remaining: list[str]) -> ResolveResult:
    default_target = _callable_target_for_namespace(namespace, model)
    node = NodeDef(
        kind="namespace",
        path=(namespace,),
        description=_short_description(model.docmodel.description),
        children=_namespace_children(state, namespace, model),
        callable_target=default_target,
    )
    if not remaining:
        return ResolveResult(node=node)

    first = remaining[0]
    if first in model.tools:
        if len(remaining) != 1:
            raise CallError(f"Too many path parts after '{namespace}.{first}'")
        return ResolveResult(target=_local_target(namespace, model.tools[first], None))

    if first in model.toolsets:
        toolset = model.toolsets[first]
        toolset_node = NodeDef(
            kind="toolset",
            path=(namespace, toolset.name),
            description=_short_description(toolset.docmodel.description),
            children=_toolset_children(toolset),
            callable_target=_callable_target_for_toolset(namespace, toolset),
        )
        if len(remaining) == 1:
            return ResolveResult(node=toolset_node)
        if len(remaining) > 2:
            raise CallError(f"Too many path parts after '{namespace}.{toolset.name}'")
        tool_name = remaining[1]
        tool = toolset.tools.get(tool_name)
        if tool is None:
            raise CallError(f"Unknown tool: {namespace}.{toolset.name}.{tool_name}")
        return ResolveResult(target=_local_target(namespace, tool, toolset))

    raise CallError(f"Unknown target under '{namespace}': {first}")


def _resolve_mcp_namespace(state: CallState, namespace: str, entry: McpInfra, remaining: list[str]) -> ResolveResult:
    tools = _mcp_tools(state, namespace)
    by_name = {tool.name: tool for tool in tools if tool.name}
    children = tuple(
        sorted(
            [
                ChildDef(
                    name=tool.name or "unknown",
                    kind="tool",
                    description=_short_description(tool.description),
                    callable=True,
                )
                for tool in tools
                if tool.name
            ],
            key=lambda item: item.name,
        )
    )
    node = NodeDef(
        kind="namespace",
        path=(namespace,),
        description=_short_description(entry.description) or f"transport: {entry.transport}",
        children=children,
    )
    if not remaining:
        return ResolveResult(node=node)

    tool_name = ".".join(remaining)
    tool = by_name.get(tool_name)
    if tool is None and len(remaining) == 1:
        tool = by_name.get(remaining[0])
    if tool is None:
        raise CallError(f"Unknown MCP tool: {namespace}.{tool_name}")
    return ResolveResult(target=_mcp_target(namespace, tool, entry))


def _resolve_openapi_namespace(state: CallState, namespace: str, remaining: list[str]) -> ResolveResult:
    entry, _spec, operations, tag_descriptions = _openapi_state(state, namespace)
    by_tag: dict[str, list[OpenApiOperationDoc]] = {}
    by_name: dict[str, list[OpenApiOperationDoc]] = {}
    for operation in operations:
        by_name.setdefault(operation["name"], []).append(operation)
        for tag in operation.get("tags") or ["default"]:
            by_tag.setdefault(tag, []).append(operation)

    children = tuple(
        sorted(
            [
                ChildDef(
                    name=tag,
                    kind="toolset",
                    description=_short_description(tag_descriptions.get(tag) or ""),
                    callable=len(tag_operations) == 1,
                )
                for tag, tag_operations in by_tag.items()
            ],
            key=lambda item: item.name,
        )
    )
    node = NodeDef(
        kind="namespace",
        path=(namespace,),
        description=f"source: {entry.source}",
        children=children,
    )
    if not remaining:
        return ResolveResult(node=node)

    first = remaining[0]
    if first in by_tag:
        toolset_operations = by_tag[first]
        toolset_node = NodeDef(
            kind="toolset",
            path=(namespace, first),
            description=_short_description(tag_descriptions.get(first) or ""),
            children=tuple(
                sorted(
                    [
                        ChildDef(
                            name=operation["name"],
                            kind="tool",
                            description=_short_description(operation.get("summary") or operation.get("description") or ""),
                            callable=True,
                        )
                        for operation in toolset_operations
                    ],
                    key=lambda item: item.name,
                )
            ),
            callable_target=_openapi_target(namespace, first, toolset_operations[0], entry)
            if len(toolset_operations) == 1
            else None,
        )
        if len(remaining) == 1:
            return ResolveResult(node=toolset_node)
        if len(remaining) > 2:
            raise CallError(f"Too many path parts after '{namespace}.{first}'")
        tool_name = remaining[1]
        for operation in toolset_operations:
            if operation["name"] == tool_name:
                return ResolveResult(target=_openapi_target(namespace, first, operation, entry))
        raise CallError(f"Unknown OpenAPI operation: {namespace}.{first}.{tool_name}")

    matches = by_name.get(first, [])
    if len(matches) == 1:
        operation = matches[0]
        primary_tag = (operation.get("tags") or ["default"])[0]
        return ResolveResult(target=_openapi_target(namespace, primary_tag, operation, entry))
    if matches:
        raise CallError(f"Ambiguous OpenAPI operation '{namespace}.{first}'; include the toolset")
    raise CallError(f"Unknown OpenAPI target under '{namespace}': {first}")


def _split_target_path(state: CallState, path_parts: list[str]) -> tuple[str, list[str]]:
    if not path_parts:
        raise CallError("Target path is required")
    names = set(state.registry.list_namespaces())
    for index in range(len(path_parts), 0, -1):
        candidate = ".".join(path_parts[:index])
        if candidate in names:
            return candidate, path_parts[index:]
    candidate = path_parts[0]
    return candidate, path_parts[1:]


def _resolve_target(state: CallState, path_parts: list[str]) -> ResolveResult:
    if not path_parts:
        return ResolveResult(node=_root_node(state))
    namespace, remaining = _split_target_path(state, path_parts)
    model = state.registry.get_namespace(namespace)
    if model is not None and model.infra_type in {None, "python", "cmd"}:
        return _resolve_local_namespace(state, namespace, model, remaining)
    infra_type, entry = _namespace_infra_entry(state, namespace)
    if infra_type == "mcp" and isinstance(entry, McpInfra):
        return _resolve_mcp_namespace(state, namespace, entry, remaining)
    if infra_type in {"openapi", "grpc"} and isinstance(entry, OpenApiInfra):
        return _resolve_openapi_namespace(state, namespace, remaining)
    raise CallError(f"Unknown namespace: {namespace}")


def _add_common_options(
    parser: argparse.ArgumentParser,
    *,
    include_list: bool,
    include_help_flag: bool,
) -> None:
    parser.add_argument("--infra", help="Path to infra.yaml")
    parser.add_argument("-g", "--global", dest="use_global", action="store_true", help="Use ~/.mtp/infra.yaml")
    parser.add_argument("--api-url", help="Call a pre-started mtp api endpoint directly")
    parser.add_argument("--session", dest="session_id", help="Frontend session ID for --api-url requests")
    parser.add_argument("--mcp-url", help="Call a pre-started MCP HTTP endpoint directly")
    parser.add_argument("--json", dest="json_payload", help="Base JSON argument object")
    parser.add_argument("--base-url", help="Override OpenAPI base URL")
    parser.add_argument(
        "--header",
        action="append",
        default=[],
        metavar="KEY=VALUE",
        help="Extra HTTP header (KEY=VALUE or Name:Value, repeatable)",
    )
    if include_list:
        parser.add_argument("--list", action="store_true", dest="list_commands", help="List children for the resolved target")
    if include_help_flag:
        parser.add_argument("-h", "--help", action="store_true", dest="show_help", help="Show help for the resolved target")


def _build_pre_parser() -> argparse.ArgumentParser:
    parser = _CallArgumentParser(add_help=False, allow_abbrev=False)
    _add_common_options(parser, include_list=True, include_help_flag=True)
    parser.add_argument("path_parts", nargs="*", help="Target path")
    return parser


def _build_root_help_parser() -> argparse.ArgumentParser:
    parser = _CallArgumentParser(
        prog="mtp call",
        description="Call registry-backed tools through a dynamic CLI.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    _add_common_options(parser, include_list=True, include_help_flag=False)
    parser.add_argument("path_parts", nargs="*", metavar="TARGET", help="Target path: <namespace> [toolset] [tool]")
    parser.epilog = (
        "Examples:\n"
        "  mtp call calc math add --a 1 --b 2\n"
        "  mtp call calc --json '{\"a\": 1, \"b\": 2}'\n"
        "  mtp call petapi pets listpets --limit 10\n"
        "  mtp call --api-url http://127.0.0.1:8000 --session demo calc math add --a 1 --b 2\n"
        "  mtp call github.list_repos --json '{\"owner\": \"openai\"}'\n"
        "  mtp call --mcp-url http://127.0.0.1:8000/mcp playwright.browser_navigate --url https://example.com"
    )
    return parser


def _build_target_help_parser(target: TargetDef) -> argparse.ArgumentParser:
    generic = _CallArgumentParser(add_help=False, allow_abbrev=False)
    _add_common_options(generic, include_list=False, include_help_flag=False)
    parser = _CallArgumentParser(
        prog=f"mtp call {' '.join(target.cli_path)}",
        description=target.description or None,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        parents=[generic],
        allow_abbrev=False,
    )
    for param in target.params:
        kwargs: dict[str, object] = {
            "dest": param.dest,
            "default": argparse.SUPPRESS,
            "help": param.description,
        }
        if param.choices:
            kwargs["choices"] = param.choices
        if param.boolean:
            kwargs["nargs"] = "?"
            kwargs["const"] = "true"
            kwargs["metavar"] = param.metavar or "BOOL"
            kwargs["type"] = param.parser
        else:
            kwargs["type"] = param.parser
            if param.metavar:
                kwargs["metavar"] = param.metavar
        parser.add_argument(f"--{param.cli_name}", **kwargs)
    return parser


def _merge_arguments(
    target: TargetDef,
    base_args: ToolArguments,
    cli_args: argparse.Namespace,
) -> ToolArguments:
    merged = dict(base_args)
    original_name_counts: dict[str, int] = {}
    for param in target.params:
        original_name_counts[param.argument_name] = original_name_counts.get(param.argument_name, 0) + 1
    for param in target.params:
        if param.field_name not in merged and param.argument_name != param.field_name and original_name_counts[param.argument_name] == 1:
            if param.argument_name in merged:
                merged[param.field_name] = merged[param.argument_name]
    for param in target.params:
        if hasattr(cli_args, param.dest):
            merged[param.field_name] = getattr(cli_args, param.dest)
    return merged


def _validate_required_arguments(target: TargetDef, arguments: ToolArguments) -> None:
    missing = [param.field_name for param in target.params if param.required and param.field_name not in arguments]
    if missing:
        joined = ", ".join(missing)
        raise CallError(f"Missing required arguments for '{'.'.join(target.cli_path)}': {joined}")


def _bind_local_callable(target: TargetDef) -> Callable[..., object]:
    if target.local_tool is None:
        raise CallError("Local target is missing a tool binding")
    if target.local_toolset is None or target.local_toolset.obj is None:
        return target.local_tool.func
    instance = target.local_toolset.obj()
    return target.local_tool.func.__get__(instance, target.local_toolset.obj)


def _invoke_local(
    target: TargetDef,
    arguments: ToolArguments,
    *,
    infra_type: str,
) -> object:
    if target.local_tool is None:
        raise CallError("Local target is missing tool metadata")
    func = _bind_local_callable(target)
    positional_args: list[object] = []
    keyword_args: ToolArguments = {}
    for param in target.params:
        if param.field_name not in arguments:
            continue
        value = arguments[param.field_name]
        if param.parameter_kind == inspect.Parameter.VAR_POSITIONAL:
            if not isinstance(value, list):
                raise CallError(f"Argument '{param.field_name}' must be a JSON array")
            positional_args.extend(value)
            continue
        if param.parameter_kind == inspect.Parameter.POSITIONAL_ONLY:
            positional_args.append(value)
            continue
        if param.parameter_kind == inspect.Parameter.VAR_KEYWORD:
            if not isinstance(value, dict):
                raise CallError(f"Argument '{param.field_name}' must be a JSON object")
            keyword_args.update(value)
            continue
        keyword_args[param.argument_name] = value
    wrapped = target.local_tool.wrap_callable(func, infra_type=infra_type)
    if target.local_tool.is_async:
        return run_sync(wrapped(*positional_args, **keyword_args))
    return wrapped(*positional_args, **keyword_args)


def _invoke_local_target(
    state: CallState,
    target: TargetDef,
    arguments: ToolArguments,
    _headers: dict[str, str],
    _base_url: str | None,
) -> object:
    if target.local_tool is None:
        raise CallError("Local target is missing tool metadata")
    return _invoke_local(
        target,
        arguments,
        infra_type=_namespace_kind(state, target.local_tool.namespace),
    )


def _resolve_openapi_base_url(
    entry: OpenApiInfra,
    spec: OpenApiObject,
    override: str | None,
) -> str:
    if override:
        return override.rstrip("/")
    servers = spec.get("servers") or []
    if servers and isinstance(servers[0], dict):
        server_url = str(servers[0].get("url") or "").strip()
        if server_url:
            parsed = urlparse(server_url)
            if parsed.scheme in {"http", "https"}:
                return server_url.rstrip("/")
            source_parsed = urlparse(entry.source)
            if source_parsed.scheme in {"http", "https"}:
                return urljoin(entry.source, server_url).rstrip("/")
    raise CallError(f"Unable to determine base URL for '{entry.name}'. Use --base-url.")


def _invoke_openapi(
    state: CallState,
    target: TargetDef,
    arguments: ToolArguments,
    *,
    base_url: str | None,
    headers: dict[str, str],
) -> object:
    if target.openapi_entry is None or target.openapi_operation is None:
        raise CallError("OpenAPI target is missing spec metadata")
    entry, spec, _operations, _tag_descriptions = _openapi_state(state, target.openapi_entry.name)
    operation = target.openapi_operation
    request_url = _resolve_openapi_base_url(entry, spec, base_url) + operation["path"]
    path_params: ToolArguments = {}
    query_params: ToolArguments = {}
    request_headers = dict(headers)
    body: object | None = None
    known_fields: set[str] = set()
    body_fields: ToolArguments = {}

    for param in target.params:
        if param.field_name not in arguments:
            continue
        known_fields.add(param.field_name)
        value = arguments[param.field_name]
        if param.location == "path":
            path_params[param.argument_name] = value
        elif param.location == "query":
            query_params[param.argument_name] = value
        elif param.location == "header":
            request_headers[param.argument_name] = str(value)
        elif param.location == "body":
            if param.argument_name == "body" and param.field_name == "body":
                body = value
            else:
                body_fields[param.argument_name] = value

    unknown = {key: value for key, value in arguments.items() if key not in known_fields}
    request_body_schema = operation.get("request_body_schema")
    if body is None and body_fields:
        body = dict(body_fields)
    if unknown:
        if isinstance(request_body_schema, dict) and request_body_schema.get("type") == "object" and body is None:
            body = {}
        if isinstance(body, dict):
            body.update(unknown)
        else:
            joined = ", ".join(sorted(unknown))
            raise CallError(f"Unknown arguments for '{'.'.join(target.cli_path)}': {joined}")

    try:
        request_url = request_url.format(**path_params)
    except KeyError as exc:
        raise CallError(f"Missing path argument: {exc.args[0]}") from exc

    try:
        response = httpx.request(
            method=operation["method"].upper(),
            url=request_url,
            params=query_params or None,
            headers=request_headers or None,
            json=body,
            timeout=60,
        )
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        detail = exc.response.text.strip()
        if detail:
            raise CallError(f"OpenAPI request failed: {exc.response.status_code} {detail}") from exc
        raise CallError(f"OpenAPI request failed: {exc.response.status_code}") from exc
    except Exception as exc:
        raise CallError(f"OpenAPI request failed: {exc}") from exc

    if not response.content:
        return None
    try:
        return response.json()
    except ValueError:
        return response.text


def _invoke_openapi_target(
    state: CallState,
    target: TargetDef,
    arguments: ToolArguments,
    headers: dict[str, str],
    base_url: str | None,
) -> object:
    if target.openapi_entry is None or target.openapi_operation is None:
        raise CallError("OpenAPI target is missing spec metadata")
    spec = ToolCallSpec.from_parts(
        namespace=target.openapi_entry.name,
        toolset=target.cli_path[1] if len(target.cli_path) > 2 else "",
        tool_name=target.openapi_operation["name"],
        infra_type=_sdk_kind(target.openapi_entry),
    )

    def _invoke(**kwargs: object) -> object:
        return _invoke_openapi(
            state,
            target,
            kwargs,
            base_url=base_url,
            headers=headers,
        )

    return run_sync_tool_call(
        spec,
        _invoke,
        (),
        arguments,
        is_async=False,
    )


def _invoke_mcp(
    target: TargetDef,
    arguments: ToolArguments,
    headers: dict[str, str],
) -> object:
    if target.mcp_entry is None or not target.mcp_tool_name:
        raise CallError("MCP target is missing tool metadata")
    entry = target.mcp_entry
    if headers:
        if entry.transport.lower().replace("_", "-") == "stdio":
            raise CallError("--header is only supported for HTTP-based MCP transports")
        entry = entry.model_copy(update={"headers": {**entry.headers, **headers}})
    try:
        return call_tool_sync(entry, target.mcp_tool_name, arguments)
    except Exception as exc:
        raise CallError(f"MCP call failed: {exc}") from exc


def _invoke_mcp_target(
    state: CallState,
    target: TargetDef,
    arguments: ToolArguments,
    headers: dict[str, str],
    _base_url: str | None,
) -> object:
    if target.mcp_entry is None or not target.mcp_tool_name:
        raise CallError("MCP target is missing tool metadata")
    spec = ToolCallSpec.from_parts(
        namespace=target.mcp_entry.name,
        tool_name=target.mcp_tool_name,
        infra_type="mcp",
    )

    def _invoke(**kwargs: object) -> object:
        if state.session_context is not None:
            entry = _effective_mcp_entry(target.mcp_entry, headers)
            try:
                return run_sync(
                    state.session_context.call_mcp_tool(
                        entry.name,
                        entry,
                        target.mcp_tool_name,
                        kwargs,
                    )
                )
            except Exception as exc:
                raise CallError(f"MCP call failed: {exc}") from exc
        return _invoke_mcp(target, kwargs, headers)

    return run_sync_tool_call(
        spec,
        _invoke,
        (),
        arguments,
        is_async=False,
    )


def _effective_mcp_entry(entry: McpInfra, headers: dict[str, str]) -> McpInfra:
    if not headers:
        return entry
    if entry.transport.lower().replace("_", "-") == "stdio":
        raise CallError("--header is only supported for HTTP-based MCP transports")
    return entry.model_copy(update={"headers": {**entry.headers, **headers}})


def _mcp_entry_for_path(state: CallState, path_parts: list[str]) -> tuple[str, McpInfra] | None:
    if not path_parts:
        return None
    namespace, _remaining = _split_target_path(state, path_parts)
    infra_type, entry = _namespace_infra_entry(state, namespace)
    if infra_type != "mcp" or not isinstance(entry, McpInfra):
        return None
    return namespace, entry


def _to_jsonable(value: object) -> JsonValue:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _to_jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_to_jsonable(item) for item in value]
    if isinstance(value, BaseModel):
        return _to_jsonable(value.model_dump())
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        return _to_jsonable(model_dump())
    return str(value)


def _render_node(node: NodeDef) -> str:
    lines: list[str] = []
    title = ".".join(node.path) if node.path else "root"
    lines.append(f"Target: {title}")
    if node.description:
        lines.append(node.description)
    if node.callable_target is not None and node.kind != "root":
        lines.append("Direct call available.")
    if not node.children:
        lines.append("No child targets.")
        return "\n".join(lines)
    lines.append("")
    lines.append("Children:")
    for child in node.children:
        label = child.kind
        if child.callable:
            label = f"{label}, callable"
        line = f"  {child.name:<20} {label}"
        if child.description:
            line = f"{line}  {child.description}"
        lines.append(line)
    return "\n".join(lines)


def _print_json(value: object) -> None:
    console.print(json.dumps(_to_jsonable(value), ensure_ascii=False, indent=2), markup=False)


def _normalize_path_parts(path_parts: list[str]) -> list[str]:
    if len(path_parts) == 1 and "." in path_parts[0]:
        return [part for part in path_parts[0].split(".") if part]
    return path_parts


def _load_state(infra_path: Path) -> CallState:
    infra = load_infra(infra_path)
    registry = Registry()
    load_all(infra, registry=registry)
    return CallState(infra_path=infra_path, infra=infra, registry=registry)


@contextmanager
def _call_context(state: CallState):
    previous_infra = os.environ.get("MTP_INFRA")
    previous_infra_path = os.environ.get("MTP_INFRA_PATH")
    token = set_context_registry(state.registry)
    os.environ["MTP_INFRA"] = str(state.infra_path)
    os.environ["MTP_INFRA_PATH"] = str(state.infra_path)
    try:
        yield
    finally:
        reset_context_registry(token)
        if previous_infra is None:
            os.environ.pop("MTP_INFRA", None)
        else:
            os.environ["MTP_INFRA"] = previous_infra
        if previous_infra_path is None:
            os.environ.pop("MTP_INFRA_PATH", None)
        else:
            os.environ["MTP_INFRA_PATH"] = previous_infra_path


def _callable_target_from_result(result: ResolveResult) -> TargetDef:
    target = result.target or (result.node.callable_target if result.node is not None else None)
    if target is not None:
        return target
    if result.node is not None:
        path = ".".join(result.node.path)
        if path:
            raise CallError(f"Target '{path}' is not callable; use --list to inspect children.")
        raise CallError("Target is not callable; use --list to inspect children.")
    raise CallError("Target is not callable")


def _render_resolve_result(result: ResolveResult, *, mode: Literal["list", "help"]) -> str:
    if mode == "list":
        if result.node is not None:
            return _render_node(result.node)
        if result.target is not None:
            return _build_target_help_parser(result.target).format_help()
    if mode == "help":
        target = result.target or (result.node.callable_target if result.node is not None else None)
        if target is not None:
            return _build_target_help_parser(target).format_help()
        if result.node is not None:
            return _render_node(result.node)
    raise CallError("Target is not callable")


class CallPlanner:
    def __init__(self, state: CallState) -> None:
        self._state = state

    def _normalized_path(self, path_parts: tuple[str, ...] | list[str]) -> list[str]:
        return _normalize_path_parts(list(path_parts))

    def resolve(self, path_parts: tuple[str, ...] | list[str]) -> ResolveResult:
        return _resolve_target(self._state, self._normalized_path(path_parts))

    def render(self, path_parts: tuple[str, ...] | list[str], *, mode: Literal["list", "help"]) -> str:
        return _render_resolve_result(self.resolve(path_parts), mode=mode)

    def plan(self, request: CallRequest) -> ResolvedCall:
        normalized_path = tuple(self._normalized_path(request.path_parts))
        result = _resolve_target(self._state, list(normalized_path))
        target = _callable_target_from_result(result)
        target_parser = _build_target_help_parser(target)
        try:
            parsed_target = target_parser.parse_args(list(request.cli_args))
        except CallUsageError as exc:
            raise CallError(str(exc)) from exc
        base_arguments = _parse_json_arguments(request.json_payload)
        merged_arguments = _merge_arguments(target, base_arguments, parsed_target)
        _validate_required_arguments(target, merged_arguments)
        return ResolvedCall(
            target=target,
            arguments=merged_arguments,
            headers=dict(request.headers),
            base_url=request.base_url,
        )


class CallExecutor:
    def __init__(self, state: CallState) -> None:
        self._state = state

    def execute(self, call: ResolvedCall) -> object:
        return call.target.invoker(
            self._state,
            call.target,
            call.arguments,
            call.headers,
            call.base_url,
        )


def _registry_mcp_entry(state: CallState, request: CallRequest | tuple[str, ...] | list[str]) -> tuple[str, McpInfra, list[str]] | None:
    path_parts = request.path_parts if isinstance(request, CallRequest) else tuple(request)
    normalized_path = _normalize_path_parts(list(path_parts))
    match = _mcp_entry_for_path(state, normalized_path)
    if match is None:
        return None
    namespace, entry = match
    return namespace, entry, normalized_path


def _render_registry_request(
    state: CallState,
    path_parts: tuple[str, ...] | list[str],
    *,
    mode: Literal["list", "help"],
    headers: dict[str, str],
) -> str:
    mcp_match = _registry_mcp_entry(state, path_parts)
    if mcp_match is None:
        return CallPlanner(state).render(path_parts, mode=mode)

    namespace, entry, normalized_path = mcp_match
    effective_entry = _effective_mcp_entry(entry, headers)
    planner = CallPlanner(state)

    if state.session_context is not None:
        try:
            state.mcp_tools[namespace] = run_sync(
                state.session_context.list_mcp_tools(namespace, effective_entry)
            )
        except Exception as exc:
            raise CallError(f"Failed to load MCP tools for '{namespace}': {exc}") from exc
        return planner.render(tuple(normalized_path), mode=mode)

    async def _run_render(client) -> str:
        state.mcp_tools[namespace] = await client.list_tools()
        return planner.render(tuple(normalized_path), mode=mode)

    return with_session_sync(effective_entry, _run_render)


def _execute_registry_request(state: CallState, request: CallRequest) -> object:
    mcp_match = _registry_mcp_entry(state, request)
    if mcp_match is None:
        resolved_call = CallPlanner(state).plan(request)
        return CallExecutor(state).execute(resolved_call)

    namespace, entry, normalized_path = mcp_match
    effective_entry = _effective_mcp_entry(entry, request.headers)
    planner = CallPlanner(state)
    normalized_request = request.model_copy(update={"path_parts": tuple(normalized_path)})

    if state.session_context is not None:
        try:
            state.mcp_tools[namespace] = run_sync(
                state.session_context.list_mcp_tools(namespace, effective_entry)
            )
        except Exception as exc:
            raise CallError(f"Failed to load MCP tools for '{namespace}': {exc}") from exc
        resolved_call = planner.plan(normalized_request)
        return CallExecutor(state).execute(resolved_call)

    async def _run_call(client) -> object:
        state.mcp_tools[namespace] = await client.list_tools()
        resolved_call = planner.plan(normalized_request)
        tool_name = resolved_call.target.mcp_tool_name
        if tool_name is None:
            raise CallError("MCP target is missing tool metadata")

        async def _invoke(**kwargs: object) -> object:
            return await client.call_tool(tool_name, kwargs)

        return await run_async_tool_call(
            ToolCallSpec.from_parts(
                namespace=effective_entry.name,
                tool_name=tool_name,
                infra_type="mcp",
            ),
            _invoke,
            (),
            resolved_call.arguments,
            is_async=True,
        )

    return with_session_sync(effective_entry, _run_call)


def _remote_api_endpoint(api_url: str, route: str) -> str:
    return f"{_api_base_url(api_url)}{route}"


def _remote_api_post(api_url: str, route: str, payload: BaseModel) -> JsonObject:
    endpoint = _remote_api_endpoint(api_url, route)
    try:
        response = httpx.post(endpoint, json=payload.model_dump(), timeout=60)
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        detail = exc.response.text.strip()
        if detail:
            raise CallError(f"Remote API request failed: {exc.response.status_code} {detail}") from exc
        raise CallError(f"Remote API request failed: {exc.response.status_code}") from exc
    except httpx.HTTPError as exc:
        raise CallError(f"Remote API request failed: {exc}") from exc
    try:
        data = response.json()
    except ValueError as exc:
        raise CallError("Remote API returned invalid JSON") from exc
    if not isinstance(data, dict):
        raise CallError("Remote API returned invalid response payload")
    return data


def _remote_api_render(
    api_url: str,
    *,
    session_id: str,
    path_parts: list[str],
    mode: Literal["list", "help"],
    headers: dict[str, str],
) -> str:
    data = _remote_api_post(
        api_url,
        "/tool_resolve",
        ToolResolveRequest(session_id=session_id, path_parts=path_parts, mode=mode, headers=headers),
    )
    content = data.get("content")
    if not isinstance(content, str):
        raise CallError("Remote API returned invalid resolve payload")
    return content


def _remote_api_invoke(api_url: str, request: CallRequest) -> object:
    if request.session_id is None:
        raise CallError("--session is required with --api-url")
    data = _remote_api_post(
        api_url,
        "/tool_call",
        ToolCallRequest(
            session_id=request.session_id,
            path_parts=list(request.path_parts),
            json_payload=request.json_payload,
            cli_args=list(request.cli_args),
            headers=request.headers,
            base_url=request.base_url,
        ),
    )
    return data.get("result")


def _call_impl(raw_args: list[str]) -> None:
    pre_parser = _build_pre_parser()
    try:
        pre_args, unknown = pre_parser.parse_known_args(raw_args)
    except CallUsageError as exc:
        raise CallError(str(exc)) from exc

    if not pre_args.path_parts and pre_args.show_help and not pre_args.api_url and not pre_args.mcp_url:
        console.print(_build_root_help_parser().format_help(), markup=False)
        return

    _parse_json_arguments(pre_args.json_payload)
    headers = _parse_headers(pre_args.header)
    path_parts = _normalize_path_parts(list(pre_args.path_parts))
    if pre_args.session_id and not pre_args.api_url:
        raise CallError("Cannot use --session without --api-url")
    request = CallRequest(
        path_parts=tuple(path_parts),
        json_payload=pre_args.json_payload,
        cli_args=tuple(unknown),
        headers=headers,
        base_url=pre_args.base_url,
        session_id=pre_args.session_id,
    )
    if pre_args.api_url:
        if pre_args.infra or pre_args.use_global or pre_args.mcp_url:
            raise CallError("Cannot combine --api-url with --infra, --global, or --mcp-url")
        if not pre_args.session_id:
            raise CallError("--session is required with --api-url")
        if pre_args.list_commands:
            console.print(
                _remote_api_render(
                    pre_args.api_url,
                    session_id=pre_args.session_id,
                    path_parts=path_parts,
                    mode="list",
                    headers=headers,
                ),
                markup=False,
            )
            return
        if pre_args.show_help:
            console.print(
                _remote_api_render(
                    pre_args.api_url,
                    session_id=pre_args.session_id,
                    path_parts=path_parts,
                    mode="help",
                    headers=headers,
                ),
                markup=False,
            )
            return
        _print_json(_remote_api_invoke(pre_args.api_url, request))
        return

    if pre_args.mcp_url:
        if pre_args.infra or pre_args.use_global:
            raise CallError("Cannot combine --mcp-url with --infra or --global")
        entry = McpInfra(
            type="mcp",
            name="mcp",
            transport="streamable-http",
            url=pre_args.mcp_url,
        )
        effective_entry = _effective_mcp_entry(entry, headers)

        async def _run_direct_mcp_call(client) -> None:
            tools = await client.list_tools()
            result = _resolve_direct_mcp_target(path_parts, tools, effective_entry)
            if pre_args.list_commands:
                if result.node is not None:
                    console.print(_render_node(result.node), markup=False)
                    return
                if result.target is not None:
                    console.print(_build_target_help_parser(result.target).format_help(), markup=False)
                    return
            if pre_args.show_help:
                target = result.target or (result.node.callable_target if result.node is not None else None)
                if target is not None:
                    console.print(_build_target_help_parser(target).format_help(), markup=False)
                    return
                if result.node is not None:
                    console.print(_render_node(result.node), markup=False)
                    return
            target = result.target or (result.node.callable_target if result.node is not None else None)
            if target is None:
                if result.node is not None:
                    raise CallError("Target is not callable; use --list to inspect children.")
                raise CallError("Target is not callable")

            target_parser = _build_target_help_parser(target)
            try:
                parsed_target = target_parser.parse_args(unknown)
            except CallUsageError as exc:
                raise CallError(str(exc)) from exc
            merged_arguments = _merge_arguments(target, _parse_json_arguments(pre_args.json_payload), parsed_target)
            _validate_required_arguments(target, merged_arguments)
            _print_json(await client.call_tool(target.mcp_tool_name, merged_arguments))

        with_session_sync(effective_entry, _run_direct_mcp_call)
        return

    infra_path = resolve_infra_path(None, Path(pre_args.infra) if pre_args.infra else None, bool(pre_args.use_global))
    state = _load_state(infra_path)

    with _call_context(state):
        if pre_args.list_commands:
            console.print(_render_registry_request(state, request.path_parts, mode="list", headers=headers), markup=False)
            return
        if pre_args.show_help:
            console.print(_render_registry_request(state, request.path_parts, mode="help", headers=headers), markup=False)
            return
        _print_json(_execute_registry_request(state, request))


def call(ctx: typer.Context) -> None:
    try:
        _call_impl(list(ctx.args))
    except CallError as exc:
        fail(str(exc))


def register(app: typer.Typer) -> None:
    app.command(
        "call",
        add_help_option=False,
        context_settings={
            "allow_extra_args": True,
            "ignore_unknown_options": True,
            "help_option_names": [],
        },
    )(call)


__all__ = ["call", "register"]
