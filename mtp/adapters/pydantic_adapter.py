"""Pydantic adapter for MTP."""

from __future__ import annotations

from collections.abc import Callable

from mtp.infra import reset_context_registry, set_context_registry
from mtp.runtime import BlockingInput, BlockingOutput, Instance
from mtp.infra.registry import Registry
from mtp.core.utils import exec_blocking_sync
from .help import exec_description

__all__ = ["PydanticAdapter"]


class PydanticAdapter:
    """Expose MTP as a Pydantic-compatible function tool."""

    def __init__(
        self,
        instance: Instance | None = None,
        *,
        namespace: str | None = None,
        toolset: str | None = None,
        tool: str | None = None,
        registry: Registry | None = None,
    ):
        self._instance = instance
        self._namespace = namespace
        self._toolset = toolset
        self._tool = tool
        self._registry = registry

    def tool(self) -> Callable[[BlockingInput], BlockingOutput]:
        def _tool(request: BlockingInput) -> BlockingOutput:
            # When an explicit instance is provided, use it directly instead
            # of resolving from ContextVar.
            use_ctx = self._instance is None

            if self._registry is None:
                return exec_blocking_sync(
                    request,
                    self._instance,
                    use_context=use_ctx,
                    set_notebook=True,
                )

            token = set_context_registry(self._registry)
            try:
                return exec_blocking_sync(
                    request,
                    self._instance,
                    use_context=use_ctx,
                    set_notebook=True,
                )
            finally:
                reset_context_registry(token)

        _tool.__name__ = "python_exec"
        _tool.__doc__ = exec_description(
            namespace=self._namespace,
            toolset=self._toolset,
            tool=self._tool,
            registry=self._registry,
        )
        return _tool
