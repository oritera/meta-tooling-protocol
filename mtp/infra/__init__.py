"""
Infra configuration and manager helpers (infra.yaml).

Configuration models (InfraManager, McpInfra, etc.) live in ``mtp.infra.models``.
Tool hierarchy models (Registry, DocModel, etc.) live in ``mtp.infra.registry``.
This module provides runtime helpers: registry switching, context-local registries,
and infra overrides.
"""

from __future__ import annotations

from contextvars import ContextVar, Token

from .models import InfraManager, load_infra
from .registry import Registry, registry as _default_registry

__all__ = [
    "registry",
    "get_registry",
    "set_context_registry",
    "reset_context_registry",
    "get_infra",
]

_DEFAULT_REGISTRY = _default_registry
registry: Registry = _DEFAULT_REGISTRY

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


def get_registry() -> Registry:
    """Return the active registry: context-local first, then global."""
    ctx = _context_registry.get()
    if ctx is not None:
        return ctx
    return registry


def get_infra() -> InfraManager:
    """Load infra configuration from the resolved infra.yaml path."""
    return load_infra()
