"""
Push command for mtp.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import typer

from mtp.core.mtp_registry import (
    copy_registry_namespace,
    ensure_registry_checkout,
    load_registries,
    local_infra_dir,
)

from ..shared import console, fail
from ..utils import show_header


def push(
    namespace: str = typer.Argument(..., help="Infra namespace to push"),
    registry_name: str | None = typer.Option(None, "--registry", help="Registry name"),
    message: str | None = typer.Option(None, "--message", help="Git commit message"),
    update: bool = typer.Option(True, "--update/--no-update", help="Pull registry before push"),
) -> None:
    show_header("MTP Push", "Push infra to registry", console)
    config = load_registries()
    if not config.registries:
        fail("No registries configured. Run `mtp registry add <repo>` first.")
    registry_entry = None
    if registry_name:
        registry_entry = next((item for item in config.registries if item.name == registry_name), None)
        if registry_entry is None:
            fail(f"Registry not found: {registry_name}")
    else:
        registry_entry = config.registries[0]

    try:
        ensure_registry_checkout(registry_entry, update=update)
    except Exception as exc:
        fail(f"Registry update failed: {exc}")

    src_dir = local_infra_dir(namespace)
    if not src_dir.exists():
        fail(f"Local infra not found: {src_dir}")
    if not (src_dir / "mtp.yaml").exists():
        fail(f"Missing mtp.yaml in: {src_dir}")

    repo_root = Path(registry_entry.path)
    dest_dir = repo_root / "infra" / namespace
    copy_registry_namespace(src_dir, dest_dir)

    try:
        subprocess.run(
            ["git", "add", str(dest_dir.relative_to(repo_root))],
            cwd=repo_root,
            check=True,
        )
        status = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        if not status:
            console.print("[yellow]No changes to push.[/yellow]")
            return
        commit_msg = message or f"update {namespace}"
        subprocess.run(["git", "commit", "-m", commit_msg], cwd=repo_root, check=True)
        subprocess.run(["git", "push"], cwd=repo_root, check=True)
    except Exception as exc:
        fail(f"Git push failed: {exc}")

    console.print(f"[green]Pushed infra:[/green] {namespace}")


def register(app: typer.Typer) -> None:
    app.command()(push)


__all__ = ["push", "register"]
