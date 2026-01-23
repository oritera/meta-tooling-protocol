"""
Pydantic adapter for MTP.
"""

from __future__ import annotations

from typing import Callable, Optional

from .core.io import BlockingInput, BlockingOutput
from .core.runtime import Instance, ensure_instance
from .help import exec_description

__all__ = ["PydanticAdapter"]


def _execute(
    request: BlockingInput,
    instance: Optional[Instance],
) -> BlockingOutput:
    active = ensure_instance(instance)
    if request.notebook_path:
        active.set_notebook_path(request.notebook_path)
    return active.exec(
        code=request.code,
    )


class PydanticAdapter:
    """Expose MTP as a Pydantic-compatible function tool."""

    def __init__(
        self,
        instance: Optional[Instance] = None,
    ) -> None:
        self._instance = instance

    def tool(self) -> Callable[[BlockingInput], BlockingOutput]:
        def _tool(request: BlockingInput) -> BlockingOutput:
            return _execute(request, self._instance)

        _tool.__name__ = "python_exec"
        _tool.__doc__ = exec_description()
        return _tool
