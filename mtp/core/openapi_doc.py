"""OpenAPI spec parsing and documentation generation.

This module handles loading, parsing, and generating documentation from OpenAPI
(and gRPC) specifications.  Extracted from docgen.py to keep that module focused
on manual/MCP documentation and the combined_docs entry point.
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import TypeAlias

from typing_extensions import TypedDict
from urllib.parse import urlparse
from urllib.request import url2pathname

import httpx
import yaml
from pydantic import BaseModel, ConfigDict

from mtp.core.markdown import md_code as _md_code
from mtp.infra.models import InfraManager, OpenApiInfra, load_infra
from .utils import find_openapi_spec_file

__all__ = [
    "InfraToolDoc",
    "openapi_list_namespaces",
    "openapi_list_toolsets",
    "openapi_list_tools",
    "openapi_docs",
    "infer_sdk_type",
    "openapi_tool_docs",
]

OpenApiObject: TypeAlias = dict[str, object]


class OpenApiParameterDef(TypedDict):
    name: str
    location: str
    required: bool
    description: str
    schema: OpenApiObject


class OpenApiOperationDoc(TypedDict):
    name: str
    method: str
    path: str
    tags: list[str]
    summary: str
    description: str
    params: list[str]
    parameters: list[OpenApiParameterDef]
    request_body_schema: OpenApiObject | None
    request_body_required: bool


class InfraToolDoc(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    description: str | None = None
    signature: str | None = None
    toolset: str | None = None


def infer_sdk_type(entry: OpenApiInfra) -> str:
    source = entry.source or ""
    return "grpc" if source.lower().endswith(".proto") else "openapi"


_OPENAPI_SPEC_CACHE: dict[str, OpenApiObject] = {}


def _is_windows_path(source: str, scheme: str) -> bool:
    return len(scheme) == 1 and len(source) >= 3 and source[1] == ":" and source[2] in {"\\", "/"}


def _resolve_openapi_refs(spec: OpenApiObject) -> OpenApiObject:
    cloned = copy.deepcopy(spec)

    def _resolve(node: object, root: OpenApiObject, seen: set[str]) -> object:
        if isinstance(node, dict):
            ref = node.get("$ref")
            if isinstance(ref, str):
                if ref in seen or not ref.startswith("#/"):
                    return node
                target: object = root
                for part in ref[2:].split("/"):
                    if not isinstance(target, dict):
                        return node
                    target = target[part]
                return _resolve(copy.deepcopy(target), root, seen | {ref})
            return {key: _resolve(value, root, seen) for key, value in node.items()}
        if isinstance(node, list):
            return [_resolve(item, root, seen) for item in node]
        return node

    resolved = _resolve(cloned, cloned, set())
    if not isinstance(resolved, dict):
        raise ValueError("Resolved OpenAPI spec must be a JSON/YAML object")
    return resolved


def _parse_openapi_text(raw: str, suffix: str | None = None) -> OpenApiObject:
    text = raw.strip()
    if suffix and suffix.lower() == ".json":
        data = json.loads(text) if text else {}
    elif text.startswith("{") or text.startswith("["):
        data = json.loads(text)
    else:
        data = yaml.safe_load(text) or {}
    if not isinstance(data, dict):
        raise ValueError("OpenAPI spec must be a JSON/YAML object")
    return _resolve_openapi_refs(data)


def _load_openapi_spec(source: str) -> OpenApiObject:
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
        spec_path = find_openapi_spec_file(local_path) if local_path.is_dir() else local_path
        spec = _parse_openapi_text(spec_path.read_text(encoding="utf-8"), suffix=spec_path.suffix)
    elif not scheme or _is_windows_path(source, scheme):
        local_path = Path(source)
        spec_path = find_openapi_spec_file(local_path) if local_path.is_dir() else local_path
        spec = _parse_openapi_text(spec_path.read_text(encoding="utf-8"), suffix=spec_path.suffix)
    else:
        raise ValueError("source must be a URL (http/https) or file URL (file://...)")

    _OPENAPI_SPEC_CACHE[source] = spec
    return spec


def _openapi_tag_descriptions(spec: OpenApiObject) -> dict[str, str]:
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


def _collect_param_names(param_defs: list[OpenApiObject] | None) -> list[str]:
    names: list[str] = []
    for param in param_defs or []:
        if not isinstance(param, dict):
            continue
        name = param.get("name")
        if isinstance(name, str) and name:
            names.append(name)
    return names


def _collect_param_defs(param_defs: list[OpenApiObject] | None) -> list[OpenApiParameterDef]:
    params: list[OpenApiParameterDef] = []
    for param in param_defs or []:
        if not isinstance(param, dict):
            continue
        name = param.get("name")
        if not isinstance(name, str) or not name:
            continue
        schema = param.get("schema")
        if not isinstance(schema, dict):
            schema = {}
        params.append(
            {
                "name": name,
                "location": param.get("in") or "query",
                "required": bool(param.get("required")),
                "description": param.get("description") or "",
                "schema": schema,
            }
        )
    return params


def _request_body_param_defs(
    operation: OpenApiObject,
) -> tuple[list[OpenApiParameterDef], OpenApiObject | None, bool]:
    request_body = operation.get("requestBody")
    if not isinstance(request_body, dict):
        return [], None, False

    content = request_body.get("content")
    if not isinstance(content, dict):
        required = bool(request_body.get("required"))
        return (
            [
                {
                    "name": "body",
                    "location": "body",
                    "required": required,
                    "description": "Request body",
                    "schema": {},
                }
            ],
            {},
            required,
        )
    json_content = content.get("application/json")
    if not isinstance(json_content, dict):
        required = bool(request_body.get("required"))
        return (
            [
                {
                    "name": "body",
                    "location": "body",
                    "required": required,
                    "description": "Request body",
                    "schema": {},
                }
            ],
            {},
            required,
        )

    schema = json_content.get("schema")
    if not isinstance(schema, dict):
        required = bool(request_body.get("required"))
        return (
            [
                {
                    "name": "body",
                    "location": "body",
                    "required": required,
                    "description": "Request body",
                    "schema": {},
                }
            ],
            {},
            required,
        )

    required = bool(request_body.get("required"))
    if schema.get("type") == "object" and isinstance(schema.get("properties"), dict):
        required_props = set(schema.get("required") or [])
        params: list[OpenApiParameterDef] = []
        for name, prop_schema in schema["properties"].items():
            if not isinstance(prop_schema, dict):
                prop_schema = {}
            params.append(
                {
                    "name": name,
                    "location": "body",
                    "required": name in required_props,
                    "description": prop_schema.get("description") or "",
                    "schema": prop_schema,
                }
            )
        return params, schema, required

    return (
        [
            {
                "name": "body",
                "location": "body",
                "required": required,
                "description": "Request body",
                "schema": schema,
            }
        ],
        schema,
        required,
    )


def _iter_openapi_operations(spec: OpenApiObject) -> list[OpenApiOperationDoc]:
    operations: list[OpenApiOperationDoc] = []
    paths = spec.get("paths") or {}
    if not isinstance(paths, dict):
        return operations
    for path, item in paths.items():
        if not isinstance(item, dict):
            continue
        path_params = _collect_param_names(item.get("parameters"))
        path_param_defs = _collect_param_defs(item.get("parameters"))
        for method in ("get", "post", "put", "delete", "patch", "options", "head", "trace"):
            operation = item.get(method)
            if not isinstance(operation, dict):
                continue
            tags = operation.get("tags") or ["default"]
            if not isinstance(tags, list) or not tags:
                tags = ["default"]
            op_id = operation.get("operationId")
            if isinstance(op_id, str) and op_id:
                name = op_id
            else:
                name = _safe_identifier(f"{method}_{path.replace('{', '').replace('}', '')}")
            operation_param_defs = _collect_param_defs(operation.get("parameters"))
            op_params = path_params + _collect_param_names(operation.get("parameters"))
            body_param_defs, body_schema, body_required = _request_body_param_defs(operation)
            op_params.extend(param["name"] for param in body_param_defs)
            operations.append(
                {
                    "name": _safe_identifier(name),
                    "method": method,
                    "path": path,
                    "tags": [t for t in tags if isinstance(t, str) and t] or ["default"],
                    "summary": operation.get("summary") or "",
                    "description": operation.get("description") or "",
                    "params": op_params,
                    "parameters": [*path_param_defs, *operation_param_defs, *body_param_defs],
                    "request_body_schema": body_schema,
                    "request_body_required": body_required,
                }
            )
    return operations


def _operation_signature(name: str, params: list[str]) -> str:
    safe_params = [_safe_identifier(p) for p in params]
    args = ", ".join([p for p in safe_params if p])
    return f"def {name}({args})"


def openapi_tool_docs(entry: OpenApiInfra) -> list[InfraToolDoc]:
    if (entry.type or infer_sdk_type(entry)) != "openapi":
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
        entry_type = entry.type or infer_sdk_type(entry)
        if entry_type != "openapi":
            continue
        names.add(entry.name)
    return sorted(names)


def openapi_list_toolsets(namespace_name: str, infra: InfraManager | None = None) -> list[str]:
    entry = (infra or load_infra()).get(namespace_name)
    if not isinstance(entry, OpenApiInfra):
        return []
    if (entry.type or infer_sdk_type(entry)) != "openapi":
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
    if (entry.type or infer_sdk_type(entry)) != "openapi":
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
        if (entry.type or infer_sdk_type(entry)) != "openapi":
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
