"""Tests for Registry.filter()."""

from __future__ import annotations

import pytest

from mtp.infra.models import McpInfra, OpenApiInfra
from mtp.infra.registry import Registry, iter_infra_namespaces


def _build_registry() -> Registry:
    """Build a test registry with known structure."""
    r = Registry()
    # Namespace: alpha
    r.register_namespace("alpha", None)
    r.register_toolset("alpha", "ts1", None)
    r.register_tool("alpha", "ts1", "fn1", lambda: "a1")
    r.register_tool("alpha", "ts1", "fn2", lambda: "a2")
    r.register_toolset("alpha", "ts2", None)
    r.register_tool("alpha", "ts2", "fn3", lambda: "a3")

    # Namespace: beta
    r.register_namespace("beta", None)
    r.register_toolset("beta", "ts1", None)
    r.register_tool("beta", "ts1", "fn1", lambda: "b1")

    # Namespace-level tool
    r.register_namespace_tool("beta", "standalone", lambda: "bs")

    # MCP entry
    r.register_mcp(
        "mcp_srv",
        McpInfra(type="mcp", name="mcp_srv", transport="stdio"),
    )

    # SDK entry
    r.register_sdk(
        "sdk_api",
        OpenApiInfra(type="openapi", name="sdk_api", source="http://example.com/spec.yaml"),
    )

    return r


class TestRegistryFilter:
    def test_register_infra_entries_create_namespace_metadata(self):
        r = _build_registry()

        mcp_ns = r.get_namespace("mcp_srv")
        assert mcp_ns is not None
        assert mcp_ns.infra_type == "mcp"
        assert isinstance(mcp_ns.infra_entry, McpInfra)

        sdk_ns = r.get_namespace("sdk_api")
        assert sdk_ns is not None
        assert sdk_ns.infra_type == "openapi"
        assert isinstance(sdk_ns.infra_entry, OpenApiInfra)

    def test_filter_by_namespaces(self):
        """Only keep specified namespaces."""
        r = _build_registry()
        filtered = r.filter(namespaces=["alpha"])
        assert filtered.list_namespaces() == ["alpha"]
        assert filtered.get_namespace("beta") is None

    def test_filter_by_toolsets(self):
        """Filter by 'namespace.toolset' pattern."""
        r = _build_registry()
        filtered = r.filter(toolsets=["alpha.ts1"])
        ns = filtered.get_namespace("alpha")
        assert ns is not None
        assert list(ns.toolsets.keys()) == ["ts1"]
        assert "fn1" in ns.toolsets["ts1"].tools
        assert "fn2" in ns.toolsets["ts1"].tools

    def test_filter_by_tools(self):
        """Filter by 'namespace.toolset.tool' pattern."""
        r = _build_registry()
        filtered = r.filter(tools=["alpha.ts1.fn1"])
        ns = filtered.get_namespace("alpha")
        assert ns is not None
        assert list(ns.toolsets["ts1"].tools.keys()) == ["fn1"]

    def test_filter_namespace_level_tools(self):
        """Filter namespace-level tools by 'namespace.tool' pattern."""
        r = _build_registry()
        filtered = r.filter(tools=["beta.standalone"])
        ns = filtered.get_namespace("beta")
        assert ns is not None
        assert "standalone" in ns.tools
        assert len(ns.toolsets) == 0

    def test_filter_preserves_mcp_entries(self):
        """MCP entries are filtered by namespace whitelist."""
        r = _build_registry()
        filtered = r.filter(namespaces=["mcp_srv"])
        entries = iter_infra_namespaces(filtered, infra_types={"mcp"})
        assert len(entries) == 1
        assert entries[0].name == "mcp_srv"

    def test_filter_excludes_mcp_entries(self):
        """MCP entries not in namespace whitelist are excluded."""
        r = _build_registry()
        filtered = r.filter(namespaces=["alpha"])
        assert iter_infra_namespaces(filtered, infra_types={"mcp"}) == []

    def test_filter_preserves_sdk_entries(self):
        """SDK entries are filtered by namespace whitelist."""
        r = _build_registry()
        filtered = r.filter(namespaces=["sdk_api"])
        entries = iter_infra_namespaces(filtered, infra_types={"openapi", "grpc"})
        assert len(entries) == 1
        assert entries[0].name == "sdk_api"

    def test_filter_excludes_sdk_entries(self):
        """SDK entries not in namespace whitelist are excluded."""
        r = _build_registry()
        filtered = r.filter(namespaces=["alpha"])
        assert iter_infra_namespaces(filtered, infra_types={"openapi", "grpc"}) == []

    def test_filter_empty_result(self):
        """Filter with no matches returns empty registry."""
        r = _build_registry()
        filtered = r.filter(namespaces=["nonexistent"])
        assert filtered.list_namespaces() == []
        assert iter_infra_namespaces(filtered, infra_types={"mcp"}) == []
        assert iter_infra_namespaces(filtered, infra_types={"openapi", "grpc"}) == []

    def test_filter_none_returns_all(self):
        """All None parameters returns a full copy."""
        r = _build_registry()
        filtered = r.filter()
        assert sorted(filtered.list_namespaces()) == sorted(r.list_namespaces())
        assert len(iter_infra_namespaces(filtered, infra_types={"mcp"})) == len(iter_infra_namespaces(r, infra_types={"mcp"}))
        assert len(iter_infra_namespaces(filtered, infra_types={"openapi", "grpc"})) == len(iter_infra_namespaces(r, infra_types={"openapi", "grpc"}))

    def test_filter_combined_namespace_and_toolset(self):
        """Combining namespace and toolset filters."""
        r = _build_registry()
        filtered = r.filter(namespaces=["alpha", "beta"], toolsets=["alpha.ts2"])
        alpha = filtered.get_namespace("alpha")
        assert alpha is not None
        assert list(alpha.toolsets.keys()) == ["ts2"]
        # beta has no toolsets matching the toolset filter
        # but beta has namespace-level tools which are kept
        beta = filtered.get_namespace("beta")
        assert beta is not None
        assert "standalone" in beta.tools

    def test_filter_is_independent_copy(self):
        """Filtered registry is independent — mutations don't affect original."""
        r = _build_registry()
        filtered = r.filter(namespaces=["alpha"])
        # Mutate filtered registry
        filtered.register_toolset("alpha", "new_ts", None)
        # Original should be unaffected
        assert r.get_toolset("alpha", "new_ts") is None
