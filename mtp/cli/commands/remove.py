"""
Remove command for mtp.
"""

from __future__ import annotations

from pathlib import Path

import typer

from mtp.infra.models import load_infra, save_infra

from ..shared import console, fail, resolve_infra_path
from ..utils import show_header, infra_root, sdk_root, cleanup_paths


def _remove_sdk_output(name: str, infra_path: Path | None, keep_sources: bool) -> None:
    base_root = infra_root(infra_path)
    cache_root = base_root / "infra"
    sources_root = cache_root / "sources" / name
    client_root = cache_root / "openapi" / name
    sdk_root_path = sdk_root(infra_path) / name
    cleanup_paths(sdk_root_path)
    if not keep_sources:
        cleanup_paths(sources_root, client_root)


def remove_infra(
    name: str = typer.Argument(..., help="Infra name to remove"),
    infra: Path | None = typer.Option(None, "--infra", help="Path to infra.yaml"),
    use_global: bool = typer.Option(False, "-g", "--global", help="Use ~/.mtp/infra.yaml"),
    keep_sources: bool = typer.Option(
        False, "--keep-sources", help="Keep cached sources and generator config for SDKs"
    ),
) -> None:
    """Remove infra registry entries by name."""
    show_header("MTP Remove", "Remove infra entries", console)
    infra_path = resolve_infra_path(None, infra, use_global)
    registry = load_infra(infra_path)
    entry = registry.get(name)
    if entry is None:
        fail(f"Infra entry not found: {name}")
    if getattr(entry, "type", None) in {"openapi", "grpc"}:
        _remove_sdk_output(name, infra_path, keep_sources)
    registry.remove(name)
    save_infra(registry, infra_path)
    console.print(f"[green]Removed {entry.type}:[/green] {name}")


def register(app: typer.Typer) -> None:
    app.command("remove")(remove_infra)


__all__ = ["remove_infra", "register"]
