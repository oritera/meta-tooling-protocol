"""
Dynamic tool namespace entrypoint.

Usage:
    from mtp.tools import <namespace>

All tools are resolved from the registry — MCP/SDK connections are
established at startup via ``load_all()``, not at access time.
"""

from __future__ import annotations

import inspect
from typing import Any

from mtp.core.aio import sync_variant
from mtp.infra import get_context_registry, get_registry
from mtp.infra.models import load_infra, resolve_infra_path

__all__ = []


def _namespace_has_tools(ns_model: object) -> bool:
    tools = getattr(ns_model, "tools", {})
    toolsets = getattr(ns_model, "toolsets", {})
    return bool(tools) or any(getattr(toolset, "tools", {}) for toolset in toolsets.values())


def _wrap_runtime_callable(fn: object) -> object:
    """Bridge async namespace/toolset exports for python_exec sync callers."""
    if inspect.iscoroutinefunction(fn):
        wrapped = sync_variant(fn, name=getattr(fn, "__name__", "tool"))  # type: ignore[arg-type]
        wrapped.__doc__ = getattr(fn, "__doc__", None)
        return wrapped
    return fn


class _ToolsetProxy:
    def __init__(self, toolset_model, *, infra_type: str = ""):
        self._toolset = toolset_model
        self._instance = None
        self._infra_type = infra_type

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
            bound = tool.func.__get__(instance, self._toolset.obj)
            return _wrap_runtime_callable(tool.wrap_callable(bound, infra_type=self._infra_type))
        return _wrap_runtime_callable(tool.wrap_callable(infra_type=self._infra_type))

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
            return _wrap_runtime_callable(tool.wrap_callable(infra_type=ns.infra_type or ""))
        # Single toolset with a single tool matching the namespace name
        if not ns.tools and len(ns.toolsets) == 1:
            ts = next(iter(ns.toolsets.values()))
            if len(ts.tools) == 1:
                tool = next(iter(ts.tools.values()))
                return getattr(_ToolsetProxy(ts, infra_type=ns.infra_type or ""), tool.name)
        return None

    def __call__(self, *args, **kwargs):
        default = self._resolve_default()
        if default is None:
            raise TypeError(f"Namespace '{self._namespace.name}' is not callable; select a tool.")
        return default(*args, **kwargs)

    def __getattr__(self, name: str):
        tool = self._namespace.tools.get(name)
        if tool is not None:
            return _wrap_runtime_callable(tool.wrap_callable(infra_type=self._namespace.infra_type or ""))
        toolset = self._namespace.toolsets.get(name)
        if toolset is not None:
            return _ToolsetProxy(toolset, infra_type=self._namespace.infra_type or "")
        # Fallthrough: search every toolset for the tool name. This lets
        # callers write `ns.tool_name` without having to know which toolset
        # it lives in, and avoids the `fs.fs.glob` stutter for single-toolset
        # namespaces.
        for ts in self._namespace.toolsets.values():
            if name in ts.tools:
                proxy = _ToolsetProxy(ts, infra_type=self._namespace.infra_type or "")
                return getattr(proxy, name)
        raise AttributeError(name)

    def __dir__(self):
        names = set(self._namespace.tools.keys()) | set(self._namespace.toolsets.keys())
        # Expose every toolset's tools at namespace level for discovery.
        for ts in self._namespace.toolsets.values():
            names |= set(ts.tools.keys())
        return sorted(names)


_infra_loaded: bool = False


def _ensure_loaded() -> None:
    """Lazy-load the resolved infra.yaml into the active registry on first access."""
    global _infra_loaded
    if _infra_loaded:
        return
    if get_context_registry() is not None:
        return
    from mtp.core.loader import load_all

    registry = get_registry()
    infra_path = resolve_infra_path()
    load_all(load_infra(infra_path), registry=registry)
    _infra_loaded = True


def __getattr__(name: str):
    if name.startswith("_"):
        raise AttributeError(name)

    registry = get_registry()

    # 1. Fast path: check registry (pre-loaded entries)
    ns_model = registry.get_namespace(name)
    if ns_model is not None and _namespace_has_tools(ns_model):
        return _NamespaceProxy(ns_model)

    # 2. Lazy-load infra.yaml → Registry and retry
    _ensure_loaded()
    ns_model = get_registry().get_namespace(name)
    if ns_model is not None and _namespace_has_tools(ns_model):
        return _NamespaceProxy(ns_model)

    raise AttributeError(f"Tool '{name}' not found in mtp.tools")


def __dir__():
    _ensure_loaded()
    registry = get_registry()
    return sorted(
        name
        for name in registry.list_namespaces()
        if _namespace_has_tools(registry.get_namespace(name))
    )
