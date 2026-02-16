"""
Dynamic tool namespace entrypoint.

Usage:
    from mtp.tools import <namespace>
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path
from typing import Any

from mtp.core.python_tools import load_tools, name_module
from mtp.infra import get_infra, get_registry

__all__ = []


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


class _CmdNamespaceProxy:
    def __init__(self, entries, cmd_infra):
        self._tools = {}
        for entry in entries:
            tool_name = entry.name
            tool_fn = cmd_infra._run_cmd(entry)
            tool_fn.__name__ = str(tool_name)
            self._tools[str(tool_name)] = tool_fn
        self._default = None
        if len(self._tools) == 1:
            self._default = next(iter(self._tools.values()))

    def __call__(self, *args, **kwargs):
        if self._default is None:
            raise TypeError("Cmd namespace is not callable; select a tool.")
        return self._default(*args, **kwargs)

    def __getattr__(self, name: str):
        tool = self._tools.get(name)
        if tool is None:
            raise AttributeError(name)
        return tool

    def __dir__(self):
        return sorted(self._tools.keys())


class _McpProxy:
    def __init__(self, entry, call_tool_sync_fn):
        self._entry = entry
        self._call_tool_sync = call_tool_sync_fn

    def __call__(self, tool: str, arguments: dict | None = None):
        return self._call_tool_sync(self._entry, tool, arguments or {})

    def __getattr__(self, name: str):
        def _tool(**kwargs):
            return self._call_tool_sync(self._entry, name, kwargs)
        _tool.__name__ = name
        return _tool


def _builtin_tools_enabled() -> bool:
    import os
    value = os.getenv("MTP_REGISTER_BUILTIN_TOOLS", "0").strip().lower()
    return value not in {"0", "false", "no", "off"}


def __getattr__(name: str):
    if name.startswith("_"):
        raise AttributeError(name)

    # Check builtin tools first (flat functions), gated by env var.
    if _builtin_tools_enabled():
        from mtp.tools.builtins import BUILTIN_TOOLS
        if name in BUILTIN_TOOLS:
            return BUILTIN_TOOLS[name]

    registry = get_registry()
    ns_model = registry.get_namespace(name)
    if ns_model:
        return _NamespaceProxy(ns_model)

    infra_manager = get_infra()
    cmd_entries = infra_manager.cmd_entries()
    cmd_module = importlib.import_module("mtp.infra.cmd")

    # Check cmd tools
    cmd_namespace_entries = [entry for entry in cmd_entries if entry.namespace == name]
    if cmd_namespace_entries:
        return _CmdNamespaceProxy(cmd_namespace_entries, cmd_module)

    for entry in cmd_entries:
        if entry.name == name:
            tool_fn = cmd_module._run_cmd(entry)
            tool_fn.__name__ = entry.name
            return tool_fn

    # Check python tools
    for entry in infra_manager.python:
        if entry.name != name:
            continue
        load_tools(infra_manager)
        module_name = entry.module or name_module(entry.name)
        module = sys.modules.get(module_name)
        ns_name = getattr(module, "__namespace__", entry.name) if module else entry.name
        ns_model = registry.get_namespace(ns_name)
        if ns_model:
            return _NamespaceProxy(ns_model)
        if module is not None:
            return module

    # Check MCP tools
    for entry in infra_manager.mcps:
        if entry.name == name:
            from mtp.core.mcp_client import call_tool_sync as _call_tool_sync
            return _McpProxy(entry, _call_tool_sync)

    # Check SDK tools
    for entry in infra_manager.sdks:
        if entry.name == name:
            infra_file = _infra_file()
            sdk_root = (infra_file.parent / "sdks") if infra_file else (Path.home() / ".mtp" / "sdks")
            sdk_project_root = sdk_root / entry.name
            if sdk_project_root.exists():
                sdk_project_path = str(sdk_project_root)
                if sdk_project_path not in sys.path:
                    sys.path.insert(0, sdk_project_path)
            sdk_path = str(sdk_root)
            if sdk_path not in sys.path:
                sys.path.insert(0, sdk_path)
            module = importlib.import_module(entry.name)
            return module

    raise AttributeError(f"Tool '{name}' not found in mtp.tools")


def __dir__():
    registry = get_registry()
    infra_manager = get_infra()
    names = set(registry.list_namespaces())
    if _builtin_tools_enabled():
        from mtp.tools.builtins import BUILTIN_TOOLS
        names.update(BUILTIN_TOOLS.keys())
    names.update({entry.name for entry in infra_manager.python + infra_manager.mcps + infra_manager.sdks})
    for entry in infra_manager.cmd_entries():
        names.add(entry.namespace)
    return sorted(names)


def _infra_file() -> Path | None:
    import os

    infra_path = os.getenv("MTP_INFRA") or os.getenv("MTP_INFRA_PATH")
    return Path(infra_path) if infra_path else None
