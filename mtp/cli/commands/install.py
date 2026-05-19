"""
Install command for mtp.
"""

from __future__ import annotations

from pathlib import Path
import typer

from mtp.core.mcp_registry import MCP_REGISTRY_BASE
from mtp.core.mtp_registry import (
    copy_registry_namespace,
    find_registry_entry,
    load_registries,
    local_infra_dir,
    normalize_entry_paths,
    read_mtp_yaml,
)
from mtp.core.mcp_client import list_tools_sync
from mtp.core.venv import ensure_venv, install_packages, venv_root
from mtp.infra.models import InfraManager, load_infra, save_infra

from .. import infra as infra_cli
from ..shared import console, fail, resolve_infra_path
from ..utils import show_header
from .add import add_mcp_entry


def _install_from_registry(registry: InfraManager, infra_path: Path | None) -> int:
    config = load_registries()
    if not config.registries:
        return 0
    updates = 0
    for entry in list(registry.infras):
        if entry.type not in {"openapi", "grpc", "python", "cmd"}:
            continue
        match = find_registry_entry(entry.name, config.registries, update=True)
        if not match:
            continue
        _, mtp_path = match
        registry_entry = read_mtp_yaml(mtp_path)
        if registry_entry.type not in {"openapi", "grpc", "python", "cmd"}:
            continue
        src_dir = mtp_path.parent
        dest_dir = local_infra_dir(entry.name)
        copy_registry_namespace(src_dir, dest_dir)
        local_entry = normalize_entry_paths(registry_entry, dest_dir)
        if local_entry.name != entry.name:
            local_entry = local_entry.model_copy(update={"name": entry.name})
        registry.upsert(local_entry)
        updates += 1
    if updates:
        save_infra(registry, infra_path)
    return updates


def _add_from_registry(target: str, infra_path: Path | None, force: bool) -> bool:
    config = load_registries()
    if not config.registries:
        return False
    registry = load_infra(infra_path)
    existing = registry.get(target)
    if existing and not force:
        fail(f"Infra entry already exists: {target} (use --force to overwrite)")

    match = find_registry_entry(target, config.registries, update=True)
    if not match:
        return False
    _, mtp_path = match
    registry_entry = read_mtp_yaml(mtp_path)
    if registry_entry.type not in {"openapi", "grpc", "python", "cmd"}:
        return False

    src_dir = mtp_path.parent
    dest_dir = local_infra_dir(target)
    copy_registry_namespace(src_dir, dest_dir)
    local_entry = normalize_entry_paths(registry_entry, dest_dir)
    if local_entry.name != target:
        local_entry = local_entry.model_copy(update={"name": target})
    registry.upsert(local_entry)
    save_infra(registry, infra_path)
    console.print(f"[green]Installed from registry:[/green] {target}")
    return True


def install(
    name: str | None = typer.Argument(
        None,
        help="Infra name to download from registry (optional)",
    ),
    infra: Path | None = typer.Option(None, "--infra", help="Path to infra.yaml"),
    use_global: bool = typer.Option(False, "-g", "--global", help="Use ~/.mtp/infra.yaml"),
    skip_openapi: bool = typer.Option(False, "--skip-openapi", help="Skip OpenAPI SDK generation"),
    skip_mcp: bool = typer.Option(False, "--skip-mcp", help="Skip MCP prefetch"),
    skip_deps: bool = typer.Option(False, "--skip-deps", help="Skip infra dependency install"),
    force: bool = typer.Option(False, "--force", help="Overwrite existing entry"),
    # MCP fallback options
    server: str | None = typer.Option(None, "--server", help="Exact MCP registry server name"),
    version: str = typer.Option("latest", "--version", help="Registry version to resolve"),
    transport: str | None = typer.Option(None, "--transport", help="stdio or streamhttp"),
    registry_type: str | None = typer.Option(
        None, "--registry-type", help="Prefer a registry type (npm/pypi/oci/nuget/mcpb)"
    ),
    command: str | None = typer.Option(None, "--command", help="Override stdio command for MCP"),
    arg: list[str] = typer.Option(None, "--arg", help="Extra args for stdio command"),
    env: list[str] = typer.Option(None, "--env", help="KEY=VALUE for environment variables"),
    header: list[str] = typer.Option(None, "--header", help="KEY=VALUE for HTTP headers"),
    registry_base: str = typer.Option(MCP_REGISTRY_BASE, "--registry-base", help="Registry API base URL"),
) -> None:
    """
    Initialize infra from infra.yaml or download a namespace from registry.
    """
    infra_path = resolve_infra_path(None, infra, use_global)
    show_header("MTP Install", "Initialize infra (OpenAPI, MCP, deps)", console)

    if name:
        if _add_from_registry(name, infra_path, force):
            return
        add_mcp_entry(
            query=name,
            name=None,
            server=server,
            version=version,
            transport=transport,
            registry_type=registry_type,
            command=command,
            arg=arg,
            env=env,
            header=header,
            registry_base=registry_base,
            infra_path=infra_path,
            force=force,
        )
        return

    registry = load_infra(infra_path)
    did_work = False

    registry_updates = _install_from_registry(registry, infra_path)
    if registry_updates:
        console.print(f"[green]Registry entries installed:[/green] {registry_updates}")
        did_work = True

    if registry.dependency and not skip_deps:
        venv_root_path = venv_root(True)
        try:
            venv_python = ensure_venv(venv_root_path)
            install_packages(venv_python, registry.dependency)
        except RuntimeError as exc:
            fail(str(exc))
        console.print(f"[green]Infra deps installed:[/green] {' '.join(registry.dependency)}")
        console.print(f"[green]Venv:[/green] {venv_root_path}")
        did_work = True

    if registry.sdks and not skip_openapi:
        try:
            infra_cli.infra_index(infra=infra_path)
        except Exception as exc:
            fail(f"Infra OpenAPI init failed: {exc}")
        did_work = True

    if registry.mcps and not skip_mcp:
        failures: list[str] = []
        for entry in registry.mcps:
            try:
                list_tools_sync(entry)
            except Exception as exc:
                failures.append(f"{entry.name}: {exc}")
        if failures:
            console.print("[yellow]Some MCP servers failed to prefetch:[/yellow]")
            for item in failures:
                console.print(f"[yellow]- {item}[/yellow]")
        else:
            console.print("[green]MCP servers prefetched.[/green]")
        did_work = True

    if not did_work:
        console.print("[yellow]Nothing to install. infra.yaml is empty.[/yellow]")


def register(app: typer.Typer) -> None:
    app.command()(install)


__all__ = ["install", "register"]
