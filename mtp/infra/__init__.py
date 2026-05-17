"""
Infra configuration and registry resolution.

Resolution chain: context registry (per-workspace) → default registry (MTP CLI fallback).
Workspace code should always set a context registry via set_context_registry().
"""

from __future__ import annotations

from contextvars import ContextVar, Token

from .models import InfraManager, load_infra
from .registry import Registry, _default_registry

__all__ = [
    "registry",
    "get_registry",
    "get_context_registry",
    "set_context_registry",
    "reset_context_registry",
    "get_infra",
]

registry: Registry = _default_registry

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


def get_context_registry() -> Registry | None:
    """Return the explicitly active context registry, if one is set."""
    return _context_registry.get()


def get_infra() -> InfraManager:
    """Load infra configuration from the resolved infra.yaml path."""
    return load_infra()
