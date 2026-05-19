from __future__ import annotations

from mtp.adapters.pydantic_adapter import PydanticAdapter
from mtp.infra.registry import Registry
from mtp.runtime import BlockingInput, Instance


def test_pydantic_adapter_uses_explicit_registry_for_execution() -> None:
    registry = Registry()
    registry.register_namespace_tool("custom", "hello", lambda: "world")

    adapter = PydanticAdapter(instance=Instance(), registry=registry)
    tool = adapter.tool()
    output = tool(BlockingInput(code="result = doc('custom')"))

    assert output.traceback is None
    assert "hello" in output.result
