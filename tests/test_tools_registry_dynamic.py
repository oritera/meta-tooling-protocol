import mtp.tools as tools
from mtp.infra import reset_context_registry, set_context_registry
from mtp.infra.registry import Registry


def test_tools_dynamic_registry_switch() -> None:
    reg_one = Registry()
    reg_two = Registry()

    reg_one.namespace("demo")

    @reg_one.tool()
    def ping() -> str:
        return "one"

    reg_two.namespace("demo")

    @reg_two.tool()
    def ping() -> str:
        return "two"

    token_one = set_context_registry(reg_one)
    try:
        assert tools.demo.ping() == "one"
    finally:
        reset_context_registry(token_one)

    token_two = set_context_registry(reg_two)
    try:
        assert tools.demo.ping() == "two"
    finally:
        reset_context_registry(token_two)
