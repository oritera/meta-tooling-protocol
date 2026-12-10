"""
Shared CLI helpers.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, NoReturn

import typer
from rich.console import Console

from mtp.infra.models import MTP_ROOT, resolve_infra_path as resolve_infra_path_model


console = Console()
err_console = Console(stderr=True)


def fail(message: str) -> NoReturn:
    err_console.print(f"[red]? {message}[/red]")
    raise typer.Exit(1)


def normalize_flag(value: Any) -> bool:
    return value if isinstance(value, bool) else False


def normalize_path(value: Path | str | None) -> Path | None:
    if isinstance(value, Path):
        return value
    if isinstance(value, str):
        return Path(value)
    return None


def resolve_infra_path(
    infra_arg: Path | None,
    infra_option: Path | None,
    use_global: bool,
) -> Path:
    infra_arg = normalize_path(infra_arg)
    infra_option = normalize_path(infra_option)
    use_global = normalize_flag(use_global)
    if infra_arg and infra_option and infra_arg != infra_option:
        fail(f"Conflicting infra paths: {infra_arg} vs {infra_option}")
    if use_global and (infra_arg or infra_option):
        fail("Cannot combine --global with --infra.")
    candidate = infra_arg or infra_option
    if candidate is not None:
        return candidate.expanduser()
    if use_global:
        return MTP_ROOT / "infra.yaml"
    return resolve_infra_path_model()


def resolve_value(arg: Any, opt: Any, label: str, required: bool = False) -> Any:
    if arg is not None and opt is not None and arg != opt:
        fail(f"Conflicting {label} values: {arg} vs {opt}")
    value = arg if arg is not None else opt
    if required and (value is None or value == ""):
        fail(f"{label} is required.")
    return value
