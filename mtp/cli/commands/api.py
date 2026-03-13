"""
API server command for mtp.
"""

from __future__ import annotations

import os
from pathlib import Path

import typer

from mtp.adapters import APIAdapter
from mtp.core.loader import load_all
from mtp.infra import use_infra, use_registry
from mtp.infra.models import load_infra
from mtp.infra.registry import Registry
from ..shared import console, fail, resolve_infra_path
from ..utils import show_header


def api(
    infra: Path | None = typer.Option(None, "--infra", help="Path to infra.yaml"),
    use_global: bool = typer.Option(False, "-g", "--global", help="Use ~/.mtp/infra.yaml"),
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
    infra_path = resolve_infra_path(None, infra, use_global)
    infra_mgr = load_infra(infra_path)
    registry = Registry()
    load_all(infra_mgr, registry=registry)
    use_infra(infra_mgr)
    use_registry(registry)
    os.environ["MTP_INFRA"] = str(infra_path)
    os.environ["MTP_INFRA_PATH"] = str(infra_path)
    try:
        app_instance = APIAdapter(
            registry=registry,
            infra=infra_mgr,
            infra_path=infra_path,
        ).app(path=path)
    except Exception as exc:
        fail(f"Failed to create API app: {exc}")
    uvicorn.run(app_instance, host=host, port=port)


def register(app: typer.Typer) -> None:
    app.command()(api)


__all__ = ["api", "register"]
