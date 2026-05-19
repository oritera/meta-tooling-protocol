"""Adapters for integrating MTP with other frameworks."""

from __future__ import annotations

from .help import exec_description, tool_descriptions

try:
    from .api import APIAdapter
except ImportError:  # optional dependency
    APIAdapter = None  # type: ignore

try:
    from .mcp_server import MCPAdapter
except ImportError:  # optional dependency
    MCPAdapter = None  # type: ignore

try:
    from .pydantic_adapter import PydanticAdapter
except ImportError:  # optional dependency
    PydanticAdapter = None  # type: ignore

__all__ = [
    "APIAdapter",
    "MCPAdapter",
    "PydanticAdapter",
    "exec_description",
    "tool_descriptions",
]
