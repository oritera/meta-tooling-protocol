"""
MTP CLI.
"""

from __future__ import annotations

from typing import NoReturn

import typer
from rich.console import Console

from .infra import infra_app
from .utils import show_header
from tooling.core.venv import ensure_venv, install_packages, venv_root
from tooling.api import APITooling
from tooling.mcp_tooling import MCPTooling


console = Console()
app = typer.Typer(name="mtp", help="MTP CLI", add_completion=False)
app.add_typer(infra_app, name="infra")


def _fail(message: str) -> NoReturn:
    console.print(f"[red]? {message}[/red]")
    raise typer.Exit(1)

@app.command()
def add(
    packages: list[str] = typer.Argument(..., help="Packages to install"),
    global_: bool = typer.Option(False, "--global", "-g", help="Use global mtp venv"),
) -> None:
    """
    Install packages into a local or global mtp venv.
    """
    show_header("MTP Add", "Install packages into a mtp venv", console)
    venv_root_path = venv_root(global_)
    try:
        venv_python = ensure_venv(venv_root_path)
        install_packages(venv_python, packages)
    except RuntimeError as exc:
        _fail(str(exc))
    console.print(f"[green]Installed:[/green] {' '.join(packages)}")
    console.print(f"[green]Venv:[/green] {venv_root_path}")


@app.command()
def api(
    host: str = typer.Option("127.0.0.1", "--host", help="HTTP host"),
    port: int = typer.Option(8000, "--port", help="HTTP port"),
    path: str = typer.Option("", "--path", help="HTTP base path"),
) -> None:
    """
    Serve mtp as a FastAPI app.
    """
    show_header("MTP API", "Serve meta_tooling HTTP API", console)
    try:
        import uvicorn
    except Exception as exc:
        _fail(f"uvicorn is required for mtp api: {exc}")
    try:
        app_instance = APITooling().app(path=path)
    except Exception as exc:
        _fail(f"Failed to create API app: {exc}")
    uvicorn.run(app_instance, host=host, port=port)


@app.command()
def mcp(
    transport: str = typer.Option(
        "stdio",
        "--transport",
        help="Server transport to use (stdio/http)",
    ),
    host: str = typer.Option("0.0.0.0", "--host", help="HTTP host"),
    port: int = typer.Option(8000, "--port", help="HTTP port"),
    path: str = typer.Option("", "--path", help="HTTP base path"),
) -> None:
    """
    Serve mtp as an MCP server.
    """
    show_header("MTP MCP", "Serve meta_tooling MCP server", console)
    tooling = MCPTooling()
    if transport == "stdio":
        try:
            tooling.serve_stdio()
        except Exception as exc:
            _fail(str(exc))
        return
    if transport == "http":
        try:
            tooling.serve_http(host=host, port=port, path=path)
        except Exception as exc:
            _fail(str(exc))
        return
    _fail("transport must be stdio or http")


def main() -> None:
    app()


if __name__ == "__main__":
    main()
