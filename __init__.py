"""
Tooling - minimal Python runtime for APG.
"""

from .core import (
    BlockingInput,
    BlockingOutput,
    InstanceStatus,
    Traceback,
    TracebackFrame,
    Instance,
    get_instance,
    set_instance,
    clear_instance,
    ensure_instance,
    new_instance,
    close_instance,
    get_global_heap,
    heap_get,
    heap_set,
    heap_delete,
    heap_keys,
    heap_clear,
    heap_release,
    heap_lock,
    heap_try_lock,
    help_doc,
    gendoc,
    mcp_api_doc,
    mtp_doc,
    runtime_doc,
    infra_doc,
    exec_doc,
)
from .help import exec_description, tool_descriptions
from .pydantic_tooling import PydanticTooling

try:
    from .langchain import LangchainTooling
except Exception:  # optional dependency
    LangchainTooling = None  # type: ignore

try:
    from .api import APITooling
except Exception:  # optional dependency
    APITooling = None  # type: ignore

try:
    from .mcp_tooling import MCPTooling
except Exception:  # optional dependency
    MCPTooling = None  # type: ignore

__all__ = [
    "BlockingInput",
    "BlockingOutput",
    "InstanceStatus",
    "Traceback",
    "TracebackFrame",
    "Instance",
    "get_instance",
    "set_instance",
    "clear_instance",
    "ensure_instance",
    "new_instance",
    "close_instance",
    "get_global_heap",
    "heap_get",
    "heap_set",
    "heap_delete",
    "heap_keys",
    "heap_clear",
    "heap_release",
    "heap_lock",
    "heap_try_lock",
    "help_doc",
    "gendoc",
    "mcp_api_doc",
    "mtp_doc",
    "runtime_doc",
    "infra_doc",
    "exec_doc",
    "exec_description",
    "tool_descriptions",
    "PydanticTooling",
    "LangchainTooling",
    "MCPTooling",
    "APITooling",
]
