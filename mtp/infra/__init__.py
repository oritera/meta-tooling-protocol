"""
Infra configuration and manager helpers (infra.yaml).
"""

from __future__ import annotations

import os
from contextvars import ContextVar, Token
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
    "set_context_registry",
    "reset_context_registry",
    "use_infra",
    "get_infra",
    "clear_overrides",
]

_DEFAULT_REGISTRY = _default_registry
registry: Registry = _DEFAULT_REGISTRY

_infra_override: InfraManager | None = None

# ── Per-context registry (async-safe, workspace isolation) ─────────────
_context_registry: ContextVar[Registry | None] = ContextVar(
    "mtp_context_registry", default=None,
)


def set_context_registry(reg: Registry) -> Token:
    """Activate *reg* as the registry for the current async context."""
    return _context_registry.set(reg)


def reset_context_registry(token: Token) -> None:
    """Restore the previous context registry."""
    _context_registry.reset(token)


def use_registry(new_registry: Registry | None) -> None:
    global registry
    registry = new_registry or _DEFAULT_REGISTRY


def get_registry() -> Registry:
    """Return the active registry: context-local first, then global."""
    ctx = _context_registry.get()
    if ctx is not None:
        return ctx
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
