"""
Dynamic loader for Python tool modules referenced in infra.yaml.
"""

from __future__ import annotations

from importlib import util as importlib_util
import inspect
from pathlib import Path
import sys
import types

from mtp.infra import get_registry, reset_context_registry, set_context_registry
from mtp.infra.models import InfraManager, PythonInfra, load_infra
from mtp.infra.registry import Registry

__all__ = [
    "load_tools",
    "resolve_path",
    "alias_path",
    "name_module",
    "import_module",
    "store_path",
]


def name_module(alias: str) -> str:
    safe = "".join(ch if ch.isalnum() or ch == "_" else "_" for ch in alias)
    return f"mtp_dynamic.{safe}"


def _module_name(entry: PythonInfra) -> str:
    if entry.module:
        return entry.module
    return name_module(entry.name)


def resolve_path(path_value: str | Path, *, base: Path | None = None) -> Path:
    path = Path(path_value)
    if not path.is_absolute():
        path = (base or Path.cwd()) / path
    return path.resolve()


def alias_path(path: Path) -> str:
    return path.stem if path.suffix else path.name


def store_path(path: Path, *, base: Path | None = None) -> str:
    base = base or Path.cwd()
    try:
        return str(path.relative_to(base))
    except ValueError:
        return str(path)


def import_module(path: Path, module_name: str, *, namespace_name: str | None = None) -> None:
    if not path.exists():
        raise FileNotFoundError(f"Python file not found: {path}")
    if path.is_dir():
        init_path = path / "__init__.py"
        if not init_path.exists():
            raise FileNotFoundError(f"Python package missing __init__.py: {path}")
        path = init_path
    if path.suffix.lower() != ".py":
        raise ValueError(f"Python file expected: {path}")
    _ensure_parent_packages(module_name)
    parent = str(path.parent)
    if parent not in sys.path:
        sys.path.insert(0, parent)
    if path.name == "__init__.py":
        spec = importlib_util.spec_from_file_location(
            module_name,
            str(path),
            submodule_search_locations=[str(path.parent)],
        )
    else:
        spec = importlib_util.spec_from_file_location(module_name, str(path))
    if spec is None or spec.loader is None:
        raise ImportError(f"Unable to import Python file: {path}")
    module = importlib_util.module_from_spec(spec)
    if namespace_name and not hasattr(module, "__namespace__"):  # set by @namespace decorator at import time
        module.__namespace__ = namespace_name
    sys.modules[module_name] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop(module_name, None)
        raise


def _register_existing_module(
    module: types.ModuleType,
    target: Registry,
    *,
    namespace_name: str | None = None,
) -> str:
    namespace_name = namespace_name or getattr(module, "__namespace__", "") or module.__name__
    target.register_namespace(namespace_name, module)

    module_toolset = getattr(module, "__toolset__", None)
    if module_toolset:
        target.register_toolset(namespace_name, module_toolset, None)

    for item in vars(module).values():
        if isinstance(item, type):
            tool_names = getattr(item, "__tools__", None)
            if not tool_names:
                continue
            item_namespace = getattr(item, "__namespace__", None) or namespace_name
            toolset_name = getattr(item, "__toolset_name__", None) or item.__name__
            target.register_toolset(item_namespace, toolset_name, item)
            for attr_name in tool_names:
                raw_attr = inspect.getattr_static(item, attr_name, None)
                if getattr(raw_attr, "__is_tool__", False):
                    tool_func = getattr(raw_attr, "_func", getattr(raw_attr, "_raw_tool_func", raw_attr))
                    target.register_tool(item_namespace, toolset_name, raw_attr.__tool_name__, tool_func)
            continue

        if callable(item) and getattr(item, "__is_tool__", False):
            tool_name = getattr(item, "__tool_name__", item.__name__)
            item_namespace = getattr(item, "__namespace_name__", None) or namespace_name
            item_toolset = getattr(item, "__toolset_name__", None) or module_toolset
            tool_func = getattr(item, "_raw_tool_func", item)
            if item_toolset:
                target.register_toolset(item_namespace, item_toolset, None)
                target.register_tool(item_namespace, item_toolset, tool_name, tool_func)
            else:
                target.register_namespace_tool(item_namespace, tool_name, tool_func)
    return namespace_name


def _ensure_parent_packages(module_name: str) -> None:
    parts = module_name.split(".")
    if len(parts) <= 1:
        return
    for idx in range(1, len(parts)):
        pkg_name = ".".join(parts[:idx])
        if pkg_name in sys.modules:
            continue
        pkg = types.ModuleType(pkg_name)
        pkg.__path__ = []
        sys.modules[pkg_name] = pkg


def load_tools(
    infra: InfraManager | None = None,
    *,
    registry: Registry | None = None,
    base: Path | None = None,
) -> list[str]:
    infra = infra or load_infra()
    loaded: list[str] = []
    target = registry or get_registry()

    token = None
    if registry is not None:
        token = set_context_registry(registry)
    try:
        for entry in infra.python:
            path = resolve_path(entry.path, base=base)
            if not path.exists():
                raise FileNotFoundError(f"Python tool '{entry.name}' not found: {path}")
            if path.is_dir():
                init_path = path / "__init__.py"
                if not init_path.exists():
                    raise FileNotFoundError(
                        f"Python package '{entry.name}' missing __init__.py: {path}"
                    )
                path = init_path
            if path.suffix.lower() != ".py":
                raise ValueError(f"Python tool '{entry.name}' must point to a .py file: {path}")
            module_name = _module_name(entry)
            if module_name in sys.modules:
                namespace_name = _register_existing_module(sys.modules[module_name], target)
                prefix = f"{module_name}."
                for loaded_name, loaded_module in list(sys.modules.items()):
                    if loaded_name.startswith(prefix) and isinstance(loaded_module, types.ModuleType):
                        _register_existing_module(
                            loaded_module,
                            target,
                            namespace_name=getattr(loaded_module, "__namespace__", None) or namespace_name,
                        )
                loaded.append(module_name)
                continue
            import_module(path, module_name, namespace_name=entry.name)
            loaded.append(module_name)
    finally:
        if token is not None:
            reset_context_registry(token)

    return loaded
