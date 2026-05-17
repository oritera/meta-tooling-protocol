"""Shared dynamic value aliases for MTP."""

from __future__ import annotations

from enum import StrEnum
from typing import TypeAlias

JsonScalar: TypeAlias = str | int | float | bool | None
JsonObject: TypeAlias = dict[str, object]
JsonArray: TypeAlias = list[object]
JsonValue: TypeAlias = JsonScalar | JsonObject | JsonArray

class InfraType(StrEnum):
    PYTHON = "python"
    MCP = "mcp"
    OPENAPI = "openapi"
    GRPC = "grpc"
    CMD = "cmd"
    NONE = ""

ToolArgument: TypeAlias = object
ToolArguments: TypeAlias = dict[str, ToolArgument]
ToolResult: TypeAlias = object
