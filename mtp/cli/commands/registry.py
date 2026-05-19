"""
Registry commands for mtp.
"""

from __future__ import annotations

import typer

from mtp.core.mtp_registry import add_registry, load_registries

from ..shared import console, fail
from ..utils import show_header


registry_app = typer.Typer(help="Manage MTP registries")


@registry_app.command("add")
def registry_add(
    repo: str = typer.Argument(..., help="Registry git repo URL"),
    name: str | None = typer.Option(None, "--name", help="Registry name (defaults to repo name)"),
) -> None:
    show_header("MTP Registry", "Add registry", console)
    try:
        entry = add_registry(repo, name=name)
    except Exception as exc:
        fail(f"Registry add failed: {exc}")
    console.print(f"[green]Registry added:[/green] {entry.name}")
    console.print(f"[green]URL:[/green] {entry.url}")
    console.print(f"[green]Path:[/green] {entry.path}")


@registry_app.command("list")
def registry_list() -> None:
    show_header("MTP Registry", "List registries", console)
    config = load_registries()
    if not config.registries:
        console.print("[yellow]No registries configured.[/yellow]")
        return
    for entry in config.registries:
        console.print(f"{entry.name} - {entry.url}")


__all__ = ["registry_app"]
