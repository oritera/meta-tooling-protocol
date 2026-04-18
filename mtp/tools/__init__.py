"""
Dynamic tool namespace entrypoint.

Usage:
    from mtp.tools import <namespace>
"""

from __future__ import annotations

import importlib
import inspect
import sys
from pathlib import Path
from typing import Any

from mtp.core.aio import sync_variant
from mtp.infra import get_registry
from mtp.infra.models import load_infra, resolve_infra_path
from mtp.runtime.runtime import ToolCallSpec, run_sync_tool_call

__all__ = []

_TOP_LEVEL_TOOL_EXPORTS: dict[str, tuple[str, str]] = {
    "submit_checkpoint": ("intent_claw.tools.checkpoint", "submit_checkpoint"),
    "evaluation": ("intent_claw.tools.checkpoint", "evaluation"),
    "eval_decision": ("intent_claw.tools.checkpoint", "eval_decision"),
    "submit_report": ("intent_claw.tools.report", "submit_report"),
}


def _wrap_top_level_tool(fn: object) -> object:
    """Mirror runtime builtins so imported async tools also work without await."""
    if not inspect.iscoroutinefunction(fn):
        return fn

    wrapped = sync_variant(fn, name=getattr(fn, "__name__", "tool"))  # type: ignore[arg-type]
    wrapped.__doc__ = getattr(fn, "__doc__", None)
    return wrapped


def _wrap_runtime_callable(fn: object) -> object:
    """Bridge async namespace/toolset exports for python_exec sync callers."""
    if inspect.iscoroutinefunction(fn):
        wrapped = sync_variant(fn, name=getattr(fn, "__name__", "tool"))  # type: ignore[arg-type]
        wrapped.__doc__ = getattr(fn, "__doc__", None)
        return wrapped
    return fn


def _lookup_top_level_tool(name: str):
    target = _TOP_LEVEL_TOOL_EXPORTS.get(name)
    if target is None:
        return None
    module_name, attr_name = target
    module = importlib.import_module(module_name)
    return _wrap_top_level_tool(getattr(module, attr_name))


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
        # Fallthrough: if namespace has exactly one toolset, delegate to it.
        # This avoids the `fs.fs.glob` stutter when namespace and toolset share a name.
        if len(self._namespace.toolsets) == 1 and not self._namespace.tools:
            sole_ts = next(iter(self._namespace.toolsets.values()))
            if name in sole_ts.tools:
                proxy = _ToolsetProxy(sole_ts, infra_type=self._namespace.infra_type or "")
                return getattr(proxy, name)
        raise AttributeError(name)

    def __dir__(self):
        names = set(self._namespace.tools.keys()) | set(self._namespace.toolsets.keys())
        # When there's a single toolset, also expose its tools at namespace level
        if len(self._namespace.toolsets) == 1 and not self._namespace.tools:
            sole_ts = next(iter(self._namespace.toolsets.values()))
            names |= set(sole_ts.tools.keys())
        return sorted(names)


class _McpProxy:
    def __init__(self, entry, call_tool_sync_fn):
        self._entry = entry
        self._call_tool_sync = call_tool_sync_fn

    def __call__(self, tool: str, arguments: dict | None = None):
        spec = ToolCallSpec.from_parts(
            namespace=self._entry.name,
            tool_name=tool,
            infra_type="mcp",
        )

        def _invoke(**kwargs):
            return self._call_tool_sync(self._entry, tool, kwargs)

        return run_sync_tool_call(
            spec,
            _invoke,
            (),
            dict(arguments or {}),
            is_async=False,
        )

    def __getattr__(self, name: str):
        def _tool(**kwargs):
            spec = ToolCallSpec.from_parts(
                namespace=self._entry.name,
                tool_name=name,
                infra_type="mcp",
            )

            def _invoke(**inner_kwargs):
                return self._call_tool_sync(self._entry, name, inner_kwargs)

            return run_sync_tool_call(
                spec,
                _invoke,
                (),
                kwargs,
                is_async=False,
            )
        _tool.__name__ = name
        return _tool


def _infra_file() -> Path | None:
    import os

    infra_path = os.getenv("MTP_INFRA") or os.getenv("MTP_INFRA_PATH")
    return Path(infra_path) if infra_path else None


def _ensure_loaded() -> None:
    """Lazy-load the resolved infra.yaml into the active registry on first access."""
    from mtp.core.loader import load_all

    registry = get_registry()
    infra_path = resolve_infra_path()
    load_all(load_infra(infra_path), registry=registry)


def _lookup(name: str, registry):
    """Try to resolve *name* from the registry. Returns the proxy or None."""
    ns_model = registry.get_namespace(name)
    if ns_model:
        if ns_model.infra_type == "mcp":
            entry = ns_model.infra_entry
            if entry is None:
                return None
            from mtp.core.mcp_client import call_tool_sync as _call_tool_sync
            return _McpProxy(entry, _call_tool_sync)
        if ns_model.infra_type in {"openapi", "grpc"}:
            entry = ns_model.infra_entry
            if entry is None:
                return None
            sdk_entry = entry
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
        return _NamespaceProxy(ns_model)

    return None


def __getattr__(name: str):
    if name.startswith("_"):
        raise AttributeError(name)

    exported = _lookup_top_level_tool(name)
    if exported is not None:
        return exported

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
    names = set(registry.list_namespaces()) | set(_TOP_LEVEL_TOOL_EXPORTS.keys())
    return sorted(names)
