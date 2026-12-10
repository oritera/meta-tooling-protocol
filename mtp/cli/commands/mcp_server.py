"""
MCP server command for mtp.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer

from mtp.adapters import MCPAdapter
from ..shared import console, fail, resolve_infra_path
from ..utils import show_header


def _activate_workspace(workspace: Path) -> None:
    """Set optional workspace ContextVars when running inside a host workspace."""
    try:
        from intent_claw.tools.context import WorkspaceContext
        try:
            from intent_config.paths import AIDE_WORKSPACE_DIRNAME
        except ImportError:
            AIDE_WORKSPACE_DIRNAME = ".aide"
        ws = workspace.expanduser().resolve()
        project_root = ws.parent if ws.name == AIDE_WORKSPACE_DIRNAME else None
        ctx = WorkspaceContext(workspace=ws, project_root=project_root)
        ctx.apply()
    except ImportError:
        pass  # optional host workspace package not installed


def _build_adapter(
    infra_paths: list[Path],
    use_global: bool,
    *,
    aggregate: bool,
    namespace: str | None,
    toolset: str | None,
    tool: str | None,
) -> MCPAdapter:
    """Create an MCPAdapter, merging multiple infra.yaml files if needed."""
    if len(infra_paths) <= 1:
        # Single path or none — use original infra_path approach
        infra_path = resolve_infra_path(None, infra_paths[0] if infra_paths else None, use_global)
        return MCPAdapter(
            aggregate=aggregate,
            namespace=namespace,
            toolset=toolset,
            tool=tool,
            infra_path=infra_path,
        )

    # Multiple infra paths — build a combined registry
    from mtp.infra.models import load_infra
    from mtp.infra.registry import Registry
    from mtp.core.loader import load_all

    combined = Registry()
    for p in infra_paths:
        p = p.expanduser().resolve()
        if not p.exists():
            continue
        infra = load_infra(p)
        load_all(infra, registry=combined, base=p.parent)

    return MCPAdapter(
        aggregate=aggregate,
        namespace=namespace,
        toolset=toolset,
        tool=tool,
        registry=combined,
    )


def mcp(
    transport: str = typer.Option(
        "stdio",
        "--transport",
        help="Server transport to use (stdio/http)",
    ),
    aggregate: bool = typer.Option(
        False,
        "--aggregate",
        help="Register all @tool functions as MCP tools",
    ),
    namespace: Optional[str] = typer.Option(None, "--namespace", help="Limit tools to a namespace"),
    toolset: Optional[str] = typer.Option(None, "--toolset", help="Limit tools to a toolset"),
    tool: Optional[str] = typer.Option(None, "--tool", help="Limit tools to a tool name"),
    infra: Optional[list[Path]] = typer.Option(None, "--infra", help="Path(s) to infra.yaml (repeatable)"),
    workspace: Optional[Path] = typer.Option(None, "--workspace", help="Workspace/project root for tool context"),
    use_global: bool = typer.Option(False, "-g", "--global", help="Use ~/.mtp/infra.yaml"),
    host: str = typer.Option("0.0.0.0", "--host", help="HTTP host"),
    port: int = typer.Option(8000, "--port", help="HTTP port"),
    path: str = typer.Option("", "--path", help="HTTP base path"),
) -> None:
    """
    Serve mtp as an MCP server.
    """
    # Set workspace context so tools like craft can resolve project root
    if workspace is not None:
        _activate_workspace(workspace)

    if transport != "stdio":
        show_header("MTP MCP", "Serve mtp MCP server", console)
    adapter = _build_adapter(
        infra or [],
        use_global,
        aggregate=aggregate,
        namespace=namespace,
        toolset=toolset,
        tool=tool,
    )
    if transport == "stdio":
        try:
            adapter.serve_stdio()
        except Exception as exc:
            fail(str(exc))
        return
    if transport == "http":
        try:
            adapter.serve_http(host=host, port=port, path=path)
        except Exception as exc:
            fail(str(exc))
        return
    fail("transport must be stdio or http")


def register(app: typer.Typer) -> None:
    app.command("mcp")(mcp)


__all__ = ["mcp", "register"]
