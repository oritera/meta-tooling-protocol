import sys
import types
import unittest

from mtp.core.docgen import help_doc
from mtp.infra.models import CmdInfra, CmdTool, InfraManager, McpInfra
from mtp.infra.registry import Registry


class DocgenFilterTests(unittest.TestCase):
    def test_help_doc_toolset_filters_scope(self) -> None:
        infra = InfraManager(
            infras=[
                CmdInfra(
                    type="cmd",
                    name="docgogo",
                    tools=[
                        CmdTool(
                            name="docgogo",
                            command="echo",
                            args=["ok"],
                            description="Gogo scanner",
                        )
                    ],
                ),
                CmdInfra(
                    type="cmd",
                    name="doccurl",
                    tools=[
                        CmdTool(
                            name="doccurl",
                            command="curl",
                            args=["-s"],
                            description="Curl client",
                        )
                    ],
                ),
                McpInfra(
                    type="mcp",
                    name="docmcp",
                    transport="stdio",
                    command="dummy",
                ),
            ]
        )

        content = help_doc(toolset="docgogo", infra=infra)
        self.assertIn("# infra", content)
        self.assertIn("## docgogo", content)
        self.assertIn("- docgogo: Gogo scanner", content)
        self.assertNotIn("doccurl", content)
        self.assertNotIn("docmcp", content)
        self.assertNotIn("# mtp", content)

    def test_help_doc_routes_mcp_namespace_to_mcp_docs(self) -> None:
        infra = InfraManager(
            infras=[
                McpInfra(
                    type="mcp",
                    name="docmcp",
                    transport="stdio",
                    command="dummy",
                    description="Remote MCP",
                )
            ]
        )

        with unittest.mock.patch("mtp.core.docgen.list_tools_sync", return_value=[]):
            content = help_doc(namespace="docmcp", infra=infra)

        self.assertIn("# docmcp", content)
        self.assertIn("Transport: stdio", content)
        self.assertNotIn("Unknown namespace", content)

    def test_help_doc_manual_tool_filter_excludes_other_toolset_tools(self) -> None:
        registry = Registry()

        def add(a: int, b: int) -> int:
            """Add two numbers."""
            return a + b

        def multiply(a: int, b: int) -> int:
            """Multiply two numbers."""
            return a * b

        registry.register_function(add, namespace="mtp", toolset="math")
        registry.register_function(multiply, namespace="mtp", toolset="math")

        content = help_doc(
            toolset="math.add",
            infra=InfraManager(),
            registry_override=registry,
        )

        self.assertIn("- add: Add two numbers.", content)
        self.assertNotIn("- multiply: Multiply two numbers.", content)

    def test_help_doc_manual_namespace_uses_custom_registry_for_children(self) -> None:
        registry = Registry()
        registry.register_namespace("root", None)
        registry.register_namespace("root.child", None)

        content = help_doc(
            namespace="root",
            infra=InfraManager(),
            registry_override=registry,
        )

        self.assertIn("## namespace", content)
        self.assertIn("### child", content)

    def test_namespace_decorator_man_uses_custom_registry_for_children(self) -> None:
        registry = Registry()
        module = types.ModuleType("mtp_dynamic.docgen_custom_registry")
        module.__dict__["custom_registry"] = registry
        sys.modules[module.__name__] = module

        try:
            exec(
                "\n".join(
                    [
                        "from mtp.core.docgen import namespace",
                        "namespace('root', _registry=custom_registry)",
                    ]
                ),
                module.__dict__,
            )
            registry.register_namespace("root.child", None)

            content = module.man()
            self.assertIn("## namespace", content)
            self.assertIn("### child", content)
        finally:
            sys.modules.pop(module.__name__, None)
