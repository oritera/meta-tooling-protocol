from __future__ import annotations

import inspect
import json
import sys
import threading
import uuid
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlparse

import httpx
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from mtp.adapters.api import APIAdapter
from mtp.cli import app as cli_app
from mtp.cli.commands.call import CallRequest, _call_context, _execute_registry_request, _load_state
from mtp.core.aio import run_sync
from mtp.core.mcp_client import ToolCallResult, ToolInfo
from mtp.core.loader import load_all
from mtp.core import openapi_doc as openapi_doc_module
from mtp.infra.models import CmdInfra, CmdTool, InfraManager, McpInfra, OpenApiInfra, PythonInfra, load_infra, save_infra
from mtp.infra.registry import Registry
from mtp.runtime import Instance, reset_instance, set_instance


runner = CliRunner()


def _write_python_infra(
    tmp_path: Path,
    *,
    namespace: str,
    module_name: str,
    source: str,
) -> Path:
    infra_path = tmp_path / f"{namespace}.infra.yaml"
    tool_path = tmp_path / f"{namespace}.py"
    tool_path.write_text(source, encoding="utf-8")
    save_infra(
        InfraManager(
            infras=[
                PythonInfra(
                    type="python",
                    name=namespace,
                    path=str(tool_path),
                    module=module_name,
                )
            ]
        ),
        infra_path,
    )
    return infra_path


@contextmanager
def _python_infra_module(
    tmp_path: Path,
    *,
    namespace: str,
    module_name: str,
    source: str,
):
    infra_path = _write_python_infra(
        tmp_path,
        namespace=namespace,
        module_name=module_name,
        source=source,
    )
    try:
        yield infra_path
    finally:
        sys.modules.pop(module_name, None)


def _mock_with_session_sync(tools: list[ToolInfo], result: ToolCallResult):
    class FakeClient:
        async def list_tools(self) -> list[ToolInfo]:
            return tools

        async def call_tool(self, tool_name: str, arguments: dict[str, object]) -> ToolCallResult:
            FakeClient.last_call = (tool_name, arguments)
            return result

    FakeClient.last_call = None

    def runner(entry, callback):
        value = callback(FakeClient())
        if inspect.isawaitable(value):
            return run_sync(value)
        return value

    runner.last_call = FakeClient
    return runner


@contextmanager
def _echo_openapi_server():
    class Handler(BaseHTTPRequestHandler):
        received: dict[str, object] = {}

        def do_PUT(self) -> None:
            parsed = urlparse(self.path)
            body_size = int(self.headers.get("Content-Length", "0"))
            body_raw = self.rfile.read(body_size).decode("utf-8") if body_size else ""
            payload = json.loads(body_raw) if body_raw else None
            Handler.received = {
                "path": parsed.path,
                "query": {key: values[-1] for key, values in parse_qs(parsed.query).items()},
                "headers": {
                    "X-Trace": self.headers.get("X-Trace"),
                    "X-Extra": self.headers.get("X-Extra"),
                },
                "body": payload,
            }
            response = json.dumps(Handler.received).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server, Handler
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def _build_api_client(infra_path: Path) -> TestClient:
    infra = load_infra(infra_path)
    registry = Registry()
    load_all(infra, registry=registry)
    return TestClient(APIAdapter(registry=registry, infra=infra, infra_path=infra_path).app(path="/mtp"))


def test_call_lists_targets_and_renders_dynamic_help_for_local_tools(tmp_path: Path) -> None:
    namespace = f"calc_{uuid.uuid4().hex[:8]}"
    module_name = f"mtp_dynamic.{namespace}"
    with _python_infra_module(
        tmp_path,
        namespace=namespace,
        module_name=module_name,
        source="\n".join(
            [
                "from mtp.core.docgen import namespace, toolset, tool",
                "",
                f"namespace('{namespace}')",
                "",
                "@toolset('math')",
                "class MathTools:",
                "    \"\"\"Math helpers.\"\"\"",
                "",
                "    @tool",
                "    def add(self, a: int, b: int) -> int:",
                "        return a + b",
            ]
        ),
    ) as infra_path:
        root = runner.invoke(cli_app.app, ["call", "--list", "--infra", str(infra_path)])
        assert root.exit_code == 0
        assert namespace in root.stdout
        assert "python" in root.stdout

        namespace_list = runner.invoke(cli_app.app, ["call", namespace, "--list", "--infra", str(infra_path)])
        assert namespace_list.exit_code == 0
        assert "math" in namespace_list.stdout

        toolset_list = runner.invoke(cli_app.app, ["call", namespace, "math", "--list", "--infra", str(infra_path)])
        assert toolset_list.exit_code == 0
        assert "add" in toolset_list.stdout

        help_result = runner.invoke(
            cli_app.app,
            ["call", namespace, "math", "add", "--help", "--infra", str(infra_path)],
        )
        assert help_result.exit_code == 0
        assert "--a" in help_result.stdout
        assert "--b" in help_result.stdout
        assert "--json" in help_result.stdout


def test_call_local_flags_merge_json_and_dotted_targets(tmp_path: Path) -> None:
    namespace = f"calc_{uuid.uuid4().hex[:8]}"
    module_name = f"mtp_dynamic.{namespace}"
    with _python_infra_module(
        tmp_path,
        namespace=namespace,
        module_name=module_name,
        source="\n".join(
            [
                "from mtp.core.docgen import namespace, toolset, tool",
                "",
                f"namespace('{namespace}')",
                "",
                "@toolset('math')",
                "class MathTools:",
                "    @tool",
                "    def add(self, a: int, b: int) -> int:",
                "        return a + b",
            ]
        ),
    ) as infra_path:
        result = runner.invoke(
            cli_app.app,
            ["call", namespace, "math", "add", "--a", "2", "--b", "3", "--infra", str(infra_path)],
        )
        assert result.exit_code == 0
        assert json.loads(result.stdout) == 5

        merged = runner.invoke(
            cli_app.app,
            [
                "call",
                f"{namespace}.math.add",
                "--json",
                '{"a": 1, "b": 2}',
                "--b",
                "7",
                "--infra",
                str(infra_path),
            ],
        )
        assert merged.exit_code == 0
        assert json.loads(merged.stdout) == 8


def test_call_local_registry_path_dispatches_inner_tool_hook(tmp_path: Path) -> None:
    namespace = f"calc_{uuid.uuid4().hex[:8]}"
    module_name = f"mtp_dynamic.{namespace}"
    with _python_infra_module(
        tmp_path,
        namespace=namespace,
        module_name=module_name,
        source="\n".join(
            [
                "from mtp.core.docgen import namespace, toolset, tool",
                "",
                f"namespace('{namespace}')",
                "",
                "@toolset('math')",
                "class MathTools:",
                "    @tool",
                "    def add(self, a: int, b: int) -> int:",
                "        return a + b",
            ]
        ),
    ) as infra_path:
        state = _load_state(infra_path)
        calls: list[tuple[str, dict[str, object]]] = []

        def hook(event: str, payload: dict[str, object]) -> dict[str, object] | None:
            calls.append((event, payload))
            if event == "before_mtp_tool_call":
                return {"kwargs": {"a": 4, "b": 5}}
            return None

        instance = Instance(heap={})
        instance.exec_hook = hook
        token = set_instance(instance)
        try:
            with _call_context(state):
                result = _execute_registry_request(
                    state,
                    CallRequest(
                        path_parts=(namespace, "math", "add"),
                        cli_args=("--a", "1", "--b", "2"),
                    ),
                )
        finally:
            reset_instance(token)

        assert result == 9
        assert calls[0][0] == "before_mtp_tool_call"
        assert calls[0][1]["qualified_name"] == f"{namespace}.math.add"
        assert calls[0][1]["kwargs"] == {"a": 1, "b": 2}
        assert calls[1][0] == "after_mtp_tool_call"
        assert calls[1][1]["result"] == 9


def test_call_namespace_and_toolset_direct_invocation_for_single_tool_async_toolset(tmp_path: Path) -> None:
    namespace = f"async_{uuid.uuid4().hex[:8]}"
    module_name = f"mtp_dynamic.{namespace}"
    with _python_infra_module(
        tmp_path,
        namespace=namespace,
        module_name=module_name,
        source="\n".join(
            [
                "from mtp.core.docgen import namespace, toolset, tool",
                "",
                f"namespace('{namespace}')",
                "",
                "@toolset('echo')",
                "class EchoTools:",
                "    @tool",
                "    async def echo(self, value: str) -> str:",
                "        return value",
            ]
        ),
    ) as infra_path:
        namespace_call = runner.invoke(
            cli_app.app,
            ["call", namespace, "--value", "ok", "--infra", str(infra_path)],
        )
        assert namespace_call.exit_code == 0
        assert json.loads(namespace_call.stdout) == "ok"

        toolset_call = runner.invoke(
            cli_app.app,
            ["call", namespace, "echo", "--value", "toolset", "--infra", str(infra_path)],
        )
        assert toolset_call.exit_code == 0
        assert json.loads(toolset_call.stdout) == "toolset"


def test_call_cmd_targets_project_dynamic_flags(tmp_path: Path) -> None:
    namespace = f"cmd_{uuid.uuid4().hex[:8]}"
    infra_path = tmp_path / "infra.yaml"
    save_infra(
        InfraManager(
            infras=[
                CmdInfra(
                    type="cmd",
                    name=namespace,
                    tools=[
                        CmdTool(
                            name=namespace,
                            command=sys.executable,
                        )
                    ],
                )
            ]
        ),
        infra_path,
    )

    help_result = runner.invoke(cli_app.app, ["call", namespace, "--help", "--infra", str(infra_path)])
    assert help_result.exit_code == 0
    assert "--args" in help_result.stdout
    assert "--cwd" in help_result.stdout
    assert "--env" in help_result.stdout

    result = runner.invoke(
        cli_app.app,
        [
            "call",
            namespace,
            "--args",
            '["-c", "print(123)"]',
            "--infra",
            str(infra_path),
        ],
    )
    assert result.exit_code == 0
    payload = json.loads(result.stdout)
    assert payload["returncode"] == 0
    assert "123" in payload["stdout"]


def test_call_mcp_targets_support_list_help_and_invoke(tmp_path: Path) -> None:
    namespace = f"mcp_{uuid.uuid4().hex[:8]}"
    infra_path = tmp_path / "infra.yaml"
    save_infra(
        InfraManager(
            infras=[
                McpInfra(
                    type="mcp",
                    name=namespace,
                    transport="stdio",
                    command="dummy",
                )
            ]
        ),
        infra_path,
    )

    tools = [
        ToolInfo(
            name="echo",
            description="Echo text.",
            input_schema={
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "Text to echo"},
                    "times": {"type": "integer"},
                },
                "required": ["text"],
            },
        )
    ]

    session_runner = _mock_with_session_sync(
        tools,
        ToolCallResult(content=[{"type": "text", "text": "done"}], is_error=False),
    )

    with patch("mtp.cli.commands.call.with_session_sync", side_effect=session_runner):
        namespace_list = runner.invoke(cli_app.app, ["call", namespace, "--list", "--infra", str(infra_path)])
        assert namespace_list.exit_code == 0
        assert "echo" in namespace_list.stdout

        help_result = runner.invoke(cli_app.app, ["call", namespace, "echo", "--help", "--infra", str(infra_path)])
        assert help_result.exit_code == 0
        assert "--text" in help_result.stdout
        assert "--times" in help_result.stdout
        assert "--json" in help_result.stdout

        invoke_result = runner.invoke(
            cli_app.app,
            [
                "call",
                namespace,
                "echo",
                "--json",
                '{"text": "hello"}',
                "--times",
                "2",
                "--infra",
                str(infra_path),
            ],
        )
        assert invoke_result.exit_code == 0
        assert json.loads(invoke_result.stdout) == {
            "content": [{"type": "text", "text": "done"}],
            "is_error": False,
        }
        assert session_runner.last_call.last_call == ("echo", {"text": "hello", "times": 2})


def test_call_mcp_registry_path_dispatches_inner_tool_hook(tmp_path: Path) -> None:
    namespace = f"mcp_{uuid.uuid4().hex[:8]}"
    infra_path = tmp_path / "infra.yaml"
    save_infra(
        InfraManager(
            infras=[
                McpInfra(
                    type="mcp",
                    name=namespace,
                    transport="stdio",
                    command="dummy",
                )
            ]
        ),
        infra_path,
    )
    tools = [
        ToolInfo(
            name="echo",
            description="Echo text.",
            input_schema={
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        )
    ]
    session_runner = _mock_with_session_sync(
        tools,
        ToolCallResult(content=[{"type": "text", "text": "done"}], is_error=False),
    )
    state = _load_state(infra_path)
    calls: list[tuple[str, dict[str, object]]] = []

    def hook(event: str, payload: dict[str, object]) -> dict[str, object] | None:
        calls.append((event, payload))
        if event == "before_mtp_tool_call":
            return {"kwargs": {"text": "rewritten"}}
        return None

    instance = Instance(heap={})
    instance.exec_hook = hook
    token = set_instance(instance)
    try:
        with patch("mtp.cli.commands.call.with_session_sync", side_effect=session_runner):
            with _call_context(state):
                result = _execute_registry_request(
                    state,
                    CallRequest(
                        path_parts=(namespace, "echo"),
                        cli_args=("--text", "hello"),
                    ),
                )
    finally:
        reset_instance(token)

    assert isinstance(result, ToolCallResult)
    assert calls[0][0] == "before_mtp_tool_call"
    assert calls[0][1]["qualified_name"] == f"{namespace}.echo"
    assert calls[0][1]["kwargs"] == {"text": "hello"}
    assert calls[1][0] == "after_mtp_tool_call"
    assert calls[1][1]["result"] == {
        "content": [{"type": "text", "text": "done"}],
        "is_error": False,
    }
    assert session_runner.last_call.last_call == ("echo", {"text": "rewritten"})


def test_call_direct_mcp_url_supports_list_help_and_invoke() -> None:
    tools = [
        ToolInfo(
            name="playwright.browser_navigate",
            description="Navigate to a URL.",
            input_schema={
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Target URL"},
                },
                "required": ["url"],
            },
        )
    ]
    session_runner = _mock_with_session_sync(
        tools,
        ToolCallResult(content=[{"type": "text", "text": "done"}], is_error=False),
    )

    with patch("mtp.cli.commands.call.with_session_sync", side_effect=session_runner):
        namespace_list = runner.invoke(cli_app.app, ["call", "--mcp-url", "http://example.com/mcp", "--list"])
        assert namespace_list.exit_code == 0
        assert "playwright.browser_navigate" in namespace_list.stdout

        help_result = runner.invoke(
            cli_app.app,
            ["call", "--mcp-url", "http://example.com/mcp", "playwright.browser_navigate", "--help"],
        )
        assert help_result.exit_code == 0
        assert "--url" in help_result.stdout
        assert "--json" in help_result.stdout

        invoke_result = runner.invoke(
            cli_app.app,
            [
                "call",
                "--mcp-url",
                "http://example.com/mcp",
                "playwright",
                "browser_navigate",
                "--url",
                "https://example.com",
            ],
        )
        assert invoke_result.exit_code == 0
        assert json.loads(invoke_result.stdout) == {
            "content": [{"type": "text", "text": "done"}],
            "is_error": False,
        }
        assert session_runner.last_call.last_call == ("playwright.browser_navigate", {"url": "https://example.com"})


def test_call_api_url_uses_structured_tool_endpoints() -> None:
    calls: list[tuple[str, dict[str, object]]] = []
    session_id = "session-demo"

    def _fake_post(url: str, *, json: dict[str, object], timeout: int):
        calls.append((url, json))
        request = httpx.Request("POST", url)
        if url.endswith("/tool_resolve"):
            mode = json.get("mode")
            content = "Target: root\n\nChildren:\n  demo                 tool, callable" if mode == "list" else "usage: mtp call demo --value VALUE"
            return httpx.Response(200, json={"content": content}, request=request)
        if url.endswith("/tool_call"):
            return httpx.Response(200, json={"result": {"ok": True}}, request=request)
        raise AssertionError(url)

    with patch("mtp.cli.commands.call.httpx.post", side_effect=_fake_post):
        list_result = runner.invoke(
            cli_app.app,
            ["call", "--api-url", "http://example.com/mtp", "--session", session_id, "--list"],
        )
        assert list_result.exit_code == 0
        assert "Target: root" in list_result.stdout

        help_result = runner.invoke(
            cli_app.app,
            ["call", "--api-url", "http://example.com/mtp", "--session", session_id, "demo", "--help"],
        )
        assert help_result.exit_code == 0
        assert "usage: mtp call demo" in help_result.stdout

        invoke_result = runner.invoke(
            cli_app.app,
            [
                "call",
                "--api-url",
                "http://example.com/mtp",
                "--session",
                session_id,
                "demo",
                "--json",
                '{"a": 1}',
                "--b",
                "2",
            ],
        )
        assert invoke_result.exit_code == 0
        assert json.loads(invoke_result.stdout) == {"ok": True}

    assert calls[0] == (
        "http://example.com/mtp/tool_resolve",
        {"session_id": session_id, "path_parts": [], "mode": "list", "headers": {}},
    )
    assert calls[1] == (
        "http://example.com/mtp/tool_resolve",
        {"session_id": session_id, "path_parts": ["demo"], "mode": "help", "headers": {}},
    )
    assert calls[2] == (
        "http://example.com/mtp/tool_call",
        {
            "session_id": session_id,
            "path_parts": ["demo"],
            "json_payload": '{"a": 1}',
            "cli_args": ["--b", "2"],
            "headers": {},
            "base_url": None,
        },
    )


def test_call_api_url_requires_session() -> None:
    result = runner.invoke(cli_app.app, ["call", "--api-url", "http://example.com/mtp", "--list"])
    assert result.exit_code == 1
    assert "--session is required with --api-url" in result.output


def test_call_rejects_conflicting_mcp_url_and_infra(tmp_path: Path) -> None:
    infra_path = tmp_path / "infra.yaml"
    save_infra(InfraManager(), infra_path)

    result = runner.invoke(
        cli_app.app,
        ["call", "--mcp-url", "http://example.com/mcp", "--infra", str(infra_path), "--list"],
    )
    assert result.exit_code == 1
    assert "Cannot combine --mcp-url with --infra or --global" in result.output


def test_api_adapter_tool_endpoints_execute_local_registry_target(tmp_path: Path) -> None:
    namespace = f"calc_{uuid.uuid4().hex[:8]}"
    module_name = f"mtp_dynamic.{namespace}"
    with _python_infra_module(
        tmp_path,
        namespace=namespace,
        module_name=module_name,
        source="\n".join(
            [
                "from mtp.core.docgen import namespace, toolset, tool",
                "",
                f"namespace('{namespace}')",
                "",
                "@toolset('math')",
                "class MathTools:",
                "    @tool",
                "    def add(self, a: int, b: int) -> int:",
                "        return a + b",
            ]
        ),
    ) as infra_path:
        with _build_api_client(infra_path) as client:
            resolved = client.post(
                "/mtp/tool_resolve",
                json={"session_id": "local-session", "path_parts": [namespace], "mode": "list"},
            )
            assert resolved.status_code == 200
            assert "math" in resolved.json()["content"]

            help_result = client.post(
                "/mtp/tool_resolve",
                json={"session_id": "local-session", "path_parts": [namespace, "math", "add"], "mode": "help"},
            )
            assert help_result.status_code == 200
            assert "--a" in help_result.json()["content"]
            assert "--b" in help_result.json()["content"]

            call_result = client.post(
                "/mtp/tool_call",
                json={
                    "session_id": "local-session",
                    "path_parts": [namespace, "math", "add"],
                    "cli_args": ["--a", "2", "--b", "3"],
                },
            )
            assert call_result.status_code == 200
            assert call_result.json()["result"] == 5


def test_api_adapter_tool_endpoints_execute_mcp_registry_target(tmp_path: Path) -> None:
    namespace = f"mcp_{uuid.uuid4().hex[:8]}"
    infra_path = tmp_path / "infra.yaml"
    save_infra(
        InfraManager(
            infras=[
                McpInfra(
                    type="mcp",
                    name=namespace,
                    transport="stdio",
                    command="dummy",
                )
            ]
        ),
        infra_path,
    )

    tools = [
        ToolInfo(
            name="echo",
            description="Echo text.",
            input_schema={
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "times": {"type": "integer"},
                },
                "required": ["text"],
            },
        )
    ]
    list_tools = AsyncMock(return_value=tools)
    call_tool = AsyncMock(
        return_value=ToolCallResult(content=[{"type": "text", "text": "done"}], is_error=False)
    )
    with (
        _build_api_client(infra_path) as client,
        patch("mtp.core.session_manager.ManagedMcpSession.list_tools", new=list_tools),
        patch("mtp.core.session_manager.ManagedMcpSession.call_tool", new=call_tool),
    ):
        resolved = client.post(
            "/mtp/tool_resolve",
            json={"session_id": "mcp-session", "path_parts": [namespace], "mode": "list"},
        )
        assert resolved.status_code == 200
        assert "echo" in resolved.json()["content"]

        call_result = client.post(
            "/mtp/tool_call",
            json={
                "session_id": "mcp-session",
                "path_parts": [namespace, "echo"],
                "json_payload": '{"text": "hello"}',
                "cli_args": ["--times", "2"],
            },
        )
        assert call_result.status_code == 200
        assert call_result.json()["result"] == {
            "content": [{"type": "text", "text": "done"}],
            "is_error": False,
        }
        assert call_tool.await_args.args == ("echo", {"text": "hello", "times": 2})


def test_api_adapter_mcp_sessions_are_reused_and_closeable(tmp_path: Path) -> None:
    namespace = f"mcp_{uuid.uuid4().hex[:8]}"
    infra_path = tmp_path / "infra.yaml"
    save_infra(
        InfraManager(
            infras=[
                McpInfra(
                    type="mcp",
                    name=namespace,
                    transport="stdio",
                    command="dummy",
                )
            ]
        ),
        infra_path,
    )

    tools = [
        ToolInfo(
            name="browser_navigate",
            description="Navigate to a URL.",
            input_schema={
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"],
            },
        ),
        ToolInfo(
            name="browser_snapshot",
            description="Capture page state.",
            input_schema={"type": "object", "properties": {}},
        ),
    ]

    class FakeManagedMcpSession:
        created: list["FakeManagedMcpSession"] = []

        def __init__(self, entry: McpInfra) -> None:
            self.entry = entry
            self.closed = False
            self.current_url = "about:blank"
            FakeManagedMcpSession.created.append(self)

        async def list_tools(self) -> list[ToolInfo]:
            return tools

        async def call_tool(self, tool_name: str, arguments: dict[str, object]) -> ToolCallResult:
            if tool_name == "browser_navigate":
                self.current_url = str(arguments["url"])
            return ToolCallResult(
                content=[{"type": "text", "text": self.current_url}],
                is_error=False,
            )

        async def close(self) -> None:
            self.closed = True

    with (
        patch("mtp.core.session_manager.ManagedMcpSession", FakeManagedMcpSession),
        _build_api_client(infra_path) as client,
    ):
        navigate = client.post(
            "/mtp/tool_call",
            json={
                "session_id": "session-a",
                "path_parts": [namespace, "browser_navigate"],
                "cli_args": ["--url", "https://example.com/a"],
            },
        )
        assert navigate.status_code == 200
        assert navigate.json()["result"]["content"][0]["text"] == "https://example.com/a"
        assert len(FakeManagedMcpSession.created) == 1

        snapshot = client.post(
            "/mtp/tool_call",
            json={
                "session_id": "session-a",
                "path_parts": [namespace, "browser_snapshot"],
            },
        )
        assert snapshot.status_code == 200
        assert snapshot.json()["result"]["content"][0]["text"] == "https://example.com/a"
        assert len(FakeManagedMcpSession.created) == 1

        other_session = client.post(
            "/mtp/tool_call",
            json={
                "session_id": "session-b",
                "path_parts": [namespace, "browser_snapshot"],
            },
        )
        assert other_session.status_code == 200
        assert other_session.json()["result"]["content"][0]["text"] == "about:blank"
        assert len(FakeManagedMcpSession.created) == 2

        close_result = client.post("/mtp/session_close", json={"session_id": "session-a"})
        assert close_result.status_code == 200
        assert close_result.json() == {"closed": True}
        assert FakeManagedMcpSession.created[0].closed is True

        reopened = client.post(
            "/mtp/tool_call",
            json={
                "session_id": "session-a",
                "path_parts": [namespace, "browser_snapshot"],
            },
        )
        assert reopened.status_code == 200
        assert reopened.json()["result"]["content"][0]["text"] == "about:blank"
        assert len(FakeManagedMcpSession.created) == 3


def test_call_openapi_targets_project_flags_and_execute_http(tmp_path: Path) -> None:
    openapi_doc_module._OPENAPI_SPEC_CACHE.clear()

    namespace = f"petapi_{uuid.uuid4().hex[:8]}"
    spec_path = tmp_path / "openapi.json"
    spec_path.write_text(
        json.dumps(
            {
                "openapi": "3.0.0",
                "info": {"title": "Pet API"},
                "paths": {
                    "/pets/{pet_id}": {
                        "put": {
                            "operationId": "updatePet",
                            "tags": ["pets"],
                            "summary": "Update pet",
                            "parameters": [
                                {"name": "pet_id", "in": "path", "required": True, "schema": {"type": "integer"}},
                                {"name": "limit", "in": "query", "schema": {"type": "integer"}},
                                {"name": "X-Trace", "in": "header", "schema": {"type": "string"}},
                            ],
                            "requestBody": {
                                "required": True,
                                "content": {
                                    "application/json": {
                                        "schema": {
                                            "type": "object",
                                            "properties": {
                                                "name": {"type": "string"},
                                                "active": {"type": "boolean"},
                                            },
                                            "required": ["name"],
                                        }
                                    }
                                },
                            },
                        }
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    infra_path = tmp_path / "infra.yaml"
    save_infra(
        InfraManager(
            infras=[
                OpenApiInfra(type="openapi", name=namespace, source=str(spec_path))
            ]
        ),
        infra_path,
    )

    with _echo_openapi_server() as (server, handler):
        base_url = f"http://127.0.0.1:{server.server_address[1]}"

        namespace_list = runner.invoke(cli_app.app, ["call", namespace, "--list", "--infra", str(infra_path)])
        assert namespace_list.exit_code == 0
        assert "pets" in namespace_list.stdout

        help_result = runner.invoke(
            cli_app.app,
            ["call", namespace, "pets", "updatepet", "--help", "--infra", str(infra_path)],
        )
        assert help_result.exit_code == 0
        assert "--pet-id" in help_result.stdout
        assert "--limit" in help_result.stdout
        assert "--x-trace" in help_result.stdout
        assert "--name" in help_result.stdout

        invoke_result = runner.invoke(
            cli_app.app,
            [
                "call",
                namespace,
                "updatepet",
                "--pet-id",
                "7",
                "--limit",
                "2",
                "--x-trace",
                "trace-1",
                "--active",
                "true",
                "--name",
                "Fido",
                "--json",
                '{"extra": "field"}',
                "--header",
                "X-Extra=hdr",
                "--infra",
                str(infra_path),
                "--base-url",
                base_url,
            ],
        )
        assert invoke_result.exit_code == 0
        payload = json.loads(invoke_result.stdout)
        assert payload["path"] == "/pets/7"
        assert payload["query"] == {"limit": "2"}
        assert payload["headers"] == {"X-Trace": "trace-1", "X-Extra": "hdr"}
        assert payload["body"] == {"name": "Fido", "active": True, "extra": "field"}
        assert handler.received == payload


def test_api_adapter_tool_call_executes_openapi_registry_target(tmp_path: Path) -> None:
    openapi_doc_module._OPENAPI_SPEC_CACHE.clear()

    namespace = f"petapi_{uuid.uuid4().hex[:8]}"
    spec_path = tmp_path / "openapi.json"
    spec_path.write_text(
        json.dumps(
            {
                "openapi": "3.0.0",
                "info": {"title": "Pet API"},
                "paths": {
                    "/pets/{pet_id}": {
                        "put": {
                            "operationId": "updatePet",
                            "tags": ["pets"],
                            "parameters": [
                                {"name": "pet_id", "in": "path", "required": True, "schema": {"type": "integer"}},
                                {"name": "limit", "in": "query", "schema": {"type": "integer"}},
                                {"name": "X-Trace", "in": "header", "schema": {"type": "string"}},
                            ],
                            "requestBody": {
                                "required": True,
                                "content": {
                                    "application/json": {
                                        "schema": {
                                            "type": "object",
                                            "properties": {
                                                "name": {"type": "string"},
                                                "active": {"type": "boolean"},
                                            },
                                            "required": ["name"],
                                        }
                                    }
                                },
                            },
                        }
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    infra_path = tmp_path / "infra.yaml"
    save_infra(
        InfraManager(
            infras=[
                OpenApiInfra(type="openapi", name=namespace, source=str(spec_path))
            ]
        ),
        infra_path,
    )

    with _echo_openapi_server() as (server, handler), _build_api_client(infra_path) as client:
        base_url = f"http://127.0.0.1:{server.server_address[1]}"
        call_result = client.post(
            "/mtp/tool_call",
            json={
                "session_id": "openapi-session",
                "path_parts": [namespace, "updatepet"],
                "json_payload": '{"extra": "field"}',
                "cli_args": [
                    "--pet-id",
                    "7",
                    "--limit",
                    "2",
                    "--x-trace",
                    "trace-1",
                    "--active",
                    "true",
                    "--name",
                    "Fido",
                ],
                "headers": {"X-Extra": "hdr"},
                "base_url": base_url,
            },
        )
        assert call_result.status_code == 200
        payload = call_result.json()["result"]
        assert payload["path"] == "/pets/7"
        assert payload["query"] == {"limit": "2"}
        assert payload["headers"] == {"X-Trace": "trace-1", "X-Extra": "hdr"}
        assert payload["body"] == {"name": "Fido", "active": True, "extra": "field"}
        assert handler.received == payload


def test_call_rejects_invalid_json_and_non_callable_targets(tmp_path: Path) -> None:
    infra_path = tmp_path / "infra.yaml"
    save_infra(InfraManager(), infra_path)

    invalid_json = runner.invoke(
        cli_app.app,
        ["call", "demo", "--json", "[]", "--infra", str(infra_path)],
    )
    assert invalid_json.exit_code == 1
    assert "JSON arguments must be an object" in invalid_json.output

    namespace = f"math_{uuid.uuid4().hex[:8]}"
    module_name = f"mtp_dynamic.{namespace}"
    with _python_infra_module(
        tmp_path,
        namespace=namespace,
        module_name=module_name,
        source="\n".join(
            [
                "from mtp.core.docgen import namespace, toolset, tool",
                "",
                f"namespace('{namespace}')",
                "",
                "@toolset('math')",
                "class MathTools:",
                "    @tool",
                "    def add(self, a: int, b: int) -> int:",
                "        return a + b",
                "",
                "    @tool",
                "    def mul(self, a: int, b: int) -> int:",
                "        return a * b",
            ]
        ),
    ) as python_infra:
        non_callable = runner.invoke(
            cli_app.app,
            ["call", namespace, "math", "--infra", str(python_infra)],
        )
        assert non_callable.exit_code == 1
        assert "not callable" in non_callable.output
