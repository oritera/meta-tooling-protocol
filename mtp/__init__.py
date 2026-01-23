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

def __getattr__(name: str):
    if name.startswith("_"):
        raise AttributeError(name)
    from types import ModuleType
    import importlib
    import os
    import sys
    from pathlib import Path

    from .core.registry import load_registry, mtp_root
    from .core.python_tools import load_tools, name_module
    from .core.infra import cmd as cmd_infra
    from .core.docgen import registry as doc_registry
    from .core.mcp_client import call_tool_sync

    infra_path = os.getenv("MTP_INFRA") or os.getenv("MTP_INFRA_PATH")
    infra_file = Path(infra_path) if infra_path else None
    registry = load_registry(infra_file) if infra_file else load_registry()

    for entry in registry.cmd:
        if entry.name == name:
            tool_fn = cmd_infra._run_cmd(entry)
            tool_fn.__name__ = entry.name
            globals()[name] = tool_fn
            return tool_fn

    for entry in registry.python:
        if entry.name != name:
            continue
        load_tools(registry)
        module_name = entry.module or name_module(entry.name)
        module = sys.modules.get(module_name)
        ns_name = getattr(module, "__namespace__", entry.name) if module else entry.name
        ns_model = doc_registry.get_namespace(ns_name)
        if ns_model:
            proxy = _NamespaceProxy(ns_model)
            globals()[name] = proxy
            return proxy
        if isinstance(module, ModuleType):
            globals()[name] = module
            return module

    for entry in registry.mcps:
        if entry.name == name:
            proxy = _McpProxy(entry, call_tool_sync)
            globals()[name] = proxy
            return proxy

    for entry in registry.sdks:
        if entry.name == name:
            sdk_root = (infra_file.parent / "sdks") if infra_file else (mtp_root() / "sdks")
            sdk_path = str(sdk_root)
            if sdk_path not in sys.path:
                sys.path.insert(0, sdk_path)
            module = importlib.import_module(entry.name)
            globals()[name] = module
            return module

    raise AttributeError(name)


def __dir__():
    import os
    from pathlib import Path
    from .core.registry import load_registry

    base = set(globals().keys())
    infra_path = os.getenv("MTP_INFRA") or os.getenv("MTP_INFRA_PATH")
    registry = load_registry(Path(infra_path)) if infra_path else load_registry()
    infra_names = {entry.name for entry in registry.cmd + registry.python + registry.mcps + registry.sdks}
    return sorted(base | infra_names)


class _ToolsetProxy:
    def __init__(self, toolset_model):
        self._toolset = toolset_model
        self._instance = None

    def _ensure_instance(self):
        if self._toolset.obj is None:
            return None
        if self._instance is None:
            self._instance = self._toolset.obj()
        return self._instance

    def __getattr__(self, name: str):
        tool = self._toolset.tools.get(name)
        if tool is None:
            raise AttributeError(name)
        instance = self._ensure_instance()
        if instance is not None and self._toolset.obj is not None:
            return tool.func.__get__(instance, self._toolset.obj)
        return tool.func

    def __dir__(self):
        return sorted(set(self._toolset.tools.keys()))


class _NamespaceProxy:
    def __init__(self, ns_model):
        self._namespace = ns_model

    def __getattr__(self, name: str):
        tool = self._namespace.tools.get(name)
        if tool is not None:
            return tool.func
        toolset = self._namespace.toolsets.get(name)
        if toolset is not None:
            return _ToolsetProxy(toolset)
        raise AttributeError(name)

    def __dir__(self):
        names = set(self._namespace.tools.keys()) | set(self._namespace.toolsets.keys())
        return sorted(names)


class _McpProxy:
    def __init__(self, entry, call_tool_sync):
        self._entry = entry
        self._call_tool_sync = call_tool_sync

    def __call__(self, tool: str, arguments: dict | None = None):
        return self._call_tool_sync(self._entry, tool, arguments or {})

    def __getattr__(self, name: str):
        def _tool(**kwargs):
            return self._call_tool_sync(self._entry, name, kwargs)
        _tool.__name__ = name
        return _tool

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
