"""
Core utility helpers for MTP.
"""

from __future__ import annotations

import os
import shlex
from pathlib import Path
from typing import List, Optional, Tuple, Literal

from mtp.runtime import BlockingInput, BlockingOutput, Instance, ensure_instance

__all__ = [
    # execution helpers
    "resolve_instance",
    "exec_blocking",
    "exec_blocking_with_instance",
    "exec_blocking_sync",
    "exec_code",
    # openapi helpers
    "find_openapi_spec_file",
    "infer_api_type",
    # text helpers
    "first_line",
    # cmd helpers
    "split_cmd",
]


def resolve_instance(instance: Optional[Instance], *, use_context: bool) -> Instance:
    if use_context:
        return ensure_instance(instance)
    if instance is None:
        raise RuntimeError("Explicit runtime instance is required when use_context=False.")
    return instance


async def exec_blocking(
    request: BlockingInput,
    instance: Optional[Instance],
    *,
    use_context: bool,
    set_notebook: bool,
    timeout: float | None = None,
) -> BlockingOutput:
    active = resolve_instance(instance, use_context=use_context)
    return await exec_blocking_with_instance(
        request, active, set_notebook=set_notebook, timeout=timeout,
    )


async def exec_blocking_with_instance(
    request: BlockingInput,
    instance: Instance,
    *,
    set_notebook: bool,
    timeout: float | None = None,
) -> BlockingOutput:
    if set_notebook and request.notebook_path:
        instance.set_notebook_path(request.notebook_path)
    return await instance.exec(code=request.code, timeout=timeout)


def exec_blocking_sync(
    request: BlockingInput,
    instance: Optional[Instance],
    *,
    use_context: bool,
    set_notebook: bool,
    timeout: float | None = None,
) -> BlockingOutput:
    """Sync compatibility wrapper for exec_blocking().

    Routes through the shared background loop so concurrent sync callers
    follow the same scheduling path as async callers.
    """
    from mtp.core.aio import run_sync
    return run_sync(
        exec_blocking(
            request, instance,
            use_context=use_context, set_notebook=set_notebook, timeout=timeout,
        )
    )


async def exec_code(
    *,
    code: str,
    instance: Optional[Instance],
    notebook_path: Optional[str] = None,
    use_context: bool,
    set_notebook: bool,
    timeout: float | None = None,
) -> BlockingOutput:
    request = BlockingInput(code=code, notebook_path=notebook_path)
    return await exec_blocking(
        request, instance,
        use_context=use_context, set_notebook=set_notebook, timeout=timeout,
    )


def find_openapi_spec_file(spec_root: Path) -> Path:
    candidates = [
        spec_root / "openapi.yaml",
        spec_root / "openapi.yml",
        spec_root / "openapi.json",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    matches: list[Path] = []
    for pattern in ("*.yaml", "*.yml", "*.json"):
        matches.extend(spec_root.glob(pattern))
    if len(matches) == 1:
        return matches[0]
    raise ValueError(f"OpenAPI spec must be a file (found directory: {spec_root})")


def infer_api_type(source: str) -> Literal["openapi", "grpc"]:
    parsed = __import__("urllib.parse", fromlist=["urlparse"]).urlparse(source)
    path = parsed.path if parsed.scheme else source
    suffix = Path(path).suffix.lower()
    return "grpc" if suffix == ".proto" else "openapi"


def first_line(value: str | None) -> str:
    if not value:
        return ""
    return value.strip().splitlines()[0]


def split_cmd(command: str) -> Tuple[str, List[str]]:
    if not command:
        raise ValueError("Command is required.")
    tokens = shlex.split(command, posix=os.name != "nt")
    if not tokens:
        raise ValueError("Command is required.")
    return tokens[0], tokens[1:]
