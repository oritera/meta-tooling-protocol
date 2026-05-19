"""FastAPI adapter for MTP."""

from __future__ import annotations

from pathlib import Path
from typing import TypeAlias

from pydantic import BaseModel

from mtp.cli.commands.call import (
    CallRequest,
    CallState,
    SessionCloseRequest,
    SessionCloseResponse,
    ToolCallRequest,
    ToolCallResponse,
    ToolResolveRequest,
    ToolResolveResponse,
    _execute_registry_request,
    _render_registry_request,
)
from mtp.runtime import (
    BlockingInput,
    BlockingOutput,
    Instance,
    InstanceInfo,
    close_instance as close_runtime_instance,
    get_registered_instance,
    list_registered_instances,
    list_registered_instance_info,
    register_instance,
)
from mtp.infra import get_registry, reset_context_registry, set_context_registry
from mtp.infra.models import InfraManager, load_infra
from mtp.infra.registry import Registry
from mtp.core.utils import exec_blocking
from mtp.core.loader import load_all
from mtp.core.session_manager import SessionManager
from .help import exec_description

__all__ = ["APIAdapter"]

JsonScalar: TypeAlias = str | int | float | bool | None
JsonValue: TypeAlias = JsonScalar | list["JsonValue"] | dict[str, "JsonValue"]


class CreateInstanceRequest(BaseModel):
    instance_id: str | None = None
    description: str = ""
    notebook_path: str | None = None


class CreateInstanceResponse(BaseModel):
    instance_id: str


class CloseInstanceResponse(BaseModel):
    closed: bool
    instance_id: str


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
        self._seed_instance = instance
        if registry is not None:
            resolved_registry = registry
            resolved_infra = infra or InfraManager()
        elif infra is not None or infra_path is not None:
            resolved_infra = infra or load_infra(infra_path)
            resolved_registry = Registry()
            load_all(resolved_infra, registry=resolved_registry)
        else:
            resolved_infra = infra or load_infra(infra_path)
            resolved_registry = get_registry()
        self._registry = resolved_registry
        self._call_state = CallState(
            infra_path=infra_path or (Path.cwd() / "infra.yaml"),
            infra=resolved_infra,
            registry=self._registry,
        )
        self._session_manager = SessionManager(
            infra_path=self._call_state.infra_path,
            infra=self._call_state.infra,
            registry=self._call_state.registry,
        )

    def _session_state(self, session_id: str) -> CallState:
        session = self._session_manager.get_or_create(session_id)
        return CallState(
            infra_path=self._call_state.infra_path,
            infra=self._call_state.infra,
            registry=self._call_state.registry,
            mcp_tools=session.mcp_tools,
            openapi_specs=session.openapi_specs,
            openapi_operations=session.openapi_operations,
            openapi_tag_descriptions=session.openapi_tag_descriptions,
            session_context=session,
        )

    def app(self, *, path: str = ""):
        from fastapi import FastAPI, HTTPException

        base_path = "/" + path.strip("/") if path.strip("/") else ""
        app = FastAPI(
            title="mtp",
            description=exec_description(registry=self._registry),
            openapi_url=f"{base_path}/openapi.json",
            docs_url=f"{base_path}/docs",
            redoc_url=f"{base_path}/redoc",
        )

        def _create_instance(*, notebook_path: str | None = None) -> Instance:
            instance = self._seed_instance
            self._seed_instance = None
            if instance is None:
                instance = Instance(notebook_path=notebook_path)
            elif notebook_path:
                instance.set_notebook_path(notebook_path)
            for ns_name in self._registry.list_namespaces():
                try:
                    instance.use(ns_name)
                except Exception:
                    pass
            return instance

        @app.post(
            f"{base_path}/instances",
            response_model=CreateInstanceResponse,
            operation_id="new_instance",
            description="Create a new runtime instance and return its instance_id.",
        )
        async def create_instance_mtp(request: CreateInstanceRequest | None = None) -> CreateInstanceResponse:
            notebook_path = request.notebook_path if request is not None else None
            requested_id = request.instance_id if request is not None else None
            description = request.description if request is not None else ""
            token = set_context_registry(self._call_state.registry)
            try:
                instance = _create_instance(notebook_path=notebook_path)
                instance_id = register_instance(
                    instance, instance_id=requested_id, description=description,
                )
            finally:
                reset_context_registry(token)
            return CreateInstanceResponse(instance_id=instance_id)

        @app.delete(
            f"{base_path}/instances/{{instance_id}}",
            response_model=CloseInstanceResponse,
            operation_id="close_instance",
            description="Close a runtime instance and release any held locks.",
        )
        async def close_instance_mtp(instance_id: str) -> CloseInstanceResponse:
            closed = close_runtime_instance(instance_id)
            return CloseInstanceResponse(closed=closed, instance_id=instance_id)

        @app.get(
            f"{base_path}/instances",
            response_model=list[InstanceInfo],
            operation_id="list_instances",
            description="List all currently registered runtime instances with descriptive metadata.",
        )
        async def list_instances_mtp() -> list[InstanceInfo]:
            return list_registered_instance_info()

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
            token = set_context_registry(self._call_state.registry)
            try:
                if not request.instance_id:
                    # Auto-create an instance so zero-ceremony `POST /python_exec`
                    # with just {code: "..."} works. The resulting instance_id
                    # is echoed back in BlockingOutput.instance_id for reuse.
                    instance = _create_instance(notebook_path=request.notebook_path)
                    request = request.model_copy(
                        update={"instance_id": register_instance(instance)}
                    )
                else:
                    try:
                        instance = get_registered_instance(request.instance_id)
                    except KeyError as exc:
                        known = list_registered_instances()
                        raise HTTPException(
                            status_code=404,
                            detail=(
                                f"{exc}. Omit instance_id to auto-create one, or "
                                f"pick from: {known or '(none)'}."
                            ),
                        ) from exc
                if request.notebook_path:
                    instance.set_notebook_path(request.notebook_path)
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
            state = self._session_state(request.session_id)
            token = set_context_registry(state.registry)
            try:
                content = _render_registry_request(
                    state,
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
            state = self._session_state(request.session_id)
            token = set_context_registry(state.registry)
            try:
                value = _execute_registry_request(
                    state,
                    CallRequest(
                        path_parts=tuple(request.path_parts),
                        json_payload=request.json_payload,
                        cli_args=tuple(request.cli_args),
                        headers=request.headers,
                        base_url=request.base_url,
                        session_id=request.session_id,
                    ),
                )
            finally:
                reset_context_registry(token)
            return ToolCallResponse(result=_jsonable(value))

        @app.post(
            f"{base_path}/session_close",
            response_model=SessionCloseResponse,
            operation_id="session_close",
            description="Close a frontend session and release all downstream MCP sessions.",
        )
        async def session_close_mtp(request: SessionCloseRequest) -> SessionCloseResponse:
            closed = await self._session_manager.close_session(request.session_id)
            return SessionCloseResponse(closed=closed)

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
    return str(value)
