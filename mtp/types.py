"""Shared dynamic value aliases for MTP."""

from __future__ import annotations

from typing import TypeAlias

JsonScalar: TypeAlias = str | int | float | bool | None
JsonObject: TypeAlias = dict[str, object]
JsonArray: TypeAlias = list[object]
JsonValue: TypeAlias = JsonScalar | JsonObject | JsonArray

ToolArgument: TypeAlias = object
ToolArguments: TypeAlias = dict[str, ToolArgument]
ToolResult: TypeAlias = object
