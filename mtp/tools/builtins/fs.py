"""Filesystem tools: read, write, delete, edit, glob, ripgrep."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

from mtp.core.docgen import namespace, toolset, tool

namespace("mtp")
toolset("fs")


@tool()
def read(path: str, *, encoding: str = "utf-8") -> str:
    """Read a text file.

    Args:
        path: File path.
        encoding: Text encoding (default utf-8).
    """
    return Path(path).read_text(encoding=encoding)


@tool()
def write(
    path: str,
    content: str,
    *,
    encoding: str = "utf-8",
    mkdir: bool = True,
) -> str:
    """Write content to a file.

    Args:
        path: Destination path.
        content: Text to write.
        encoding: Text encoding (default utf-8).
        mkdir: Create parent dirs if missing (default True).

    Returns:
        Absolute path of the written file.
    """
    p = Path(path)
    if mkdir:
        p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content, encoding=encoding)
    return str(p.resolve())


@tool()
def delete(path: str) -> bool:
    """Delete a file or directory.

    Args:
        path: Path to remove.

    Returns:
        True if removed, False if not found.
    """
    p = Path(path)
    if not p.exists():
        return False
    if p.is_dir():
        shutil.rmtree(str(p))
    else:
        p.unlink()
    return True


@tool()
def edit(path: str, old: str, new: str, *, all: bool = False) -> str:
    """Replace an exact string in a file (like Claude Code's Edit).

    Args:
        path: File path.
        old: Exact substring to find.
        new: Replacement string.
        all: Replace all occurrences (default False, first only).

    Returns:
        Absolute path of the edited file.

    Raises:
        FileNotFoundError: File does not exist.
        ValueError: *old* not found in file.
    """
    p = Path(path)
    text: str = p.read_text(encoding="utf-8")
    if old not in text:
        raise ValueError(f"old string not found in {path}")
    text = text.replace(old, new) if all else text.replace(old, new, 1)
    p.write_text(text, encoding="utf-8")
    return str(p.resolve())


@tool()
def glob(pattern: str, *, root: str = ".") -> list[str]:
    """Find files matching a glob pattern (like Claude Code's Glob).

    Args:
        pattern: Glob pattern (e.g. "**/*.py").
        root: Root directory (default ".").

    Returns:
        Sorted list of matching paths.
    """
    return sorted(str(p) for p in Path(root).glob(pattern))


@tool()
def ripgrep(
    pattern: str,
    *,
    path: str = ".",
    glob: str | None = None,
    ignore_case: bool = False,
    max_count: int | None = None,
    context: int = 0,
) -> list[dict[str, Any]]:
    """Search file contents using ripgrep (rg).

    Args:
        pattern: Regex pattern.
        path: Directory or file to search (default ".").
        glob: File glob filter (e.g. "*.py").
        ignore_case: Case-insensitive search.
        max_count: Max matches per file.
        context: Lines of context around each match.

    Returns:
        List of dicts with keys: path, line_number, text.
    """
    rg: str | None = shutil.which("rg")
    if not rg:
        raise RuntimeError("ripgrep (rg) not found on PATH")

    cmd: list[str] = [rg, "--json", pattern, path]
    if glob:
        cmd.extend(["--glob", glob])
    if ignore_case:
        cmd.append("--ignore-case")
    if max_count is not None:
        cmd.extend(["--max-count", str(max_count)])
    if context > 0:
        cmd.extend(["--context", str(context)])

    result: subprocess.CompletedProcess[str] = subprocess.run(
        cmd, capture_output=True, text=True, timeout=30,
    )
    matches: list[dict[str, Any]] = []
    for line in result.stdout.splitlines():
        try:
            msg: dict[str, Any] = json.loads(line)
        except json.JSONDecodeError:
            continue
        if msg.get("type") == "match":
            data: dict[str, Any] = msg["data"]
            matches.append({
                "path": data["path"]["text"],
                "line_number": data["line_number"],
                "text": data["lines"]["text"].rstrip("\n"),
            })
    return matches
