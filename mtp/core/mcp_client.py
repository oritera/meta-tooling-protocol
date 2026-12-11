"""
MCP client helpers for stdio and streamable-http transports.
"""

from __future__ import annotations

import asyncio
import importlib
import inspect
import json
from collections.abc import Callable
from contextlib import AsyncExitStack
from typing import Protocol

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, ValidationError

from mtp.infra.models import McpInfra
from ..types import JsonObject, ToolArguments

__all__ = [
    "ManagedMcpSession",
    "entry_cache_key",
    "list_tools_sync",
    "call_tool",
    "call_tool_sync",
    "with_session_sync",
    "ToolInfo",
    "ToolCallResult",
]

class McpSessionPort(Protocol):
    async def initialize(self) -> object: ...
    async def list_tools(self) -> object: ...
    async def call_tool(self, tool_name: str, arguments: ToolArguments) -> object: ...


class MCPClientError(RuntimeError):
    pass


class ToolInfo(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True, from_attributes=True)

    name: str | None = None
    description: str | None = None
    input_schema: JsonObject | None = Field(
        default=None,
        validation_alias=AliasChoices("inputSchema", "input_schema"),
        serialization_alias="inputSchema",
    )


class ToolList(BaseModel):
    model_config = ConfigDict(extra="ignore", from_attributes=True)

    tools: list[ToolInfo] = Field(default_factory=list)


class ToolCallResult(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True, from_attributes=True)

    content: list[JsonObject] = Field(default_factory=list)
    is_error: bool | None = Field(default=None, validation_alias=AliasChoices("isError", "is_error"))


class LiveMCPClient:
    def __init__(self, session: McpSessionPort) -> None:
        self._session = session

    async def list_tools(self) -> list[ToolInfo]:
        result = await self._session.list_tools()
        tools = _extract_tools(result)
        if not tools:
            raise MCPClientError("Unexpected MCP list_tools response.")
        return tools

    async def call_tool(
        self,
        tool_name: str,
        arguments: ToolArguments,
    ) -> ToolCallResult:
        result = await self._session.call_tool(tool_name, arguments)
        return _call_result(result)


class ManagedMcpSession:
    def __init__(self, entry: McpInfra) -> None:
        self._entry = entry
        self._stack: AsyncExitStack | None = None
        self._session: McpSessionPort | None = None
        self._connect_lock = asyncio.Lock()
        self._request_lock = asyncio.Lock()
        self._closed = False

    @property
    def closed(self) -> bool:
        return self._closed

    async def connect(self) -> None:
        if self._closed:
            raise MCPClientError(f"MCP session is closed: {self._entry.name}")
        if self._session is not None:
            return

        async with self._connect_lock:
            if self._closed:
                raise MCPClientError(f"MCP session is closed: {self._entry.name}")
            if self._session is not None:
                return

            ClientSession, _StdioServerParameters = _resolve_mcp_objects()
            stack = AsyncExitStack()
            try:
                read, write = await _open_transport(self._entry, stack)
                session = await stack.enter_async_context(ClientSession(read, write))
                await session.initialize()
            except Exception:
                await stack.aclose()
                raise

            self._stack = stack
            self._session = session

    async def list_tools(self) -> list[ToolInfo]:
        await self.connect()
        async with self._request_lock:
            if self._session is None:
                raise MCPClientError(f"MCP session is not connected: {self._entry.name}")
            result = await self._session.list_tools()
            tools = _extract_tools(result)
            if not tools:
                raise MCPClientError("Unexpected MCP list_tools response.")
            return tools

    async def call_tool(
        self,
        tool_name: str,
        arguments: JsonObject,
    ) -> ToolCallResult:
        await self.connect()
        async with self._request_lock:
            if self._session is None:
                raise MCPClientError(f"MCP session is not connected: {self._entry.name}")
            result = await self._session.call_tool(tool_name, arguments)
            return _call_result(result)

    async def close(self) -> None:
        if self._closed:
            return

        async with self._connect_lock:
            if self._closed:
                return
            self._closed = True
            stack = self._stack
            self._stack = None
            self._session = None
            if stack is not None:
                await stack.aclose()


def _normalize_transport(transport: str) -> str:
    value = transport.lower().replace("_", "-")
    if value in {"streamhttp", "stream-http", "streamable-http", "http"}:
        return "streamable-http"
    if value == "stdio":
        return "stdio"
    raise MCPClientError(f"Unsupported MCP transport: {transport}")


def _resolve_mcp_objects():
    try:
        from mcp import ClientSession  # type: ignore
    except ImportError as exc:  # pragma: no cover - optional dependency
        raise ImportError("mcp client is required. Install with: pip install \"meta-tooling-protocol[mcp] @ git+https://github.com/oritera/meta-tooling-protocol.git\"") from exc

    try:
        from mcp import StdioServerParameters  # type: ignore
    except ImportError:
        try:
            from mcp.client.stdio import StdioServerParameters  # type: ignore
        except ImportError as exc:  # pragma: no cover - optional dependency
            raise ImportError("mcp stdio support is required. Install with: pip install \"meta-tooling-protocol[mcp] @ git+https://github.com/oritera/meta-tooling-protocol.git\"") from exc

    return ClientSession, StdioServerParameters


def _resolve_stdio_client():
    try:
        from mcp.client.stdio import stdio_client  # type: ignore
    except ImportError as exc:  # pragma: no cover - optional dependency
        raise ImportError("mcp stdio client is required. Install with: pip install \"meta-tooling-protocol[mcp] @ git+https://github.com/oritera/meta-tooling-protocol.git\"") from exc
    return stdio_client


def _resolve_streamable_http_client():
    candidates = [
        ("mcp.client.streamable_http", "streamablehttp_client"),
        ("mcp.client.streamable_http", "streamable_http_client"),
        ("mcp.client.streamable_http", "stream_http_client"),
        ("mcp.client.stream_http", "stream_http_client"),
    ]
    for module_name, func_name in candidates:
        try:
            module = importlib.import_module(module_name)
        except ImportError:
            continue
        func = getattr(module, func_name, None)
        if func is not None:
            return func
    raise ImportError("mcp streamable-http client is required. Install with: pip install \"meta-tooling-protocol[mcp] @ git+https://github.com/oritera/meta-tooling-protocol.git\"")


def _build_stdio_params(entry: McpInfra, StdioServerParameters):
    if not entry.command:
        raise MCPClientError("MCP stdio server missing command.")
    params = {"command": entry.command, "args": entry.args or []}
    if entry.env:
        params["env"] = entry.env
    allowed = inspect.signature(StdioServerParameters).parameters
    params = {key: value for key, value in params.items() if key in allowed}
    return StdioServerParameters(**params)


def entry_cache_key(entry: McpInfra) -> str:
    return json.dumps(entry.model_dump(mode="json"), sort_keys=True, ensure_ascii=False)


def _extract_tools(result: object) -> list[ToolInfo]:
    try:
        return ToolList.model_validate(result).tools
    except ValidationError:
        return ToolList.model_validate({"tools": result}).tools


def _dump_content_item(item: object) -> JsonObject:
    if isinstance(item, dict):
        return item
    model_dump = getattr(item, "model_dump", None)
    if callable(model_dump):
        return model_dump()
    return {"type": getattr(item, "type", "unknown"), "text": getattr(item, "text", str(item))}


def _call_result(result: object) -> ToolCallResult:
    if isinstance(result, ToolCallResult):
        return result
    try:
        return ToolCallResult.model_validate(result)
    except ValidationError:
        pass
    raw_content = getattr(result, "content", None)
    content = [_dump_content_item(item) for item in raw_content] if isinstance(raw_content, list) else []
    return ToolCallResult.model_validate(
        {
            "content": content,
            "isError": getattr(result, "isError", None),
            "is_error": getattr(result, "is_error", None),
        },
    )


def _streamable_kwargs(
    client: Callable[..., object],
    headers: dict[str, str] | None,
) -> dict[str, dict[str, str]]:
    if not headers:
        return {}
    try:
        sig = inspect.signature(client)
    except (TypeError, ValueError):
        return {"headers": headers}
    if "headers" in sig.parameters:
        return {"headers": headers}
    if "extra_headers" in sig.parameters:
        return {"extra_headers": headers}
    return {}


async def _open_transport(
    entry: McpInfra,
    stack: AsyncExitStack,
) -> tuple[object, object]:
    _ClientSession, StdioServerParameters = _resolve_mcp_objects()
    transport = _normalize_transport(entry.transport)

    if transport == "stdio":
        stdio_client = _resolve_stdio_client()
        params = _build_stdio_params(entry, StdioServerParameters)
        read, write = await stack.enter_async_context(stdio_client(params))
        return read, write

    if not entry.url:
        raise MCPClientError("MCP streamable-http server missing url.")

    streamable_http_client = _resolve_streamable_http_client()
    kwargs = _streamable_kwargs(streamable_http_client, entry.headers)
    values: tuple[object, ...]
    if kwargs:
        try:
            values = await stack.enter_async_context(streamable_http_client(entry.url, **kwargs))
        except TypeError:
            values = await stack.enter_async_context(streamable_http_client(entry.url))
    else:
        values = await stack.enter_async_context(streamable_http_client(entry.url))

    if len(values) < 2:
        raise MCPClientError("Unexpected MCP transport context payload.")
    return values[0], values[1]


async def _with_session(entry: McpInfra, call):
    ClientSession, _StdioServerParameters = _resolve_mcp_objects()
    async with AsyncExitStack() as stack:
        read, write = await _open_transport(entry, stack)
        async with ClientSession(read, write) as session:
            await session.initialize()
            return await call(session)


async def _with_live_session(entry: McpInfra, callback):
    async def run(session: McpSessionPort):
        client = LiveMCPClient(session)
        result = callback(client)
        if inspect.isawaitable(result):
            return await result
        return result

    return await _with_session(entry, run)


async def _list_tools_async(entry: McpInfra) -> list[ToolInfo]:
    result = await _with_session(entry, lambda session: session.list_tools())
    tools = _extract_tools(result)
    if not tools:
        raise MCPClientError("Unexpected MCP list_tools response.")
    return tools


async def _call_tool_async(
    entry: McpInfra,
    tool_name: str,
    arguments: ToolArguments,
) -> ToolCallResult:
    result = await _with_session(entry, lambda session: session.call_tool(tool_name, arguments))
    return _call_result(result)


async def call_tool(
    entry: McpInfra,
    tool_name: str,
    arguments: ToolArguments,
) -> ToolCallResult:
    return await _call_tool_async(entry, tool_name, arguments)


# ── sync variants (auto-generated via sync_variant) ──────────────────

from mtp.core.aio import sync_variant  # noqa: E402

list_tools_sync = sync_variant(_list_tools_async, name="list_tools_sync")
call_tool_sync = sync_variant(_call_tool_async, name="call_tool_sync")
with_session_sync = sync_variant(_with_live_session, name="with_session_sync")
