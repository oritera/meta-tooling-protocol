"""
CLI utilities for mtp.
"""

from pathlib import Path
import shutil

from rich.console import Console
from rich.panel import Panel

from mtp.infra.models import MTP_ROOT


def show_header(title: str, subtitle: str, console: Console) -> None:
    console.print(
        Panel.fit(
            f"[bold cyan]{title}[/bold cyan]\n{subtitle}",
            border_style="cyan",
        )
    )
    console.print()


def infra_root(infra_path: Path | None) -> Path:
    if infra_path:
        return infra_path.parent
    return MTP_ROOT


def sdk_root(infra_path: Path | None) -> Path:
    return infra_root(infra_path) / "sdks"


def cleanup_paths(*paths: Path) -> None:
    for path in paths:
        if path.exists():
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
