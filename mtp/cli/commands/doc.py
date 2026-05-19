"""
Doc command for mtp.
"""

from __future__ import annotations

import sys
from pathlib import Path

import typer

from mtp.core.docgen import doc as generate_help
from mtp.infra.models import load_infra

from ..shared import console, fail, resolve_infra_path
from ..utils import show_header, sdk_root

def _doc_auto(
    *,
    namespace: str | None,
    toolset: str | None,
    tool: str | None,
    output: Path | None,
    infra_path: Path | None,
    full: bool = False,
) -> None:
    show_header("Infra Docs", "Generate infra docs", console)
    registry = load_infra(infra_path)
    try:
        if registry.sdks:
            sys.path.insert(0, str(sdk_root(infra_path)))
        content = generate_help(
            namespace=namespace,
            toolset=toolset,
            tool=tool,
            infra=registry,
            full=full,
        )
    except Exception as exc:
        fail(f"Failed to generate docs: {exc}")

    if not content.strip():
        fail("No docs generated. Check that the namespace exists and is importable.")
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(content, encoding="utf-8")
        console.print(f"[green]Docs saved to {output}[/green]")
    else:
        console.print(content)


def doc(
    namespace: str | None = typer.Argument(None, help="Namespace name"),
    toolset: str | None = typer.Argument(None, help="Toolset name"),
    tool: str | None = typer.Argument(None, help="Tool name"),
    search_toolset: str | None = typer.Option(
        None,
        "--toolset",
        help="Search toolset when namespace is omitted",
    ),
    search_tool: str | None = typer.Option(
        None,
        "--tool",
        help="Search tool when namespace is omitted",
    ),
    output: Path | None = typer.Option(None, "--output", help="Write docs to file"),
    infra: Path | None = typer.Option(None, "--infra", help="Path to infra.yaml"),
    use_global: bool = typer.Option(False, "-g", "--global", help="Use ~/.mtp/infra.yaml"),
    full: bool = typer.Option(False, "--full", help="Render complete tool information (JSON schema for MCP/function calls)"),
) -> None:
    """
    Generate docs: `mtp doc`, `mtp doc <namespace> [toolset] [tool]`.
    Use `--toolset/--tool` without namespace to search across all namespaces.
    """
    infra_path = resolve_infra_path(None, infra, use_global)
    if toolset is not None and search_toolset is not None:
        fail("Toolset specified twice (positional and --toolset).")
    if tool is not None and search_tool is not None:
        fail("Tool specified twice (positional and --tool).")

    if namespace is None and toolset is None and tool is None:
        toolset = search_toolset
        tool = search_tool
    else:
        if toolset is None:
            toolset = search_toolset
        if tool is None:
            tool = search_tool

    if namespace is None and toolset is not None and tool is not None:
        tool = f"{toolset}.{tool}"
        toolset = None

    _doc_auto(
        namespace=namespace,
        toolset=toolset,
        tool=tool,
        output=output,
        infra_path=infra_path,
        full=full,
    )


def register(app: typer.Typer) -> None:
    app.command("doc")(doc)


__all__ = ["doc", "register"]
