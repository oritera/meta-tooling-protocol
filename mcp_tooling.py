"""
MCP tooling adapter.
"""

from __future__ import annotations

from typing import Optional

from .core.io import BlockingOutput
from .core.runtime import Instance, ensure_instance
from .help import tool_descriptions

__all__ = ["MCPTooling"]


class MCPTooling:
    """Expose tooling as MCP stdio or HTTP servers."""

    def __init__(
        self,
        instance: Optional[Instance] = None,
        *,
        name: str = "meta_tooling",
    ) -> None:
        self._instance = ensure_instance(instance)
        self._name = name

    def server_http(self, *, path: str = ""):
        fastmcp = self._resolve_fastmcp()
        try:
            server = fastmcp(self._name)
        except TypeError:
            server = fastmcp()
        self._register_tools(server)
        return server

    def server_stdio(self, *, path: str = ""):
        fastmcp = self._resolve_fastmcp()
        try:
            server = fastmcp(self._name)
        except TypeError:
            server = fastmcp()
        self._register_tools(server)
        return server

    def serve(
        self,
        *,
        host: str = "0.0.0.0",
        port: int = 8000,
        path: str = "",
    ) -> None:
        self.serve_http(host=host, port=port, path=path)


    def serve_http(
        self,
        *,
        host: str = "0.0.0.0",
        port: int = 8000,
        path: str = "",
    ) -> None:
        server = self.server_http(path=path)
        if hasattr(server, "run"):
            try:
                server.run(transport="http", host=host, port=port, path=path)
            except TypeError:
                server.run(host=host, port=port)
            return
        raise RuntimeError("MCP server does not support run()")

    def serve_stdio(self) -> None:
        server = self.server_stdio()
        if hasattr(server, "run"):
            try:
                server.run()
            except TypeError:
                server.run(transport="stdio")
            return
        raise RuntimeError("MCP server does not support run()")

    def _register_tools(self, server) -> None:
        if not hasattr(server, "tool"):
            raise RuntimeError("FastMCP server does not support tool registration")
        descriptions = tool_descriptions()

        def exec(code: str, notebook_path: Optional[str] = None) -> BlockingOutput:
            active = ensure_instance(self._instance)
            self._instance = active
            if notebook_path:
                active.set_notebook_path(notebook_path)
            return active.exec(code=code)

        tool = server.tool
        tool(name="exec", description=descriptions["exec"])(exec)

    @staticmethod
    def _resolve_fastmcp():
        try:
            from fastmcp import FastMCP  # type: ignore
            return FastMCP
        except Exception:
            try:
                from mcp.server.fastapi import FastMCP  # type: ignore
                return FastMCP
            except Exception as exc:
                raise ImportError("fastmcp is required for MCPTooling") from exc
