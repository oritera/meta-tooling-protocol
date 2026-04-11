"""Shell execution tool."""

from __future__ import annotations

import subprocess
from typing import Any

from mtp.core.docgen import namespace, toolset, tool
from mtp.core.subprocess_utils import run_subprocess

namespace("mtp")
toolset("shell")


@tool()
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
    result: subprocess.CompletedProcess[str] = run_subprocess(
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
