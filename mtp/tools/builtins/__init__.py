"""
MTP builtin tools.

Flat tool functions importable directly from ``mtp.tools``::

    from mtp.tools import read, write, delete, ripgrep, web_fetch, web_search
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Any


# ── fs ─────────────────────────────────────────────────────

def read(path: str, *, encoding: str = "utf-8") -> str:
    """Read a text file.

    Args:
        path: File path.
        encoding: Text encoding (default utf-8).
    """
    return Path(path).read_text(encoding=encoding)


def write(path: str, content: str, *, encoding: str = "utf-8", mkdir: bool = True) -> str:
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


# ── edit ───────────────────────────────────────────────────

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
    content = p.read_text(encoding="utf-8")
    if old not in content:
        raise ValueError(f"old string not found in {path}")
    if all:
        content = content.replace(old, new)
    else:
        content = content.replace(old, new, 1)
    p.write_text(content, encoding="utf-8")
    return str(p.resolve())


# ── shell ──────────────────────────────────────────────────

def shell(
    command: str,
    *,
    cwd: str | None = None,
    timeout: float = 120.0,
) -> dict[str, Any]:
    """Execute a shell command (like Claude Code's Bash / Codex's shell).

    Args:
        command: Shell command string.
        cwd: Working directory.
        timeout: Timeout in seconds (default 120).

    Returns:
        Dict with keys: stdout, stderr, returncode.
    """
    result = subprocess.run(
        command,
        shell=True,
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return {
        "stdout": result.stdout,
        "stderr": result.stderr,
        "returncode": result.returncode,
    }


# ── glob ───────────────────────────────────────────────────

def glob(pattern: str, *, root: str = ".") -> list[str]:
    """Find files matching a glob pattern (like Claude Code's Glob).

    Args:
        pattern: Glob pattern (e.g. "**/*.py").
        root: Root directory (default ".").

    Returns:
        Sorted list of matching paths.
    """
    return sorted(str(p) for p in Path(root).glob(pattern))


# ── ripgrep ────────────────────────────────────────────────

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
    rg = shutil.which("rg")
    if not rg:
        raise RuntimeError("ripgrep (rg) not found on PATH")

    cmd = [rg, "--json", pattern, path]
    if glob:
        cmd.extend(["--glob", glob])
    if ignore_case:
        cmd.append("--ignore-case")
    if max_count is not None:
        cmd.extend(["--max-count", str(max_count)])
    if context > 0:
        cmd.extend(["--context", str(context)])

    result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    matches: list[dict[str, Any]] = []
    for line in result.stdout.splitlines():
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        if msg.get("type") == "match":
            data = msg["data"]
            matches.append({
                "path": data["path"]["text"],
                "line_number": data["line_number"],
                "text": data["lines"]["text"].rstrip("\n"),
            })
    return matches


# ── web ────────────────────────────────────────────────────

def web_fetch(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 30.0,
    max_length: int | None = None,
) -> dict[str, Any]:
    """Fetch a URL and return its content.

    Args:
        url: The URL to fetch.
        headers: Optional request headers.
        timeout: Timeout in seconds (default 30).
        max_length: Truncate response text to this length.

    Returns:
        Dict with keys: status_code, text, content_type.
    """
    import httpx

    resp = httpx.get(url, headers=headers, timeout=timeout, follow_redirects=True)
    text = resp.text
    if max_length and len(text) > max_length:
        text = text[:max_length]
    return {
        "status_code": resp.status_code,
        "text": text,
        "content_type": resp.headers.get("content-type", ""),
    }


def web_search(
    query: str,
    *,
    max_results: int = 5,
) -> list[dict[str, str]]:
    """Search the web via DuckDuckGo.

    Requires ``duckduckgo-search`` package.

    Args:
        query: Search query.
        max_results: Max results (default 5).

    Returns:
        List of dicts with keys: title, href, body.
    """
    try:
        from duckduckgo_search import DDGS
    except ImportError:
        raise ImportError(
            "duckduckgo-search is required: pip install duckduckgo-search"
        )
    with DDGS() as ddgs:
        return [
            {"title": r["title"], "href": r["href"], "body": r["body"]}
            for r in ddgs.text(query, max_results=max_results)
        ]


# ── tool management ────────────────────────────────────────

def tool_register(
    code: str,
    *,
    namespace: str = "dynamic",
    toolset: str | None = None,
    name: str | None = None,
    persist: bool = True,
) -> dict:
    """Register a Python function as a reusable MTP tool.

    Code must contain a function definition. The function is registered
    into the MTP registry and becomes immediately available via
    ``from mtp.tools import <namespace>``.

    Args:
        code: Python source with function definition(s).
        namespace: Target namespace (default "dynamic").
        toolset: Optional toolset within namespace.
        name: Override tool name (defaults to function name).
        persist: Save to ~/.mtp/tools/ for cross-session reuse.

    Returns:
        Dict with namespace, name, description, path.
    """
    from mtp.infra.dynamic_tools import register_dynamic_tool
    return register_dynamic_tool(code, namespace=namespace, toolset=toolset,
                                  name=name, persist=persist)


def tool_unregister(namespace: str, name: str, *, toolset: str | None = None) -> dict:
    """Remove a dynamically registered tool.

    Args:
        namespace: Namespace the tool belongs to.
        name: Tool name to remove.
        toolset: Optional toolset within namespace.

    Returns:
        Dict with removal status.
    """
    from mtp.infra.dynamic_tools import unregister_dynamic_tool
    return unregister_dynamic_tool(namespace, name, toolset=toolset)


def tool_search(query: str | None = None, *, namespace: str | None = None) -> list[dict]:
    """Search dynamically registered tools by name or description.

    Args:
        query: Search term (matches name and description).
        namespace: Limit search to a specific namespace.

    Returns:
        List of dicts with namespace, toolset, name, description.
    """
    from mtp.infra.dynamic_tools import search_dynamic_tools
    return search_dynamic_tools(query=query, namespace=namespace)


# ── registry ───────────────────────────────────────────────

BUILTIN_TOOLS: dict[str, Any] = {
    "read": read,
    "write": write,
    "edit": edit,
    "delete": delete,
    "shell": shell,
    "glob": glob,
    "ripgrep": ripgrep,
    "web_fetch": web_fetch,
    "web_search": web_search,
    "tool_register": tool_register,
    "tool_unregister": tool_unregister,
    "tool_search": tool_search,
}


def register_builtin_tools() -> None:
    """Register builtin tools into the MTP registry for docs and Instance use."""
    from mtp.infra.registry import registry as _registry

    for name, func in BUILTIN_TOOLS.items():
        _registry.register_function(func, name=name, namespace="mtp", toolset="builtin")
