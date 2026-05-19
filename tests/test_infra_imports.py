import os
import sys
import tempfile
import uuid
from contextlib import contextmanager
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from mtp.core.docgen import help_doc
from mtp.core.python_tools import load_tools
from mtp.infra.models import (
    CmdInfra,
    CmdTool,
    InfraManager,
    McpInfra,
    OpenApiInfra,
    PythonInfra,
    save_infra,
)
from mtp.infra.registry import Registry
from mtp.runtime import Instance


@contextmanager
def _infra_env(path: Path):
    prev = os.environ.get("MTP_INFRA")
    os.environ["MTP_INFRA"] = str(path)
    try:
        yield
    finally:
        if prev is None:
            os.environ.pop("MTP_INFRA", None)
        else:
            os.environ["MTP_INFRA"] = prev


def _clear_mtp_attr(name: str) -> None:
    import mtp.tools as tools

    if name in tools.__dict__:
        del tools.__dict__[name]


class InfraImportTests(TestCase):
    def test_load_tools_raises_for_missing_python_entry(self) -> None:
        registry = InfraManager(
            infras=[
                PythonInfra(
                    type="python",
                    name="missing_tools",
                    path="does-not-exist.py",
                    module="mtp_dynamic.missing_tools",
                )
            ]
        )

        with self.assertRaises(FileNotFoundError):
            load_tools(registry, registry=Registry())

    def test_instance_use_raises_when_toolset_instantiation_fails(self) -> None:
        reg = Registry()
        reg.register_namespace("broken", None)

        class BrokenToolset:
            def __init__(self) -> None:
                raise RuntimeError("boom")

            def ping(self) -> str:
                return "ok"

        reg.register_toolset("broken", "broken", BrokenToolset)
        reg.register_tool("broken", "broken", "ping", BrokenToolset.ping)

        from mtp.infra import set_context_registry, reset_context_registry

        token = set_context_registry(reg)
        try:
            with self.assertRaisesRegex(RuntimeError, "boom"):
                Instance().use("broken")
        finally:
            reset_context_registry(token)

    def test_instance_use_raises_for_unknown_namespace(self) -> None:
        with self.assertRaisesRegex(KeyError, "Unknown namespace: missing"):
            Instance().use("missing")

    def test_cmd_import_and_call(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            infra_path = tmp_path / "infra.yaml"
            registry = InfraManager(
                infras=[
                    CmdInfra(
                        type="cmd",
                        name="hello_cmd",
                        tools=[
                            CmdTool(
                                name="hello_cmd",
                                command=sys.executable,
                                args=["-c", "print('ok')"],
                            )
                        ],
                    )
                ]
            )
            save_infra(registry, infra_path)

            with _infra_env(infra_path):
                _clear_mtp_attr("hello_cmd")
                from mtp.tools import hello_cmd

                result = hello_cmd()
                self.assertEqual(result["returncode"], 0)
                self.assertIn("ok", result["stdout"])

    def test_python_import_toolset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            infra_path = tmp_path / "infra.yaml"
            tool_path = tmp_path / "mytools.py"
            tool_path.write_text(
                "\n".join(
                    [
                        "from mtp.core.docgen import namespace, toolset, tool",
                        "",
                        "namespace(\"mytools\")",
                        "",
                        "@toolset(\"math\")",
                        "class MathTools:",
                        "    \"\"\"Math operations.\"\"\"",
                        "    @tool()",
                        "    def add(self, a: int, b: int) -> int:",
                        "        return a + b",
                        "",
                    ]
                ),
                encoding="utf-8",
            )

            registry = InfraManager(
                infras=[
                    PythonInfra(
                        type="python",
                        name="mytools",
                        path=str(tool_path),
                        module="mtp_dynamic.mytools_test",
                    )
                ]
            )
            save_infra(registry, infra_path)

            with _infra_env(infra_path):
                _clear_mtp_attr("mytools")
                sys.modules.pop("mtp_dynamic.mytools_test", None)
                from mtp.tools import mytools

                self.assertEqual(mytools.math.add(a=1, b=2), 3)
                self.assertIn("Math operations.", help_doc(namespace="mytools", toolset="math", infra=registry))

    def test_python_import_single_toolset_namespace_call_binds_instance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            infra_path = tmp_path / "infra.yaml"
            tool_path = tmp_path / "calc.py"
            tool_path.write_text(
                "\n".join(
                    [
                        "from mtp.core.docgen import namespace, toolset, tool",
                        "",
                        "namespace(\"calc\")",
                        "",
                        "@toolset(\"math\")",
                        "class MathTools:",
                        "    @tool()",
                        "    def add(self, a: int, b: int) -> int:",
                        "        return a + b",
                        "",
                    ]
                ),
                encoding="utf-8",
            )

            registry = InfraManager(
                infras=[
                    PythonInfra(
                        type="python",
                        name="calc",
                        path=str(tool_path),
                        module="mtp_dynamic.calc_test",
                    )
                ]
            )
            save_infra(registry, infra_path)

            with _infra_env(infra_path):
                _clear_mtp_attr("calc")
                sys.modules.pop("mtp_dynamic.calc_test", None)
                from mtp.tools import calc

                self.assertEqual(calc(a=2, b=5), 7)

    def test_python_import_toolset_auto(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            infra_path = tmp_path / "infra.yaml"
            tool_path = tmp_path / "autotools.py"
            tool_path.write_text(
                "\n".join(
                    [
                        "from mtp.core.docgen import tool",
                        "",
                        "class MathTools:",
                        "    @tool",
                        "    def add(self, a: int, b: int) -> int:",
                        "        \"\"\"Add numbers.\"\"\"",
                        "        return a + b",
                        "",
                    ]
                ),
                encoding="utf-8",
            )

            registry = InfraManager(
                infras=[
                    PythonInfra(
                        type="python",
                        name="autotools",
                        path=str(tool_path),
                        module="mtp_dynamic.autotools_test",
                    )
                ]
            )
            save_infra(registry, infra_path)

            with _infra_env(infra_path):
                _clear_mtp_attr("autotools")
                sys.modules.pop("mtp_dynamic.autotools_test", None)
                from mtp.tools import autotools

                self.assertEqual(autotools.MathTools.add(a=1, b=2), 3)

    def test_python_import_tool_function(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            infra_path = tmp_path / "infra.yaml"
            tool_path = tmp_path / "functools.py"
            tool_path.write_text(
                "\n".join(
                    [
                        "from mtp.core.docgen import tool",
                        "",
                        "@tool",
                        "def echo(value: str) -> str:",
                        "    \"\"\"Echo a string.\"\"\"",
                        "    return value",
                        "",
                    ]
                ),
                encoding="utf-8",
            )

            registry = InfraManager(
                infras=[
                    PythonInfra(
                        type="python",
                        name="functools",
                        path=str(tool_path),
                        module="mtp_dynamic.functools_test",
                    )
                ]
            )
            save_infra(registry, infra_path)

            with _infra_env(infra_path):
                _clear_mtp_attr("functools")
                sys.modules.pop("mtp_dynamic.functools_test", None)
                from mtp.tools import functools

                self.assertEqual(functools.echo(value="ok"), "ok")
                content = help_doc(namespace="functools", infra=registry)
                self.assertIn("echo", content)
                self.assertIn("Echo a string.", content)

    def test_python_tool_docstring_and_signature(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            infra_path = tmp_path / "infra.yaml"
            tool_path = tmp_path / "mytools.py"
            namespace_name = f"docstring_tools_{uuid.uuid4().hex}"
            module_name = f"mtp_dynamic.{namespace_name}"
            tool_path.write_text(
                "\n".join(
                    [
                        "from mtp.core.docgen import namespace, toolset, tool",
                        "",
                        f"namespace(\"{namespace_name}\")",
                        "",
                        "@toolset(\"math\")",
                        "class MathTools:",
                        "    @tool",
                        "    def add(self, a: int, b: int) -> int:",
                        "        \"\"\"Add numbers.",
                        "",
                        "        Args:",
                        "            a: first value",
                        "            b: second value",
                        "        \"\"\"",
                        "        return a + b",
                        "",
                    ]
                ),
                encoding="utf-8",
            )

            registry = InfraManager(
                infras=[
                    PythonInfra(
                        type="python",
                        name=namespace_name,
                        path=str(tool_path),
                        module=module_name,
                    )
                ]
            )
            save_infra(registry, infra_path)

            with _infra_env(infra_path):
                sys.modules.pop(module_name, None)
                content = help_doc(
                    namespace=namespace_name,
                    toolset="math",
                    tool="add",
                    infra=registry,
                )
                self.assertIn("Add numbers.", content)
                self.assertIn("def add(self, a: int, b: int) -> int", content)
                self.assertNotIn("0x", content)

    def test_sdk_import(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            infra_path = tmp_path / "infra.yaml"
            sdk_pkg = tmp_path / "sdks" / "petstore"
            sdk_pkg.mkdir(parents=True, exist_ok=True)
            (sdk_pkg / "__init__.py").write_text("NAME = 'petstore'\n", encoding="utf-8")

            registry = InfraManager(
                infras=[
                    OpenApiInfra(
                        type="openapi",
                        name="petstore",
                        source="https://example.com/openapi.json",
                    )
                ]
            )
            save_infra(registry, infra_path)

            with _infra_env(infra_path):
                _clear_mtp_attr("petstore")
                sys.modules.pop("petstore", None)
                from mtp.tools import petstore

                self.assertEqual(petstore.NAME, "petstore")

    def test_mcp_import_proxy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            infra_path = tmp_path / "infra.yaml"
            registry = InfraManager(
                infras=[
                    McpInfra(
                        type="mcp",
                        name="github",
                        transport="stdio",
                        command="dummy",
                    )
                ]
            )
            save_infra(registry, infra_path)

            with _infra_env(infra_path):
                _clear_mtp_attr("github")
                with patch("mtp.core.mcp_client.call_tool_sync", return_value={"ok": True}) as mock_call:
                    from mtp.tools import github

                    result = github.list_repos(owner="anthropics")
                    self.assertEqual(result, {"ok": True})
                    mock_call.assert_called_once()
