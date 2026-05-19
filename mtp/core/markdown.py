"""Shared markdown rendering helpers."""

from __future__ import annotations


def md_section(level: int, title: str, *content: str) -> str:
    """Render a markdown section heading followed by content lines."""
    lines = [f"{'#' * level} {title}", ""]
    lines.extend(content)
    return "\n".join(lines)


def md_code(code: str, lang: str = "python") -> str:
    """Render a fenced code block."""
    return f"```{lang}\n{code}\n```"
