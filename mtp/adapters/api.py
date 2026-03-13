"""FastAPI adapter for MTP."""

from __future__ import annotations

from pathlib import Path
from typing import TypeAlias

from pydantic import BaseModel

from mtp.cli.commands.call import (
    CallRequest,
    CallState,
    ToolCallRequest,
    ToolCallResponse,
    ToolResolveRequest,
    ToolResolveResponse,
    _execute_registry_request,
    _render_registry_request,
)
from mtp.runtime import BlockingInput, BlockingOutput, Instance
from mtp.infra import get_registry, reset_context_registry, set_context_registry
from mtp.infra.models import InfraManager, load_infra
from mtp.infra.registry import Registry
from mtp.core.utils import exec_blocking
from mtp.core.loader import load_all
from .help import exec_description

__all__ = ["APIAdapter"]

JsonScalar: TypeAlias = str | int | float | bool | None
JsonValue: TypeAlias = JsonScalar | list["JsonValue"] | dict[str, "JsonValue"]


class APIAdapter:
    """Expose MTP as a FastAPI application."""

    def __init__(
        self,
        instance: Instance | None = None,
        *,
        registry: Registry | None = None,
        infra: InfraManager | None = None,
        infra_path: Path | None = None,
    ) -> None:
        self._instances: dict[str, Instance] = {}
        if instance is not None:
            self._instances["default"] = instance
        if registry is not None:
            resolved_registry = registry
        elif infra is not None or infra_path is not None:
            resolved_registry = Registry()
            load_all(infra or load_infra(infra_path), registry=resolved_registry)
        else:
            resolved_registry = get_registry()
        self._registry = resolved_registry
        self._call_state = CallState(
            infra_path=infra_path or (Path.cwd() / "infra.yaml"),
            infra=infra or load_infra(infra_path),
            registry=self._registry,
        )

    def app(self, *, path: str = ""):
        from fastapi import FastAPI

        base_path = "/" + path.strip("/") if path.strip("/") else ""
        app = FastAPI(
            title="mtp",
            description=exec_description(registry=self._registry),
            openapi_url=f"{base_path}/openapi.json",
            docs_url=f"{base_path}/docs",
            redoc_url=f"{base_path}/redoc",
        )

        def _get_instance(instance_id: str, *, notebook_path: str | None = None) -> Instance:
            instance = self._instances.get(instance_id)
            if instance is None:
                instance = Instance(notebook_path=notebook_path)
                self._instances[instance_id] = instance
            elif notebook_path:
                instance.set_notebook_path(notebook_path)
            return instance

        @app.post(
            f"{base_path}/python_exec",
            response_model=BlockingOutput,
            operation_id="python_exec",
            description=exec_description(registry=self._registry),
            responses={
                200: {
                    "description": "Successful Response",
                    "content": {
                        "application/json": {
                            "example": BlockingOutput(
                                stdout="",
                                stderr="",
                                result={"ok": True},
                                traceback=None,
                            ).model_dump()
                        }
                    },
                }
            },
        )
        async def python_exec_mtp(request: BlockingInput) -> BlockingOutput:
            instance_id = request.instance_id or "default"
            instance = _get_instance(instance_id, notebook_path=request.notebook_path)
            token = set_context_registry(self._call_state.registry)
            try:
                return await exec_blocking(
                    request,
                    instance,
                    use_context=False,
                    set_notebook=True,
                )
            finally:
                reset_context_registry(token)

        @app.post(
            f"{base_path}/tool_resolve",
            response_model=ToolResolveResponse,
            operation_id="tool_resolve",
            description="Resolve a registry-backed target and render list/help output.",
        )
        async def tool_resolve_mtp(request: ToolResolveRequest) -> ToolResolveResponse:
            token = set_context_registry(self._call_state.registry)
            try:
                content = _render_registry_request(
                    self._call_state,
                    tuple(request.path_parts),
                    mode=request.mode,
                    headers=request.headers,
                )
            finally:
                reset_context_registry(token)
            return ToolResolveResponse(content=content)

        @app.post(
            f"{base_path}/tool_call",
            response_model=ToolCallResponse,
            operation_id="tool_call",
            description="Execute a registry-backed tool call through the unified call pipeline.",
        )
        async def tool_call_mtp(request: ToolCallRequest) -> ToolCallResponse:
            token = set_context_registry(self._call_state.registry)
            try:
                value = _execute_registry_request(
                    self._call_state,
                    CallRequest(
                        path_parts=tuple(request.path_parts),
                        json_payload=request.json_payload,
                        cli_args=tuple(request.cli_args),
                        headers=request.headers,
                        base_url=request.base_url,
                    ),
                )
            finally:
                reset_context_registry(token)
            return ToolCallResponse(result=_jsonable(value))

        return app


def _jsonable(value: object) -> JsonValue:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(item) for item in value]
    if isinstance(value, BaseModel):
        return _jsonable(value.model_dump())
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        return _jsonable(model_dump())
    dict_dump = getattr(value, "dict", None)
    if callable(dict_dump):
        return _jsonable(dict_dump())
    return str(value)
