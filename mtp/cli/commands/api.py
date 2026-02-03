"""
API server command for mtp.
"""

from __future__ import annotations

import typer

from mtp.adapters import APIAdapter
from ..shared import console, fail
from ..utils import show_header


def api(
    host: str = typer.Option("127.0.0.1", "--host", help="HTTP host"),
    port: int = typer.Option(8000, "--port", help="HTTP port"),
    path: str = typer.Option("", "--path", help="HTTP base path"),
) -> None:
    """
    Serve mtp as a FastAPI app.
    """
    show_header("MTP API", "Serve mtp HTTP API", console)
    try:
        import uvicorn
    except Exception as exc:
        fail(f"uvicorn is required for mtp api: {exc}")
    try:
        app_instance = APIAdapter().app(path=path)
    except Exception as exc:
        fail(f"Failed to create API app: {exc}")
    uvicorn.run(app_instance, host=host, port=port)


def register(app: typer.Typer) -> None:
    app.command()(api)


__all__ = ["api", "register"]
