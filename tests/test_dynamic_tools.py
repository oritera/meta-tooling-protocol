"""Tests for mtp.infra.dynamic_tools."""

from __future__ import annotations

import textwrap
from pathlib import Path
from unittest.mock import patch

import pytest

from mtp.infra.registry import Registry
from mtp.infra.dynamic_tools import (
    _validate_code,
    _find_first_func_name,
    _compile_function,
    _parse_persisted_file,
    _persist_tool,
    register_dynamic_tool,
    unregister_dynamic_tool,
    search_dynamic_tools,
    load_dynamic_tools,
    DYNAMIC_TOOLS_DIR,
    _loaded,
)


# ── validate ────────────────────────────────────────────────

class TestValidateCode:
    def test_valid_function(self):
        tree = _validate_code("def greet(name: str) -> str:\n    return f'Hello, {name}!'")
        assert tree is not None

    def test_valid_async_function(self):
        tree = _validate_code("async def fetch(url: str) -> str:\n    return url")
        assert tree is not None

    def test_no_function_raises(self):
        with pytest.raises(ValueError, match="at least one top-level function"):
            _validate_code("x = 42")

    def test_syntax_error_raises(self):
        with pytest.raises(SyntaxError):
            _validate_code("def broken(")

    def test_multiple_functions(self):
        code = "def a(): pass\ndef b(): pass"
        tree = _validate_code(code)
        assert _find_first_func_name(tree) == "a"


# ── compile ─────────────────────────────────────────────────

class TestCompileFunction:
    def test_basic_compile(self):
        code = textwrap.dedent("""\
            def greet(name: str) -> str:
                \"\"\"Say hello.\"\"\"
                return f"Hello, {name}!"
        """)
        func = _compile_function(code, "greet")
        assert callable(func)
        assert func("World") == "Hello, World!"

    def test_docmodel_attached_by_register(self):
        """register_function attaches __docmodel__ via DocModel.from_function."""
        code = textwrap.dedent("""\
            def add(a: int, b: int) -> int:
                \"\"\"Add two numbers.\"\"\"
                return a + b
        """)
        func = _compile_function(code, "add")
        # _compile_function no longer attaches __docmodel__ — register_function does
        reg = Registry()
        reg.register_function(func, name="add", namespace="test")
        docmodel = getattr(func, "__docmodel__", None)
        assert docmodel is not None
        assert "Add two numbers" in docmodel.description
        assert "a:" in docmodel.signature and "int" in docmodel.signature

    def test_missing_function_name_raises(self):
        code = "def foo(): pass"
        with pytest.raises(ValueError, match="not found after exec"):
            _compile_function(code, "bar")


# ── persist / parse ─────────────────────────────────────────

class TestPersistence:
    def test_persist_and_parse(self, tmp_path: Path):
        with patch("mtp.infra.dynamic_tools.DYNAMIC_TOOLS_DIR", tmp_path):
            code = "def hello(): return 'hi'"
            path = _persist_tool(code, "myns", "hello", None)
            assert path.exists()
            assert path == tmp_path / "myns" / "hello.py"

            result = _parse_persisted_file(path)
            assert result is not None
            meta, parsed_code = result
            assert meta["namespace"] == "myns"
            assert meta["tool_name"] == "hello"
            assert meta["toolset"] is None
            assert parsed_code == code

    def test_persist_with_toolset(self, tmp_path: Path):
        with patch("mtp.infra.dynamic_tools.DYNAMIC_TOOLS_DIR", tmp_path):
            code = "def world(): return 'w'"
            _persist_tool(code, "ns", "world", "ts")
            result = _parse_persisted_file(tmp_path / "ns" / "world.py")
            assert result is not None
            meta, _ = result
            assert meta["toolset"] == "ts"

    def test_parse_invalid_file(self, tmp_path: Path):
        bad_file = tmp_path / "bad.py"
        bad_file.write_text("not a dynamic tool", encoding="utf-8")
        assert _parse_persisted_file(bad_file) is None

    def test_parse_nonexistent(self, tmp_path: Path):
        assert _parse_persisted_file(tmp_path / "nope.py") is None


# ── register / unregister ──────────────────────────────────

class TestRegisterDynamicTool:
    def test_register_namespace_tool(self, tmp_path: Path):
        reg = Registry()
        with patch("mtp.infra.dynamic_tools.DYNAMIC_TOOLS_DIR", tmp_path):
            result = register_dynamic_tool(
                'def greet(name: str) -> str:\n    """Say hello."""\n    return f"Hello, {name}!"',
                namespace="myns",
                persist=True,
                registry=reg,
            )
        assert result["namespace"] == "myns"
        assert result["name"] == "greet"
        assert "Say hello" in result["description"]
        assert result["path"] is not None

        # Tool is in registry
        ns = reg.get_namespace("myns")
        assert ns is not None
        assert "greet" in ns.tools
        # Signature was extracted via DocModel.from_function
        tool = ns.tools["greet"]
        assert "name" in tool.docmodel.signature and "str" in tool.docmodel.signature

    def test_register_with_toolset(self, tmp_path: Path):
        reg = Registry()
        with patch("mtp.infra.dynamic_tools.DYNAMIC_TOOLS_DIR", tmp_path):
            register_dynamic_tool(
                "def ping() -> str:\n    return 'pong'",
                namespace="ns",
                toolset="utils",
                registry=reg,
            )
        ts = reg.get_toolset("ns", "utils")
        assert ts is not None
        assert "ping" in ts.tools

    def test_register_no_persist(self):
        reg = Registry()
        result = register_dynamic_tool(
            "def temp(): pass",
            namespace="tmp",
            persist=False,
            registry=reg,
        )
        assert result["path"] is None
        assert reg.get_namespace("tmp") is not None

    def test_register_with_name_override(self):
        reg = Registry()
        result = register_dynamic_tool(
            "def _internal(): pass",
            namespace="ns",
            name="public_name",
            persist=False,
            registry=reg,
        )
        assert result["name"] == "public_name"
        ns = reg.get_namespace("ns")
        assert "public_name" in ns.tools

    def test_unregister_namespace_tool(self, tmp_path: Path):
        reg = Registry()
        with patch("mtp.infra.dynamic_tools.DYNAMIC_TOOLS_DIR", tmp_path):
            register_dynamic_tool(
                "def removeme(): pass",
                namespace="ns",
                persist=True,
                registry=reg,
            )
            assert (tmp_path / "ns" / "removeme.py").exists()

            result = unregister_dynamic_tool("ns", "removeme", registry=reg)
            assert result["removed_from_registry"] is True
            assert result["removed_from_disk"] is True
            assert not (tmp_path / "ns" / "removeme.py").exists()
            assert "removeme" not in reg.get_namespace("ns").tools

    def test_unregister_toolset_tool(self, tmp_path: Path):
        reg = Registry()
        with patch("mtp.infra.dynamic_tools.DYNAMIC_TOOLS_DIR", tmp_path):
            register_dynamic_tool(
                "def rmts(): pass",
                namespace="ns",
                toolset="ts",
                persist=True,
                registry=reg,
            )
            result = unregister_dynamic_tool("ns", "rmts", toolset="ts", registry=reg)
            assert result["removed_from_registry"] is True

    def test_unregister_nonexistent(self):
        reg = Registry()
        result = unregister_dynamic_tool("nope", "nope", registry=reg)
        assert result["removed_from_registry"] is False
        assert result["removed_from_disk"] is False


# ── search ──────────────────────────────────────────────────

class TestSearchDynamicTools:
    def _setup_registry(self) -> Registry:
        reg = Registry()
        register_dynamic_tool(
            'def greet(name: str) -> str:\n    """Say hello to someone."""\n    return name',
            namespace="myns",
            persist=False,
            registry=reg,
        )
        register_dynamic_tool(
            'def compute(x: int) -> int:\n    """Compute a value."""\n    return x * 2',
            namespace="mathns",
            persist=False,
            registry=reg,
        )
        return reg

    def test_search_all(self):
        reg = self._setup_registry()
        results = search_dynamic_tools(registry=reg)
        names = {r["name"] for r in results}
        assert "greet" in names
        assert "compute" in names

    def test_search_by_query(self):
        reg = self._setup_registry()
        results = search_dynamic_tools(query="hello", registry=reg)
        assert len(results) == 1
        assert results[0]["name"] == "greet"

    def test_search_by_namespace(self):
        reg = self._setup_registry()
        results = search_dynamic_tools(namespace="mathns", registry=reg)
        assert len(results) == 1
        assert results[0]["name"] == "compute"

    def test_search_no_match(self):
        reg = self._setup_registry()
        results = search_dynamic_tools(query="zzzzz", registry=reg)
        assert results == []


# ── load ────────────────────────────────────────────────────

class TestLoadDynamicTools:
    def test_load_from_disk(self, tmp_path: Path):
        reg = Registry()
        with patch("mtp.infra.dynamic_tools.DYNAMIC_TOOLS_DIR", tmp_path):
            # Persist a tool first
            register_dynamic_tool(
                'def loader_test() -> str:\n    """Loaded from disk."""\n    return "ok"',
                namespace="ldns",
                persist=True,
                registry=reg,
            )

            # Fresh registry, clear _loaded cache
            reg2 = Registry()
            _loaded.clear()
            loaded = load_dynamic_tools(registry=reg2)
            assert "loader_test" in loaded
            ns = reg2.get_namespace("ldns")
            assert ns is not None
            assert "loader_test" in ns.tools
            # Verify signature was extracted
            tool = ns.tools["loader_test"]
            assert "loader_test" in tool.docmodel.signature

    def test_load_idempotent(self, tmp_path: Path):
        reg = Registry()
        with patch("mtp.infra.dynamic_tools.DYNAMIC_TOOLS_DIR", tmp_path):
            register_dynamic_tool(
                "def idem(): pass",
                namespace="idns",
                persist=True,
                registry=reg,
            )
            _loaded.clear()
            load_dynamic_tools(registry=reg)
            load_dynamic_tools(registry=reg)
            # No error, tool registered once
            assert "idem" in reg.get_namespace("idns").tools

    def test_load_empty_dir(self, tmp_path: Path):
        reg = Registry()
        with patch("mtp.infra.dynamic_tools.DYNAMIC_TOOLS_DIR", tmp_path):
            _loaded.clear()
            loaded = load_dynamic_tools(registry=reg)
            assert loaded == []

    def test_load_nonexistent_dir(self):
        reg = Registry()
        with patch("mtp.infra.dynamic_tools.DYNAMIC_TOOLS_DIR", Path("/nonexistent/path")):
            _loaded.clear()
            loaded = load_dynamic_tools(registry=reg)
            assert loaded == []


# ── integration: immediate proxy availability ───────────────

class TestProxyIntegration:
    def test_registered_tool_callable_via_proxy(self, tmp_path: Path):
        """After register, _NamespaceProxy resolves the tool immediately."""
        from mtp.tools import _NamespaceProxy

        reg = Registry()
        register_dynamic_tool(
            'def double(x: int) -> int:\n    """Double a number."""\n    return x * 2',
            namespace="proxyns",
            persist=False,
            registry=reg,
        )
        ns_model = reg.get_namespace("proxyns")
        proxy = _NamespaceProxy(ns_model)
        assert proxy.double(5) == 10
