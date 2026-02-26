import mtp.tools as tools
from mtp.infra import clear_overrides, use_registry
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

    use_registry(reg_one)
    assert tools.demo.ping() == "one"

    use_registry(reg_two)
    assert tools.demo.ping() == "two"

    clear_overrides()
