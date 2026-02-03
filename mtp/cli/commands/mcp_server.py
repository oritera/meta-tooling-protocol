"""
MCP server command for mtp.
"""

from __future__ import annotations

from pathlib import Path

import typer

from mtp.adapters import MCPAdapter
from ..shared import console, fail, resolve_infra_path
from ..utils import show_header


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
    namespace: str | None = typer.Option(None, "--namespace", help="Limit tools to a namespace"),
    toolset: str | None = typer.Option(None, "--toolset", help="Limit tools to a toolset"),
    tool: str | None = typer.Option(None, "--tool", help="Limit tools to a tool name"),
    infra: Path | None = typer.Option(None, "--infra", help="Path to infra.yaml"),
    use_global: bool = typer.Option(False, "-g", "--global", help="Use ~/.mtp/infra.yaml"),
    host: str = typer.Option("0.0.0.0", "--host", help="HTTP host"),
    port: int = typer.Option(8000, "--port", help="HTTP port"),
    path: str = typer.Option("", "--path", help="HTTP base path"),
) -> None:
    """
    Serve mtp as an MCP server.
    """
    if transport != "stdio":
        show_header("MTP MCP", "Serve mtp MCP server", console)
    infra_path = resolve_infra_path(None, infra, use_global)
    mtp = MCPAdapter(
        aggregate=aggregate,
        namespace=namespace,
        toolset=toolset,
        tool=tool,
        infra_path=infra_path,
    )
    if transport == "stdio":
        try:
            mtp.serve_stdio()
        except Exception as exc:
            fail(str(exc))
        return
    if transport == "http":
        try:
            mtp.serve_http(host=host, port=port, path=path)
        except Exception as exc:
            fail(str(exc))
        return
    fail("transport must be stdio or http")


def register(app: typer.Typer) -> None:
    app.command("mcp")(mcp)


__all__ = ["mcp", "register"]
