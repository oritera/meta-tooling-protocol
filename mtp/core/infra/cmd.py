"""
Command tools registered from infra.yaml.

Usage notes (for AI):
- Namespace: cmd
- Each tool accepts args/input/timeout/cwd/env and returns returncode/stdout/stderr.
"""

from __future__ import annotations

import os
import shlex
import subprocess
from typing import Any

from ..registry import CmdEntry, InfraRegistry, load_registry
import sys

__all__ = ["load_cmds"]

_NS = "cmd"
_loaded: set[str] = set()


def _split_cmd(command: str) -> tuple[str, list[str]]:
    if not command:
        raise RuntimeError("Command is required.")
    tokens = shlex.split(command, posix=os.name != "nt")
    if not tokens:
        raise RuntimeError("Command is required.")
    return tokens[0], tokens[1:]


def _run_cmd(entry: CmdEntry):
    def run(
        *,
        args: list[str] | None = None,
        input: str | None = None,
        timeout: float | None = None,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        base_cmd = entry.command
        base_args = entry.args or []
        exec_env = dict(entry.env)
        if env:
            exec_env.update(env)
        exec_cwd = cwd or entry.cwd

        if entry.shell:
            cmd_parts = [base_cmd, *base_args]
            if args:
                cmd_parts.extend(args)
            cmd_str = " ".join(cmd_parts)
            result = subprocess.run(
                cmd_str,
                input=input,
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=exec_cwd,
                env=exec_env or None,
                shell=True,
            )
        else:
            cmd_name, cmd_args = _split_cmd(base_cmd)
            final_args = cmd_args + base_args + (args or [])
            result = subprocess.run(
                [cmd_name, *final_args],
                input=input,
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=exec_cwd,
                env=exec_env or None,
                shell=False,
            )
        return {
            "returncode": result.returncode,
            "stdout": result.stdout,
            "stderr": result.stderr,
        }

    desc = entry.description or f"Run command: {entry.command}"
    from ..docgen import DocModel

    docmodel = DocModel.from_function(run)
    run.__docmodel__ = DocModel(description=desc, signature=docmodel.signature)
    return run


def load_cmds(registry: InfraRegistry | None = None) -> list[str]:
    registry = registry or load_registry()
    from ..docgen import register_namespace, register_namespace_tool

    register_namespace(_NS, sys.modules[__name__])
    registered: list[str] = []
    for entry in registry.cmd:
        if entry.name in _loaded:
            registered.append(entry.name)
            continue
        tool_fn = _run_cmd(entry)
        register_namespace_tool(_NS, entry.name, tool_fn)
        _loaded.add(entry.name)
        registered.append(entry.name)
    return registered
