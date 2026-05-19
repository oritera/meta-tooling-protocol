"""Session management shared by API and MCP frontends."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr

from mtp.core.mcp_client import ManagedMcpSession, ToolCallResult, ToolInfo, entry_cache_key
from mtp.core.openapi_doc import OpenApiObject, OpenApiOperationDoc
from mtp.infra.models import InfraManager, McpInfra
from mtp.infra.registry import Registry


class SessionManager:
    def __init__(
        self,
        *,
        infra_path: Path,
        infra: InfraManager,
        registry: Registry,
    ) -> None:
        self._infra_path = infra_path
        self._infra = infra
        self._registry = registry
        self._sessions: dict[str, SessionContext] = {}
        self._lock = threading.Lock()

    def get_or_create(self, session_id: str) -> SessionContext:
        with self._lock:
            context = self._sessions.get(session_id)
            if context is None:
                context = SessionContext(
                    session_id=session_id,
                    infra_path=self._infra_path,
                    infra=self._infra,
                    registry=self._registry,
                    manager=self,
                )
                self._sessions[session_id] = context
            return context

    async def close_session(self, session_id: str) -> bool:
        with self._lock:
            context = self._sessions.pop(session_id, None)
        if context is None:
            return False
        await context.close()
        return True


class SessionContext(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    session_id: str
    infra_path: Path
    infra: InfraManager
    registry: Registry
    manager: SessionManager = Field(repr=False)
    mcp_tools: dict[str, list[ToolInfo]] = Field(default_factory=dict)
    openapi_specs: dict[str, OpenApiObject] = Field(default_factory=dict)
    openapi_operations: dict[str, list[OpenApiOperationDoc]] = Field(default_factory=dict)
    openapi_tag_descriptions: dict[str, dict[str, str]] = Field(default_factory=dict)
    _mcp_sessions: dict[str, ManagedMcpSession] = PrivateAttr(default_factory=dict)
    _mcp_tool_keys: dict[str, str] = PrivateAttr(default_factory=dict)
    _bound_server_session: object | None = PrivateAttr(default=None)
    _lock: asyncio.Lock = PrivateAttr(default_factory=asyncio.Lock)
    _closed: bool = PrivateAttr(default=False)

    async def bind_server_session(self, server_session: object) -> None:
        if self._bound_server_session is server_session:
            return
        if self._bound_server_session is not None and self._bound_server_session is not server_session:
            raise RuntimeError(f"Session '{self.session_id}' is already bound to another server session")

        async with self._lock:
            if self._bound_server_session is server_session:
                return
            if self._bound_server_session is not None and self._bound_server_session is not server_session:
                raise RuntimeError(f"Session '{self.session_id}' is already bound to another server session")

            self._bound_server_session = server_session
            exit_stack = getattr(server_session, "_exit_stack", None)
            if exit_stack is None or not hasattr(exit_stack, "push_async_callback"):
                return

            async def _close_context() -> None:
                await self.manager.close_session(self.session_id)

            exit_stack.push_async_callback(_close_context)

    async def list_mcp_tools(self, namespace: str, entry: McpInfra) -> list[ToolInfo]:
        cache_key = entry_cache_key(entry)
        if self._mcp_tool_keys.get(namespace) == cache_key and namespace in self.mcp_tools:
            return self.mcp_tools[namespace]

        session = await self._get_mcp_session(entry)
        tools = await session.list_tools()
        self.mcp_tools[namespace] = tools
        self._mcp_tool_keys[namespace] = cache_key
        return tools

    async def call_mcp_tool(
        self,
        namespace: str,
        entry: McpInfra,
        tool_name: str,
        arguments: dict[str, object],
    ) -> ToolCallResult:
        session = await self._get_mcp_session(entry)
        return await session.call_tool(tool_name, arguments)

    async def close(self) -> None:
        async with self._lock:
            if self._closed:
                return
            self._closed = True
            sessions = list(self._mcp_sessions.values())
            self._mcp_sessions.clear()
            self._mcp_tool_keys.clear()
            self.mcp_tools.clear()
            self.openapi_specs.clear()
            self.openapi_operations.clear()
            self.openapi_tag_descriptions.clear()

        for session in sessions:
            await session.close()

    async def _get_mcp_session(self, entry: McpInfra) -> ManagedMcpSession:
        if self._closed:
            raise RuntimeError(f"Session '{self.session_id}' is closed")

        cache_key = entry_cache_key(entry)
        async with self._lock:
            session = self._mcp_sessions.get(cache_key)
            if session is None or session.closed:
                session = ManagedMcpSession(entry)
                self._mcp_sessions[cache_key] = session
            return session
