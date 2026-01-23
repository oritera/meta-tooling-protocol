"""
MTP - minimal Python runtime for APG.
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
    McpEntry,
    PythonEntry,
    CmdEntry,
    mtp_root,
    load_tools,
    infra,
)
from .help import exec_description, tool_descriptions
from .pydantic_adapter import PydanticAdapter

try:
    from .langchain import LangchainAdapter
except Exception:  # optional dependency
    LangchainAdapter = None  # type: ignore

try:
    from .api import APIAdapter
except Exception:  # optional dependency
    APIAdapter = None  # type: ignore

try:
    from .mcp_server import MCPServer
except Exception:  # optional dependency
    MCPServer = None  # type: ignore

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
    "McpEntry",
    "PythonEntry",
    "CmdEntry",
    "mtp_root",
    "load_tools",
    "infra",
    "exec_description",
    "tool_descriptions",
    "PydanticAdapter",
    "LangchainAdapter",
    "MCPServer",
    "APIAdapter",
]
