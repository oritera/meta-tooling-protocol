"""Adapters for integrating MTP with other frameworks."""

from __future__ import annotations

from .help import exec_description, tool_descriptions

try:
    from .api import APIAdapter
except Exception:  # optional dependency
    APIAdapter = None  # type: ignore

try:
    from .langchain import LangchainAdapter
except Exception:  # optional dependency
    LangchainAdapter = None  # type: ignore

try:
    from .mcp_server import MCPAdapter
except Exception:  # optional dependency
    MCPAdapter = None  # type: ignore

try:
    from .pydantic_adapter import PydanticAdapter
except Exception:  # optional dependency
    PydanticAdapter = None  # type: ignore

__all__ = [
    "APIAdapter",
    "LangchainAdapter",
    "MCPAdapter",
    "PydanticAdapter",
    "exec_description",
    "tool_descriptions",
]
