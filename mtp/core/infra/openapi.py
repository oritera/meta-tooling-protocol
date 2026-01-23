"""
OpenAPI/gRPC infra helpers.
"""

from __future__ import annotations

from typing import Any

from ..docgen import (
    docs as _docs,
    list_namespaces as _list_namespaces,
    list_toolsets as _list_toolsets,
    list_tools as _list_tools,
)
from ..registry import InfraRegistry

__all__ = [
    "list_namespaces",
    "list_toolsets",
    "list_tools",
    "docs",
]


def list_namespaces(registry: InfraRegistry | None = None) -> list[str]:
    return _list_namespaces(generator="openapi", registry=registry)


def list_toolsets(namespace: str, registry: InfraRegistry | None = None) -> list[str]:
    return _list_toolsets(namespace, generator="openapi", registry=registry)


def list_tools(namespace: str, toolset: str, registry: InfraRegistry | None = None) -> list[str]:
    return _list_tools(namespace, toolset, generator="openapi", registry=registry)


def docs(
    namespace: str | None = None,
    toolset: str | None = None,
    tool: str | None = None,
    registry: InfraRegistry | None = None,
) -> str:
    return _docs(namespace=namespace, toolset=toolset, tool=tool, generator="openapi", registry=registry)
