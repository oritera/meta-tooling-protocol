"""
Pip command for mtp.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import typer

from mtp.core.venv import ensure_venv, venv_root
from mtp.infra.models import load_infra, save_infra

from ..shared import console, fail, resolve_infra_path
from ..utils import show_header


def _parse_pip_targets(args: list[str]) -> list[str]:
    if not args or args[0] != "install":
        return []
    targets: list[str] = []
    expect_value = {
        "-r",
        "--requirement",
        "-c",
        "--constraint",
        "-e",
        "--editable",
        "-i",
        "--index-url",
        "--extra-index-url",
        "-f",
        "--find-links",
        "--platform",
        "--python-version",
        "--implementation",
        "--abi",
        "--target",
        "-t",
        "--prefix",
        "--root",
        "--config-settings",
        "--trusted-host",
        "--log",
        "--cache-dir",
        "--progress-bar",
    }
    skip_next = False
    for item in args[1:]:
        if skip_next:
            skip_next = False
            continue
        if item in expect_value:
            skip_next = True
            continue
        if item.startswith("-"):
            continue
        targets.append(item)
    return targets


def pip_cmd(
    ctx: typer.Context,
    args: list[str] | None = typer.Argument(None, help="Pip arguments"),
    infra: Path | None = typer.Option(None, "--infra", help="Path to infra.yaml"),
    use_global: bool = typer.Option(False, "-g", "--global", help="Use ~/.mtp/infra.yaml"),
    venv_global: bool = typer.Option(True, "--venv-global/--venv-local", help="Use mtp global venv"),
) -> None:
    """
    Run pip inside the mtp venv and record installed packages.
    """
    show_header("MTP Pip", "Run pip inside mtp venv", console)
    full_args = list(args or []) + list(ctx.args)
    if not full_args:
        fail("No pip arguments provided.")
    infra_path = resolve_infra_path(None, infra, use_global)
    venv_root_path = venv_root(venv_global)
    try:
        venv_python = ensure_venv(venv_root_path)
    except RuntimeError as exc:
        fail(str(exc))

    result = subprocess.run(
        [str(venv_python), "-m", "pip", *full_args],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        detail = result.stderr.strip() or result.stdout.strip()
        fail(f"pip failed: {detail}")

    targets = _parse_pip_targets(full_args)
    if targets:
        registry = load_infra(infra_path)
        existing = set(registry.dependency)
        for item in targets:
            if item not in existing:
                registry.dependency.append(item)
                existing.add(item)
        save_infra(registry, infra_path)
        console.print(f"[green]Dependencies recorded:[/green] {', '.join(targets)}")

    console.print(result.stdout.strip() or "[green]pip ok[/green]")


def register(app: typer.Typer) -> None:
    app.command("pip", context_settings={"allow_extra_args": True, "ignore_unknown_options": True})(pip_cmd)


__all__ = ["pip_cmd", "register"]
