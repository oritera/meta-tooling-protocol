"""
Dynamic tool namespace entrypoint.

Usage:
    from mtp.tools import <namespace>

Resolves registered Python, Cmd, MCP, and OpenAPI SDK namespaces from the
active registry, lazy-loading ``infra.yaml`` on demand.
"""

from __future__ import annotations

import importlib
import inspect
from pathlib import Path
import sys

from mtp.core.aio import sync_variant
from mtp.infra import get_context_registry, get_registry
from mtp.infra.models import load_infra, resolve_infra_path

__all__ = []


def _namespace_available(ns_model: object) -> bool:
    if getattr(ns_model, "infra_type", None) in {"mcp", "openapi", "grpc"}:
        return getattr(ns_model, "infra_entry", None) is not None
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


class _McpProxy:
    """Lazy attribute proxy for MCP server namespaces."""

    def __init__(self, entry) -> None:
        self._entry = entry

    def _invoke(self, tool_name: str, arguments: dict[str, object]) -> object:
        from mtp.core.mcp_client import call_tool_sync
        from mtp.runtime.runtime import ToolCallSpec, run_sync_tool_call

        spec = ToolCallSpec.from_parts(
            namespace=self._entry.name,
            tool_name=tool_name,
            infra_type="mcp",
        )
        return run_sync_tool_call(
            spec,
            lambda **kwargs: call_tool_sync(self._entry, tool_name, kwargs),
            (),
            arguments,
            is_async=False,
        )

    def __call__(self, tool: str, arguments: dict[str, object] | None = None) -> object:
        return self._invoke(tool, dict(arguments or {}))

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(name)

        def _tool(**kwargs: object) -> object:
            return self._invoke(name, kwargs)

        _tool.__name__ = name
        return _tool


def _resolve_sdk_module(sdk_name: str):
    infra_path = resolve_infra_path()
    sdk_root = infra_path.parent / "sdks"
    for candidate in (sdk_root / sdk_name, sdk_root):
        if candidate.exists():
            candidate_str = str(candidate)
            if candidate_str not in sys.path:
                sys.path.insert(0, candidate_str)
    return importlib.import_module(sdk_name)


def _resolve_namespace(ns_model):
    infra_type = getattr(ns_model, "infra_type", None)
    entry = getattr(ns_model, "infra_entry", None)
    if infra_type == "mcp" and entry is not None:
        return _McpProxy(entry)
    if infra_type in {"openapi", "grpc"} and entry is not None:
        return _resolve_sdk_module(entry.name)
    return _NamespaceProxy(ns_model)


_loaded_infra_key: tuple[Path, float | None] | None = None


def _ensure_loaded() -> None:
    """Lazy-load the resolved infra.yaml into the active registry when path/mtime changes."""
    global _loaded_infra_key
    if get_context_registry() is not None:
        return
    infra_path = resolve_infra_path().resolve()
    mtime = infra_path.stat().st_mtime if infra_path.exists() else None
    key = (infra_path, mtime)
    if _loaded_infra_key == key:
        return

    from mtp.core.loader import load_all

    load_all(load_infra(infra_path), registry=get_registry(), base=infra_path.parent)
    _loaded_infra_key = key


def __getattr__(name: str):
    if name.startswith("_"):
        raise AttributeError(name)

    registry = get_registry()

    # 1. Fast path: check registry (pre-loaded entries)
    ns_model = registry.get_namespace(name)
    if ns_model is not None and _namespace_available(ns_model):
        return _resolve_namespace(ns_model)

    # 2. Lazy-load infra.yaml -> Registry and retry
    _ensure_loaded()
    ns_model = get_registry().get_namespace(name)
    if ns_model is not None and _namespace_available(ns_model):
        return _resolve_namespace(ns_model)

    raise AttributeError(f"Tool '{name}' not found in mtp.tools")


def __dir__():
    _ensure_loaded()
    registry = get_registry()
    return sorted(
        name
        for name in registry.list_namespaces()
        if _namespace_available(registry.get_namespace(name))
    )
