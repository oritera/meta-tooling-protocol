"""
Infra configuration and manager helpers (infra.yaml).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from .registry import (
    InfraConfig,
    OpenApiInfra,
    PythonInfra,
    McpInfra,
    CmdInfra,
    CmdTool,
    CmdToolEntry,
    InfraItem,
    InfraManager,
    Registry,
    load_infra,
    save_infra,
    REGISTRY_PATH_DEFAULT,
    resolve_infra_path,
    MTP_ROOT,
    registry as _default_registry,
)

__all__ = [
    "InfraConfig",
    "OpenApiInfra",
    "PythonInfra",
    "McpInfra",
    "CmdInfra",
    "CmdTool",
    "CmdToolEntry",
    "InfraItem",
    "InfraManager",
    "Registry",
    "load_infra",
    "save_infra",
    "REGISTRY_PATH_DEFAULT",
    "resolve_infra_path",
    "MTP_ROOT",
    "registry",
    "use_registry",
    "get_registry",
    "use_infra",
    "get_infra",
    "clear_overrides",
]

_DEFAULT_REGISTRY = _default_registry
registry: Registry = _DEFAULT_REGISTRY

_infra_override: InfraManager | None = None


def use_registry(new_registry: Registry | None) -> None:
    global registry
    registry = new_registry or _DEFAULT_REGISTRY



def get_registry() -> Registry:
    return registry



def use_infra(infra: InfraManager | None) -> None:
    global _infra_override
    _infra_override = infra


def get_infra() -> InfraManager:
    if _infra_override is not None:
        return _infra_override
    infra_file = _infra_file()
    return load_infra(infra_file) if infra_file else load_infra()


def clear_overrides() -> None:
    global registry, _infra_override
    registry = _DEFAULT_REGISTRY
    _infra_override = None



def _infra_file() -> Path | None:
    infra_path = os.getenv("MTP_INFRA") or os.getenv("MTP_INFRA_PATH")
    return Path(infra_path) if infra_path else None
