from __future__ import annotations

import sys
from pathlib import Path

import pytest

from mtp.core.python_tools import (
    alias_path,
    import_module,
    load_tools,
    resolve_path,
    store_path,
)
from mtp.infra.models import InfraManager, PythonInfra
from mtp.infra.registry import Registry
from mtp.tools import _ToolsetProxy


def test_resolve_path_uses_base_for_relative_paths(tmp_path: Path) -> None:
    base = tmp_path / "project"
    base.mkdir()

    resolved = resolve_path("tools.py", base=base)

    assert resolved == (base / "tools.py").resolve()


def test_alias_path_and_store_path_roundtrip(tmp_path: Path) -> None:
    base = tmp_path / "workspace"
    target = base / "pkg" / "demo.py"

    assert alias_path(target) == "demo"
    assert Path(store_path(target, base=base)) == Path("pkg") / "demo.py"


def test_import_module_supports_package_paths(tmp_path: Path) -> None:
    package_dir = tmp_path / "pkgtools"
    package_dir.mkdir()
    (package_dir / "__init__.py").write_text(
        "\n".join(
            [
                "from mtp.core.docgen import namespace, tool",
                "",
                "namespace(\"pkgtools\")",
                "",
                "@tool",
                "def ping(value: str) -> str:",
                "    return value",
                "",
            ]
        ),
        encoding="utf-8",
    )

    module_name = "mtp_dynamic.pkgtools_pkg_test"
    sys.modules.pop(module_name, None)

    try:
        import_module(package_dir, module_name, namespace_name="pkgtools")
        module = sys.modules[module_name]
        assert module.ping(value="ok") == "ok"
        assert module.__namespace__ == "pkgtools"
    finally:
        sys.modules.pop(module_name, None)


def test_import_module_requires_existing_python_file(tmp_path: Path) -> None:
    missing = tmp_path / "missing.py"

    with pytest.raises(FileNotFoundError, match="Python file not found"):
        import_module(missing, "mtp_dynamic.missing_test")


def test_load_tools_registers_toolset_object_in_custom_registry(tmp_path: Path) -> None:
    tool_path = tmp_path / "calc_tools.py"
    tool_path.write_text(
        "\n".join(
            [
                "from mtp.core.docgen import namespace, toolset, tool",
                "",
                "namespace(\"calc\")",
                "",
                "@toolset(\"math\")",
                "class MathTools:",
                "    \"\"\"Math tools.\"\"\"",
                "",
                "    @tool",
                "    def add(self, a: int, b: int) -> int:",
                "        return a + b",
                "",
            ]
        ),
        encoding="utf-8",
    )

    module_name = "mtp_dynamic.calc_tools_test"
    sys.modules.pop(module_name, None)

    infra = InfraManager(
        infras=[
            PythonInfra(
                type="python",
                name="calc",
                path=str(tool_path),
                module=module_name,
            )
        ]
    )
    registry = Registry()

    try:
        loaded = load_tools(infra, registry=registry)
        assert loaded == [module_name]

        toolset = registry.get_toolset("calc", "math")
        assert toolset is not None
        assert toolset.obj is not None
        assert toolset.docmodel.description == "Math tools."
        assert _ToolsetProxy(toolset).add(a=3, b=4) == 7
    finally:
        sys.modules.pop(module_name, None)


def test_load_tools_reimports_module_for_new_custom_registry(tmp_path: Path) -> None:
    tool_path = tmp_path / "repeat_tools.py"
    tool_path.write_text(
        "\n".join(
            [
                "from mtp.core.docgen import namespace, toolset, tool",
                "",
                "namespace(\"repeatcalc\")",
                "",
                "@toolset(\"math\")",
                "class MathTools:",
                "    @tool",
                "    def add(self, a: int, b: int) -> int:",
                "        return a + b",
                "",
            ]
        ),
        encoding="utf-8",
    )

    module_name = "mtp_dynamic.repeat_tools_test"
    sys.modules.pop(module_name, None)

    infra = InfraManager(
        infras=[
            PythonInfra(
                type="python",
                name="repeatcalc",
                path=str(tool_path),
                module=module_name,
            )
        ]
    )
    first_registry = Registry()
    second_registry = Registry()

    try:
        assert load_tools(infra, registry=first_registry) == [module_name]
        assert load_tools(infra, registry=second_registry) == [module_name]

        first_toolset = first_registry.get_toolset("repeatcalc", "math")
        second_toolset = second_registry.get_toolset("repeatcalc", "math")
        assert first_toolset is not None
        assert second_toolset is not None
        assert _ToolsetProxy(first_toolset).add(a=1, b=2) == 3
        assert _ToolsetProxy(second_toolset).add(a=4, b=5) == 9
    finally:
        sys.modules.pop(module_name, None)
