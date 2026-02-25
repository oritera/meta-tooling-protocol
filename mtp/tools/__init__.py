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

from mtp.infra import get_registry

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

    def _resolve_default(self):
        """Return the single callable if namespace has exactly one tool."""
        ns = self._namespace
        # Single namespace-level tool
        if len(ns.tools) == 1 and not ns.toolsets:
            tool = next(iter(ns.tools.values()))
            return tool.func
        # Single toolset with a single tool matching the namespace name
        if not ns.tools and len(ns.toolsets) == 1:
            ts = next(iter(ns.toolsets.values()))
            if len(ts.tools) == 1:
                tool = next(iter(ts.tools.values()))
                return tool.func
        return None

    def __call__(self, *args, **kwargs):
        default = self._resolve_default()
        if default is None:
            raise TypeError(f"Namespace '{self._namespace.name}' is not callable; select a tool.")
        return default(*args, **kwargs)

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


def _infra_file() -> Path | None:
    import os

    infra_path = os.getenv("MTP_INFRA") or os.getenv("MTP_INFRA_PATH")
    return Path(infra_path) if infra_path else None


def _ensure_loaded() -> None:
    """Lazy-load infra.yaml into the registry on first access.

    Uses get_infra() to respect the MTP_INFRA env var.
    The underlying load_tools/load_cmds are individually idempotent.
    """
    from mtp.infra import get_infra
    from mtp.core.loader import load_all
    load_all(get_infra())


def _lookup(name: str, registry):
    """Try to resolve *name* from the registry. Returns the proxy or None."""
    # Registry namespace (covers Python + Cmd)
    ns_model = registry.get_namespace(name)
    if ns_model:
        return _NamespaceProxy(ns_model)

    # Registry MCP entry
    mcp_entry = registry.get_mcp_entry(name)
    if mcp_entry is not None:
        from mtp.core.mcp_client import call_tool_sync as _call_tool_sync
        return _McpProxy(mcp_entry, _call_tool_sync)

    # Registry SDK entry — import the generated SDK module
    sdk_entry = registry.get_sdk_entry(name)
    if sdk_entry is not None:
        infra_file = _infra_file()
        sdk_root = (infra_file.parent / "sdks") if infra_file else (Path.home() / ".mtp" / "sdks")
        sdk_project_root = sdk_root / sdk_entry.name
        if sdk_project_root.exists():
            sdk_project_path = str(sdk_project_root)
            if sdk_project_path not in sys.path:
                sys.path.insert(0, sdk_project_path)
        sdk_path = str(sdk_root)
        if sdk_path not in sys.path:
            sys.path.insert(0, sdk_path)
        module = importlib.import_module(sdk_entry.name)
        return module

    return None


def __getattr__(name: str):
    if name.startswith("_"):
        raise AttributeError(name)

    # 1. Builtin tools (env-gated)
    if _builtin_tools_enabled():
        from mtp.tools.builtins import BUILTIN_TOOLS
        if name in BUILTIN_TOOLS:
            return BUILTIN_TOOLS[name]

    registry = get_registry()

    # 2. Fast path: check registry (pre-loaded entries)
    result = _lookup(name, registry)
    if result is not None:
        return result

    # 3. Lazy-load infra.yaml → Registry and retry
    _ensure_loaded()
    registry = get_registry()
    result = _lookup(name, registry)
    if result is not None:
        return result

    raise AttributeError(f"Tool '{name}' not found in mtp.tools")


def __dir__():
    _ensure_loaded()
    registry = get_registry()
    names = set(registry.list_all_namespaces())
    if _builtin_tools_enabled():
        from mtp.tools.builtins import BUILTIN_TOOLS
        names.update(BUILTIN_TOOLS.keys())
    return sorted(names)
