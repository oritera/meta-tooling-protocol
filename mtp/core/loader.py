"""Unified loader: register all infra types into the Registry."""

from __future__ import annotations

from mtp.infra.models import InfraManager, load_infra
from mtp.infra.registry import Registry, registry as _default_registry
from mtp.core.python_tools import load_tools
from mtp.infra.cmd import load_cmds


def load_all(
    infra: InfraManager | None = None,
    *,
    registry: Registry | None = None,
) -> list[str]:
    """Load Python, Cmd, MCP, and SDK entries from *infra* into *registry*.

    Idempotent — safe to call multiple times with the same arguments.

    Returns:
        Combined list of loaded module / tool names.
    """
    infra = infra or load_infra()
    target = registry or _default_registry
    loaded: list[str] = []

    # 1. Python tools (already idempotent via sys.modules guard)
    loaded.extend(load_tools(infra, registry=registry))

    # 2. Cmd tools (already idempotent via _loaded dict)
    loaded.extend(load_cmds(infra, registry=registry))

    # 3. Dynamic tools (idempotent via _loaded dict)
    from mtp.infra.dynamic_tools import load_dynamic_tools
    loaded.extend(load_dynamic_tools(registry=target))

    # 4. MCP entries — register at namespace level
    for entry in infra.mcps:
        target.register_mcp(entry.name, entry)
        loaded.append(entry.name)

    # 5. SDK entries — register at namespace level
    for entry in infra.sdks:
        target.register_sdk(entry.name, entry)
        loaded.append(entry.name)

    return loaded
