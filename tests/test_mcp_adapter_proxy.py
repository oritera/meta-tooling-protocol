import asyncio
import inspect
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import AsyncMock, patch

from mtp.core.mcp_client import ToolCallResult, ToolInfo
from mtp.infra.models import InfraManager, McpInfra, save_infra
from mtp.adapters import MCPAdapter
from mtp.infra.registry import Registry
from mtp.runtime import Instance


class DummyServer:
    def __init__(self) -> None:
        self.tools: dict[str, object] = {}

    def tool(self, name: str, description: str = ""):
        def decorator(func):
            self.tools[name] = func
            return func

        return decorator


def _write_single_mcp_infra(tmp_dir: str, entry: McpInfra) -> Path:
    infra = InfraManager(infras=[entry])
    infra_path = Path(tmp_dir) / "infra.yaml"
    save_infra(infra, infra_path)
    return infra_path


def _playwright_tools() -> list[ToolInfo]:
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


class FakeManagedPlaywrightSession:
    created: list["FakeManagedPlaywrightSession"] = []

    def __init__(self, _entry: McpInfra) -> None:
        self.closed = False
        self.page_url = "about:blank"
        FakeManagedPlaywrightSession.created.append(self)

    async def list_tools(self) -> list[ToolInfo]:
        return _playwright_tools()

    async def call_tool(self, tool_name: str, arguments: dict[str, object]) -> ToolCallResult | dict[str, str]:
        if tool_name == "browser_navigate":
            self.page_url = str(arguments["url"])
        return {"url": self.page_url}

    async def close(self) -> None:
        self.closed = True


class McpAdapterProxyTests(TestCase):
    def test_runtime_tools_require_explicit_instance_lifecycle(self) -> None:
        server = DummyServer()
        mtp = MCPAdapter(aggregate=False, registry=Registry())
        mtp._register_tools(server)

        self.assertEqual(
            set(server.tools),
            {"new_instance", "close_instance", "list_instances", "python_exec"},
        )

        instance_id = asyncio.run(server.tools["new_instance"]())
        listed = asyncio.run(server.tools["list_instances"]())
        self.assertIn(instance_id, [info.id for info in listed])

        result = asyncio.run(
            server.tools["python_exec"](
                code="value = 21\nresult = value * 2",
                instance_id=instance_id,
            )
        )
        closed = asyncio.run(server.tools["close_instance"](instance_id=instance_id))

        self.assertIsInstance(instance_id, str)
        self.assertEqual(result.result, 42)
        self.assertEqual(result.instance_id, instance_id)
        self.assertTrue(closed)
        self.assertNotIn(
            instance_id,
            [info.id for info in asyncio.run(server.tools["list_instances"]())],
        )

    def test_python_exec_unknown_instance_id_raises_actionable_error(self) -> None:
        server = DummyServer()
        mtp = MCPAdapter(aggregate=False, registry=Registry())
        mtp._register_tools(server)

        with self.assertRaises(RuntimeError) as ctx:
            asyncio.run(
                server.tools["python_exec"](
                    code="x = 1",
                    instance_id="default",
                )
            )

        message = str(ctx.exception)
        self.assertIn("'default' not found", message)
        self.assertIn("Omit instance_id", message)
        self.assertIn("list_instances()", message)

    def test_python_exec_without_instance_id_auto_creates(self) -> None:
        server = DummyServer()
        mtp = MCPAdapter(aggregate=False, registry=Registry())
        mtp._register_tools(server)

        result = asyncio.run(
            server.tools["python_exec"](code="x = 21\nresult = x * 2")
        )

        self.assertEqual(result.result, 42)
        self.assertIsInstance(result.instance_id, str)
        self.assertTrue(result.instance_id)

        # Reusing the auto-created id preserves state across calls.
        followup = asyncio.run(
            server.tools["python_exec"](
                code="result = x + 1",
                instance_id=result.instance_id,
            )
        )
        self.assertEqual(followup.result, 22)
        self.assertEqual(followup.instance_id, result.instance_id)

        asyncio.run(server.tools["close_instance"](instance_id=result.instance_id))

    def test_new_instance_with_explicit_id_and_description(self) -> None:
        server = DummyServer()
        mtp = MCPAdapter(aggregate=False, registry=Registry())
        mtp._register_tools(server)

        returned = asyncio.run(
            server.tools["new_instance"](id="alpha", description="scan lane")
        )
        self.assertEqual(returned, "alpha")

        listed = asyncio.run(server.tools["list_instances"]())
        entry = next((info for info in listed if info.id == "alpha"), None)
        self.assertIsNotNone(entry)
        self.assertEqual(entry.description, "scan lane")
        self.assertFalse(entry.busy)
        self.assertEqual(entry.job_count, 0)

        # Duplicate id raises.
        from mtp.runtime import InstanceIdConflictError

        with self.assertRaises(InstanceIdConflictError):
            asyncio.run(server.tools["new_instance"](id="alpha"))

        asyncio.run(server.tools["close_instance"](instance_id="alpha"))

    def test_aggregate_single_infra_path_resolves_relative_python_tools(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            root = Path(tmp_dir)
            tools_dir = root / "tools"
            tools_dir.mkdir()
            (tools_dir / "alpha.py").write_text(
                "\n".join([
                    'from mtp.core.docgen import namespace, toolset, tool',
                    '',
                    'namespace("alpha")',
                    'toolset("alpha")',
                    '',
                    '@tool()',
                    'def ping() -> str:',
                    '    return "pong"',
                    '',
                ]),
                encoding="utf-8",
            )
            infra_path = root / "infra.yaml"
            infra_path.write_text(
                "\n".join([
                    "infras:",
                    "- type: python",
                    "  name: alpha",
                    "  path: tools/alpha.py",
                    "",
                ]),
                encoding="utf-8",
            )

            server = DummyServer()
            mtp = MCPAdapter(aggregate=True, infra_path=infra_path)
            mtp._register_aggregate_tools(server, set())

            func = server.tools.get("alpha.alpha.ping")
            self.assertIsNotNone(func)
            self.assertEqual(func(), "pong")

    def test_aggregate_registry_tool_uses_adapter_instance_hooks(self) -> None:
        registry = Registry()
        registry.register_namespace("calc", None)
        registry.register_namespace_tool("calc", "add", lambda a, b: a + b)
        calls: list[tuple[str, dict[str, object]]] = []

        def hook(event: str, payload: dict[str, object]) -> dict[str, object] | None:
            calls.append((event, payload))
            if event == "before_mtp_tool_call":
                return {"kwargs": {"a": 4, "b": 5}}
            return None

        instance = Instance(heap={})
        instance.exec_hook = hook
        server = DummyServer()

        mtp = MCPAdapter(aggregate=True, registry=registry, instance=instance)
        mtp._register_aggregate_tools(server, set())

        func = server.tools.get("calc.add")
        self.assertIsNotNone(func)
        self.assertEqual(func(a=1, b=2), 9)
        self.assertEqual(calls[0][0], "before_mtp_tool_call")
        self.assertEqual(calls[0][1]["qualified_name"], "calc.add")
        self.assertEqual(calls[0][1]["kwargs"], {"a": 1, "b": 2})
        self.assertEqual(calls[1][0], "after_mtp_tool_call")
        self.assertEqual(calls[1][1]["result"], 9)

    def test_aggregate_registry_supports_function_toolsets(self) -> None:
        registry = Registry()
        registry.register_namespace("agent", None)
        registry.register_toolset("agent", "agent", None)

        async def subagent(prompt: str, *, description: str = "") -> dict[str, str]:
            return {"prompt": prompt, "description": description}

        registry.register_tool("agent", "agent", "subagent", subagent)

        server = DummyServer()
        mtp = MCPAdapter(aggregate=True, registry=registry)
        mtp._register_aggregate_tools(server, set())

        func = server.tools.get("agent.agent.subagent")
        self.assertIsNotNone(func)

    def test_registers_and_calls_proxy_tool(self) -> None:
        entry = McpInfra(
            type="mcp",
            name="github",
            transport="stdio",
            command="dummy",
        )

        with tempfile.TemporaryDirectory() as tmp_dir:
            infra_path = _write_single_mcp_infra(tmp_dir, entry)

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

    def test_proxy_tool_uses_adapter_instance_hooks(self) -> None:
        entry = McpInfra(
            type="mcp",
            name="github",
            transport="stdio",
            command="dummy",
        )

        with tempfile.TemporaryDirectory() as tmp_dir:
            infra_path = _write_single_mcp_infra(tmp_dir, entry)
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
            calls: list[tuple[str, dict[str, object]]] = []

            def hook(event: str, payload: dict[str, object]) -> dict[str, object] | None:
                calls.append((event, payload))
                if event == "before_mtp_tool_call":
                    return {"kwargs": {"text": "rewritten"}}
                return None

            instance = Instance(heap={})
            instance.exec_hook = hook

            with patch("mtp.adapters.mcp_server.list_tools_sync", return_value=[tool_info]), patch(
                "mtp.adapters.mcp_server.call_tool", new=AsyncMock(return_value={"ok": True})
            ) as mock_call:
                mtp = MCPAdapter(aggregate=False, infra_path=infra_path, instance=instance)
                mtp._register_mcp_tools(server, set())

                func = server.tools.get("github.echo")
                self.assertIsNotNone(func)
                result = asyncio.run(func(text="hi"))

            self.assertEqual(result, {"ok": True})
            self.assertEqual(calls[0][0], "before_mtp_tool_call")
            self.assertEqual(calls[0][1]["qualified_name"], "github.echo")
            self.assertEqual(calls[0][1]["kwargs"], {"text": "hi"})
            self.assertEqual(calls[1][0], "after_mtp_tool_call")
            self.assertEqual(calls[1][1]["result"], {"ok": True})
            mock_call.assert_awaited_once_with(entry, "echo", {"text": "rewritten"})

    def test_register_mcp_tools_fails_fast_when_tool_listing_fails(self) -> None:
        entry = McpInfra(
            type="mcp",
            name="github",
            transport="stdio",
            command="dummy",
        )

        with tempfile.TemporaryDirectory() as tmp_dir:
            infra_path = _write_single_mcp_infra(tmp_dir, entry)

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

        with tempfile.TemporaryDirectory() as tmp_dir:
            infra_path = _write_single_mcp_infra(tmp_dir, entry)
            server = DummyServer()
            fake_session = FakeServerSession()
            fake_ctx = FakeContext("session-a", fake_session)
            tools = _playwright_tools()
            FakeManagedPlaywrightSession.created.clear()

            with (
                patch("mtp.adapters.mcp_server.list_tools_sync", return_value=tools),
                patch("mtp.core.session_manager.ManagedMcpSession", FakeManagedPlaywrightSession),
            ):
                mtp = MCPAdapter(aggregate=False, infra_path=infra_path)
                mtp._register_mcp_tools(server, set())

                navigate = server.tools.get("playwright.browser_navigate")
                snapshot = server.tools.get("playwright.browser_snapshot")
                self.assertIsNotNone(navigate)
                self.assertIsNotNone(snapshot)

                navigate_result = asyncio.run(navigate(url="https://example.com", ctx=fake_ctx))
                self.assertEqual(navigate_result, {"url": "https://example.com"})
                self.assertEqual(len(FakeManagedPlaywrightSession.created), 1)

                snapshot_result = asyncio.run(snapshot(ctx=fake_ctx))
                self.assertEqual(snapshot_result, {"url": "https://example.com"})
                self.assertEqual(len(FakeManagedPlaywrightSession.created), 1)

                self.assertEqual(len(fake_session._exit_stack.callbacks), 1)
                asyncio.run(fake_session._exit_stack.callbacks[0]())
                self.assertTrue(FakeManagedPlaywrightSession.created[0].closed)
