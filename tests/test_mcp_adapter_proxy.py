import asyncio
import inspect
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import AsyncMock, patch

from mtp.core.mcp_client import ToolInfo
from mtp.infra.models import InfraManager, McpInfra, save_infra
from mtp.adapters import MCPAdapter


class DummyServer:
    def __init__(self) -> None:
        self.tools: dict[str, object] = {}

    def tool(self, name: str, description: str = ""):
        def decorator(func):
            self.tools[name] = func
            return func

        return decorator


class McpAdapterProxyTests(TestCase):
    def test_registers_and_calls_proxy_tool(self) -> None:
        entry = McpInfra(
            type="mcp",
            name="github",
            transport="stdio",
            command="dummy",
        )
        infra = InfraManager(infras=[entry])

        with tempfile.TemporaryDirectory() as tmp_dir:
            infra_path = Path(tmp_dir) / "infra.yaml"
            save_infra(infra, infra_path)

            server = DummyServer()
            tool_info = ToolInfo(
                name="echo",
                description="Echo tool",
                input_schema={
                    "type": "object",
                    "properties": {"text": {"type": "string"}},
                    "required": ["text"],
                },
            )

            with patch("mtp.adapters.mcp_server.list_tools_sync", return_value=[tool_info]), patch(
                "mtp.adapters.mcp_server.call_tool", new=AsyncMock(return_value={"ok": True})
            ) as mock_call:
                mtp = MCPAdapter(aggregate=False, infra_path=infra_path)
                mtp._register_mcp_tools(server, set())

                func = server.tools.get("github.echo")
                self.assertIsNotNone(func)
                sig = inspect.signature(func)
                self.assertIn("text", sig.parameters)
                self.assertFalse(
                    any(param.kind == inspect.Parameter.VAR_KEYWORD for param in sig.parameters.values())
                )

                result = asyncio.run(func(text="hi"))
                self.assertEqual(result, {"ok": True})
                mock_call.assert_called_once()

    def test_register_mcp_tools_fails_fast_when_tool_listing_fails(self) -> None:
        entry = McpInfra(
            type="mcp",
            name="github",
            transport="stdio",
            command="dummy",
        )
        infra = InfraManager(infras=[entry])

        with tempfile.TemporaryDirectory() as tmp_dir:
            infra_path = Path(tmp_dir) / "infra.yaml"
            save_infra(infra, infra_path)

            server = DummyServer()
            with patch("mtp.adapters.mcp_server.list_tools_sync", side_effect=RuntimeError("unreachable")):
                mtp = MCPAdapter(aggregate=False, infra_path=infra_path)
                with self.assertRaisesRegex(RuntimeError, "Failed to load MCP tools for github: unreachable"):
                    mtp._register_mcp_tools(server, set())

    def test_proxy_tool_reuses_session_context_and_cleans_up(self) -> None:
        entry = McpInfra(
            type="mcp",
            name="playwright",
            transport="stdio",
            command="dummy",
        )
        infra = InfraManager(infras=[entry])

        class FakeExitStack:
            def __init__(self) -> None:
                self.callbacks: list[object] = []

            def push_async_callback(self, callback) -> None:
                self.callbacks.append(callback)

        class FakeServerSession:
            def __init__(self) -> None:
                self._exit_stack = FakeExitStack()

        class FakeContext:
            def __init__(self, session_id: str, session: object) -> None:
                self.session_id = session_id
                self.session = session

        class FakeManagedMcpSession:
            created: list["FakeManagedMcpSession"] = []

            def __init__(self, _entry: McpInfra) -> None:
                self.closed = False
                self.page_url = "about:blank"
                FakeManagedMcpSession.created.append(self)

            async def list_tools(self) -> list[ToolInfo]:
                return [
                    ToolInfo(
                        name="browser_navigate",
                        description="Navigate",
                        input_schema={
                            "type": "object",
                            "properties": {"url": {"type": "string"}},
                            "required": ["url"],
                        },
                    ),
                    ToolInfo(
                        name="browser_snapshot",
                        description="Snapshot",
                        input_schema={"type": "object", "properties": {}},
                    ),
                ]

            async def call_tool(self, tool_name: str, arguments: dict[str, object]):
                if tool_name == "browser_navigate":
                    self.page_url = str(arguments["url"])
                return {"url": self.page_url}

            async def close(self) -> None:
                self.closed = True

        with tempfile.TemporaryDirectory() as tmp_dir:
            infra_path = Path(tmp_dir) / "infra.yaml"
            save_infra(infra, infra_path)
            server = DummyServer()
            fake_session = FakeServerSession()
            fake_ctx = FakeContext("session-a", fake_session)
            tools = [
                ToolInfo(
                    name="browser_navigate",
                    description="Navigate",
                    input_schema={
                        "type": "object",
                        "properties": {"url": {"type": "string"}},
                        "required": ["url"],
                    },
                ),
                ToolInfo(
                    name="browser_snapshot",
                    description="Snapshot",
                    input_schema={"type": "object", "properties": {}},
                ),
            ]
            FakeManagedMcpSession.created.clear()

            with (
                patch("mtp.adapters.mcp_server.list_tools_sync", return_value=tools),
                patch("mtp.core.session_manager.ManagedMcpSession", FakeManagedMcpSession),
            ):
                mtp = MCPAdapter(aggregate=False, infra_path=infra_path)
                mtp._register_mcp_tools(server, set())

                navigate = server.tools.get("playwright.browser_navigate")
                snapshot = server.tools.get("playwright.browser_snapshot")
                self.assertIsNotNone(navigate)
                self.assertIsNotNone(snapshot)

                navigate_result = asyncio.run(navigate(url="https://example.com", ctx=fake_ctx))
                self.assertEqual(navigate_result, {"url": "https://example.com"})
                self.assertEqual(len(FakeManagedMcpSession.created), 1)

                snapshot_result = asyncio.run(snapshot(ctx=fake_ctx))
                self.assertEqual(snapshot_result, {"url": "https://example.com"})
                self.assertEqual(len(FakeManagedMcpSession.created), 1)

                self.assertEqual(len(fake_session._exit_stack.callbacks), 1)
                asyncio.run(fake_session._exit_stack.callbacks[0]())
                self.assertTrue(FakeManagedMcpSession.created[0].closed)
