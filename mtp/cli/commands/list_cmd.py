"""
List command for mtp.
"""

from __future__ import annotations

from pathlib import Path

import typer

from mtp.core.utils import infer_api_type, first_line
from mtp.infra.models import InfraManager, load_infra

from ..shared import console, resolve_infra_path
from ..utils import show_header


def _list_infra_lines(registry: InfraManager) -> list[str]:
    lines: list[str] = []
    for entry in registry.sdks:
        entry_type = entry.type or infer_api_type(entry.source)
        lines.append(f"sdk {entry.name} ({entry_type}) - source={entry.source}")
    for entry in registry.mcps:
        details: list[str] = []
        if entry.server:
            server = entry.server
            if entry.version:
                server = f"{server}@{entry.version}"
            details.append(f"server={server}")
        if entry.package:
            details.append(f"package={entry.package}")
        if entry.url:
            details.append(f"url={entry.url}")
        elif entry.command:
            cmd = " ".join([entry.command, *entry.args]).strip()
            details.append(f"command={cmd}")
        desc = first_line(entry.description)
        if desc:
            details.append(f"desc={desc}")
        summary = ", ".join(details) if details else "registered"
        lines.append(f"mcp {entry.name} ({entry.transport}) - {summary}")
    for entry in registry.python:
        details = [f"path={entry.path}"]
        if entry.module:
            details.append(f"module={entry.module}")
        desc = first_line(entry.description)
        if desc:
            details.append(f"desc={desc}")
        lines.append(f"python {entry.name} - {', '.join(details)}")
    for entry in registry.cmd:
        if len(entry.tools) == 1:
            tool = entry.tools[0]
            cmd = " ".join([tool.command, *tool.args]).strip()
            details = [f"command={cmd}"]
            if tool.cwd:
                details.append(f"cwd={tool.cwd}")
            if tool.shell:
                details.append("shell=true")
            desc = first_line(tool.description)
            if desc:
                details.append(f"desc={desc}")
            lines.append(f"cmd {entry.name} - {', '.join(details)}")
        else:
            tool_names = ",".join(tool.name for tool in entry.tools)
            lines.append(f"cmd {entry.name} - tools={tool_names}")
    return lines


def list_infra(
    infra: Path | None = typer.Option(None, "--infra", help="Path to infra.yaml"),
    use_global: bool = typer.Option(False, "-g", "--global", help="Use ~/.mtp/infra.yaml"),
) -> None:
    """List infra registry entries."""
    show_header("MTP Infra", "List infra entries", console)
    infra_path = resolve_infra_path(None, infra, use_global)
    registry = load_infra(infra_path)
    lines = _list_infra_lines(registry)
    if not lines:
        console.print("[yellow]No infra entries registered.[/yellow]")
        return
    for line in lines:
        console.print(line)


def register(app: typer.Typer) -> None:
    app.command("list")(list_infra)


__all__ = ["list_infra", "register"]
