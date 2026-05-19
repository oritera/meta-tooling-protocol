"""
Dynamic tool registration: validate, compile, register, persist, load.

Storage layout::

    ~/.mtp/tools/{namespace}/{tool_name}.py

Each file starts with a metadata comment:

    # mtp-dynamic-tool: {"namespace": "myns", "tool_name": "greet", "toolset": null}
"""

from __future__ import annotations

import ast
import json
import logging
from pathlib import Path
from typing import Any

from . import get_registry
from .models import MTP_ROOT
from .registry import Registry

__all__ = [
    "register_dynamic_tool",
    "unregister_dynamic_tool",
    "search_dynamic_tools",
    "load_dynamic_tools",
]

log = logging.getLogger(__name__)

DYNAMIC_TOOLS_DIR = MTP_ROOT / "tools"
_METADATA_PREFIX = "# mtp-dynamic-tool: "

_loaded: dict[object, set[str]] = {}


# ── validation / compilation ────────────────────────────────

def _validate_code(code: str) -> ast.Module:
    """Parse *code* and ensure it contains at least one top-level function def."""
    tree = ast.parse(code)
    has_func = any(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) for node in tree.body)
    if not has_func:
        raise ValueError("Code must contain at least one top-level function definition")
    return tree


def _find_first_func_name(tree: ast.Module) -> str:
    """Return the name of the first top-level function definition."""
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return node.name
    raise ValueError("No function definition found")


def _compile_function(code: str, func_name: str) -> Any:
    """Compile *code* and extract the function named *func_name*.

    The returned function's signature and docstring will be extracted
    by ``Registry.register_function`` via ``DocModel.from_function``.
    """
    compiled = compile(code, f"<dynamic:{func_name}>", "exec")
    namespace: dict[str, Any] = {}
    exec(compiled, namespace)  # noqa: S102
    func = namespace.get(func_name)
    if func is None or not callable(func):
        raise ValueError(f"Function '{func_name}' not found after exec")
    return func


# ── persistence ─────────────────────────────────────────────

def _tool_path(namespace: str, tool_name: str) -> Path:
    return DYNAMIC_TOOLS_DIR / namespace / f"{tool_name}.py"


def _persist_tool(code: str, namespace: str, tool_name: str, toolset: str | None) -> Path:
    """Write tool source to disk with metadata header."""
    meta = {"namespace": namespace, "tool_name": tool_name, "toolset": toolset}
    header = f"{_METADATA_PREFIX}{json.dumps(meta)}\n"
    path = _tool_path(namespace, tool_name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(header + code, encoding="utf-8")
    return path


def _remove_persisted(namespace: str, tool_name: str) -> bool:
    """Delete persisted tool file. Returns True if file existed."""
    path = _tool_path(namespace, tool_name)
    if path.exists():
        path.unlink()
        # Remove empty namespace directory
        try:
            path.parent.rmdir()
        except OSError:
            pass
        return True
    return False


def _parse_persisted_file(path: Path) -> tuple[dict[str, Any], str] | None:
    """Read a persisted tool file, returning (metadata, code) or None."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    if not text.startswith(_METADATA_PREFIX):
        return None
    first_newline = text.index("\n")
    meta_json = text[len(_METADATA_PREFIX):first_newline]
    code = text[first_newline + 1:]
    try:
        meta = json.loads(meta_json)
    except json.JSONDecodeError:
        return None
    return meta, code


# ── public API ──────────────────────────────────────────────

def register_dynamic_tool(
    code: str,
    *,
    namespace: str = "dynamic",
    toolset: str | None = None,
    name: str | None = None,
    persist: bool = True,
    registry: Registry | None = None,
) -> dict[str, Any]:
    """Validate, compile, register and optionally persist a dynamic tool.

    Returns dict with namespace, name, description, path.
    """
    tree = _validate_code(code)
    source_func_name = _find_first_func_name(tree)
    func = _compile_function(code, source_func_name)

    register_name = name or source_func_name
    reg = registry or get_registry()
    if toolset:
        reg.register_function(func, name=register_name, namespace=namespace, toolset=toolset)
    else:
        reg.register_function(func, name=register_name, namespace=namespace)

    docmodel = getattr(func, "__docmodel__", None)  # set by register_function above
    description = docmodel.description if docmodel else register_name

    path: str | None = None
    if persist:
        p = _persist_tool(code, namespace, register_name, toolset)
        path = str(p)

    return {
        "namespace": namespace,
        "name": register_name,
        "description": description,
        "path": path,
    }


def unregister_dynamic_tool(
    namespace: str,
    tool_name: str,
    *,
    toolset: str | None = None,
    registry: Registry | None = None,
) -> dict[str, Any]:
    """Remove a dynamic tool from registry and disk."""
    reg = registry or get_registry()
    if toolset:
        removed = reg.remove_tool(namespace, toolset, tool_name)
    else:
        removed = reg.remove_namespace_tool(namespace, tool_name)
    file_removed = _remove_persisted(namespace, tool_name)
    return {
        "namespace": namespace,
        "name": tool_name,
        "removed_from_registry": removed,
        "removed_from_disk": file_removed,
    }


def search_dynamic_tools(
    *,
    query: str | None = None,
    namespace: str | None = None,
    registry: Registry | None = None,
) -> list[dict[str, Any]]:
    """Search dynamic tools by name/description, optionally filtered by namespace."""
    reg = registry or get_registry()
    results: list[dict[str, Any]] = []
    q = query.lower() if query else None

    for ns_name in reg.list_namespaces():
        if namespace and ns_name != namespace:
            continue
        ns_model = reg.get_namespace(ns_name)
        if ns_model is None:
            continue

        # Namespace-level tools
        for t_name, t_model in ns_model.tools.items():
            if q and q not in t_name.lower() and q not in t_model.description.lower():
                continue
            results.append({
                "namespace": ns_name,
                "toolset": None,
                "name": t_name,
                "description": t_model.docmodel.get_short_description(),
            })

        # Toolset-level tools
        for ts_name, ts_model in ns_model.toolsets.items():
            for t_name, t_model in ts_model.tools.items():
                if q and q not in t_name.lower() and q not in t_model.description.lower():
                    continue
                results.append({
                    "namespace": ns_name,
                    "toolset": ts_name,
                    "name": t_name,
                    "description": t_model.docmodel.get_short_description(),
                })

    return results


def load_dynamic_tools(*, registry: Registry | None = None) -> list[str]:
    """Load all persisted dynamic tools from ~/.mtp/tools/ into the registry.

    Idempotent: uses ``_loaded`` dict keyed by registry id.
    """
    reg = registry or get_registry()
    registry_key: object = id(reg)

    loaded = _loaded.setdefault(registry_key, set())
    registered: list[str] = []

    if not DYNAMIC_TOOLS_DIR.exists():
        return registered

    for ns_dir in DYNAMIC_TOOLS_DIR.iterdir():
        if not ns_dir.is_dir():
            continue
        for tool_file in ns_dir.glob("*.py"):
            key = f"{ns_dir.name}.{tool_file.stem}"
            if key in loaded:
                registered.append(tool_file.stem)
                continue
            result = _parse_persisted_file(tool_file)
            if result is None:
                continue
            meta, code = result
            try:
                register_dynamic_tool(
                    code,
                    namespace=meta.get("namespace", ns_dir.name),
                    toolset=meta.get("toolset"),
                    name=meta.get("tool_name", tool_file.stem),
                    persist=False,
                    registry=reg,
                )
                loaded.add(key)
                registered.append(tool_file.stem)
            except Exception:
                log.warning("Failed to load dynamic tool %s", key, exc_info=True)

    return registered
