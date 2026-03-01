"""
LangChain adapter for MTP.
"""

from __future__ import annotations

from typing import Optional

from mtp.runtime import BlockingInput, BlockingOutput, Instance
from mtp.infra.registry import Registry
from mtp.core.utils import exec_blocking_sync
from .help import exec_description, tool_descriptions

__all__ = ["LangchainAdapter"]


def _execute(
    request: BlockingInput,
    instance: Optional[Instance],
) -> BlockingOutput:
    return exec_blocking_sync(
        request,
        instance,
        use_context=True,
        set_notebook=False,
    )


class LangchainAdapter:
    """Expose MTP as a LangChain structured tool."""

    def __init__(
        self,
        instance: Optional[Instance] = None,
        *,
        registry: Registry | None = None,
    ) -> None:
        self._instance = instance
        self._registry = registry

    def tool(
        self,
        *,
        name: str = "python_exec",
        description: str = "Execute Python code and return result",
    ):
        from langchain_core.tools import StructuredTool

        def _tool(
            code: str,
            timeout: int = 30,
            notebook_path: Optional[str] = None,
        ) -> BlockingOutput:
            return _execute(
                BlockingInput(code=code, timeout=timeout, notebook_path=notebook_path),
                self._instance,
            )

        return StructuredTool.from_function(
            func=_tool,
            name=name,
            description=f"{tool_descriptions(registry=self._registry).get('python_exec', description)}\n\n{exec_description(registry=self._registry)}",
            args_schema=BlockingInput,
        )
