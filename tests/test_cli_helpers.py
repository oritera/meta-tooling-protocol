from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from rich.panel import Panel

from mtp.cli import infra as infra_cli
from mtp.cli import shared as cli_shared
from mtp.cli import utils as cli_utils
from mtp.cli.commands import add as add_cli
from mtp.core.mcp_registry import (
    InputDef,
    PackageDef,
    RemoteDef,
    ServerRef,
    ServerSearchItem,
    TransportDef,
)
from mtp.infra.models import InfraManager, OpenApiInfra, load_infra, save_infra


def test_show_header_and_cleanup_paths(tmp_path: Path) -> None:
    console = Mock()
    file_path = tmp_path / "demo.txt"
    dir_path = tmp_path / "nested"
    file_path.write_text("demo", encoding="utf-8")
    dir_path.mkdir()
    (dir_path / "child.txt").write_text("demo", encoding="utf-8")

    cli_utils.show_header("Demo", "Subtitle", console)
    assert console.print.call_count == 2
    assert isinstance(console.print.call_args_list[0].args[0], Panel)

    cli_utils.cleanup_paths(file_path, dir_path)
    assert not file_path.exists()
    assert not dir_path.exists()


def test_resolve_infra_path_uses_shared_default_resolution(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    env_infra = tmp_path / "env.yaml"
    env_infra.write_text("infras: []\n", encoding="utf-8")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MTP_INFRA", str(env_infra))

    assert cli_shared.resolve_infra_path(None, None, False) == env_infra
    assert infra_cli._registry_path(None, False) == env_infra

    local_infra = tmp_path / "infra.yaml"
    local_infra.write_text("infras: []\n", encoding="utf-8")
    monkeypatch.delenv("MTP_INFRA")

    assert cli_shared.resolve_infra_path(None, None, False) == local_infra
    assert infra_cli._registry_path(None, False) == local_infra


def test_infra_helpers_resolve_spec_config_and_patch_auth(tmp_path: Path) -> None:
    source_file = tmp_path / "openapi.yaml"
    source_file.write_text("openapi: 3.0.0\ninfo:\n  title: Demo\npaths: {}\n", encoding="utf-8")

    sources_root = tmp_path / "cache"
    sources_root.mkdir()
    resolved = infra_cli._resolve_spec_path("openapi", str(source_file), sources_root)
    assert resolved.exists()
    assert resolved.read_text(encoding="utf-8") == source_file.read_text(encoding="utf-8")
    assert add_cli._local_source_path(str(source_file)) == source_file.resolve()

    base_config = tmp_path / "client-base.yaml"
    base_config.write_text("package_version_override: 1.0.0\n", encoding="utf-8")
    assert infra_cli._load_openapi_client_config(base_config) == {
        "package_version_override": "1.0.0"
    }

    config_path = tmp_path / "openapi-python-client.yaml"
    infra_cli._write_openapi_client_config(
        config_path,
        package_name="demo_pkg",
        project_name="demo_project",
        base_config={"use_path_prefixes_for_title_model_names": True},
    )
    written = config_path.read_text(encoding="utf-8")
    assert "project_name_override: demo_project" in written
    assert "package_name_override: demo_pkg" in written
    assert "use_path_prefixes_for_title_model_names: true" in written

    sdk_root = tmp_path / "sdks"
    client_path = sdk_root / "demo" / "client.py"
    client_path.parent.mkdir(parents=True)
    client_path.write_text(
        "\n".join(
            [
                "class AuthenticatedClient:",
                '    prefix: str = "Bearer"',
                '    auth_header_name: str = "Authorization"',
            ]
        ),
        encoding="utf-8",
    )

    infra_cli._patch_openapi_auth_defaults(
        sdk_root=sdk_root,
        auth_header_name="X-API-Key",
        auth_prefix="",
    )
    updated = client_path.read_text(encoding="utf-8")
    assert 'prefix: str = ""' in updated
    assert 'auth_header_name: str = "X-API-Key"' in updated


def test_infra_add_grpc_and_doc_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    infra_path = tmp_path / "infra.yaml"

    infra_cli.infra_add(
        name="grpcapi",
        api_type="grpc",
        source="service.proto",
        client_config=None,
        auth_header_name=None,
        auth_prefix=None,
        infra=infra_path,
        use_global=False,
        force=False,
    )
    grpc_entry = load_infra(infra_path).get_openapi("grpcapi")
    assert grpc_entry is not None
    assert grpc_entry.type == "grpc"

    registry = InfraManager(
        infras=[OpenApiInfra(type="openapi", name="demo", source="openapi.yaml")]
    )
    save_infra(registry, infra_path)

    output_path = tmp_path / "docs" / "infra.md"
    monkeypatch.setattr(infra_cli, "generate_docs", lambda **_: "# demo\n")
    infra_cli.infra_doc(
        namespace=None,
        toolset=None,
        tool=None,
        output=output_path,
        infra=infra_path,
        use_global=False,
    )
    assert output_path.read_text(encoding="utf-8") == "# demo\n"


def test_add_helpers_choose_matches_and_apply_defaults() -> None:
    assert add_cli._normalize_transport("streamhttp") == "streamable-http"
    assert add_cli._normalize_transport("stdio") == "stdio"
    assert add_cli._parse_kv(["A=1", "B=2"]) == {"A": "1", "B": "2"}

    with patch.object(add_cli, "fail", side_effect=RuntimeError("invalid pair")):
        with pytest.raises(RuntimeError, match="invalid pair"):
            add_cli._parse_kv(["A"])

    servers = [
        ServerSearchItem(server=ServerRef(name="acme/other")),
        ServerSearchItem(server=ServerRef(name="acme/demo-mcp")),
    ]
    best, others = add_cli._pick_server(servers, "demo")
    assert best.server.name == "acme/demo-mcp"
    assert [item.server.name for item in others] == ["acme/other"]

    packages = [
        PackageDef(registryType="npm", identifier="demo-npm", transport=TransportDef(type="stdio")),
        PackageDef(registryType="pypi", identifier="demo-pypi", transport=TransportDef(type="stdio")),
    ]
    selected_package = add_cli._pick_package(packages, transport="stdio", registry_type=None)
    assert selected_package is not None
    assert selected_package.registryType == "pypi"

    selected_remote = add_cli._pick_remote(
        [RemoteDef(type="streamable-http", url="https://example.com/mcp")],
        "streamable-http",
    )
    assert selected_remote is not None
    assert selected_remote.url == "https://example.com/mcp"

    target = {"EXISTING": "1"}
    missing = add_cli._apply_defaults(
        [
            InputDef(name="TOKEN", isRequired=True),
            InputDef(name="HOST", value="api.example.com"),
            InputDef(name="EXISTING", value="new"),
        ],
        target,
    )
    assert missing == ["TOKEN"]
    assert target == {"EXISTING": "1", "HOST": "api.example.com"}


def test_add_python_and_cmd_register_entries(tmp_path: Path) -> None:
    infra_path = tmp_path / "infra.yaml"
    python_path = tmp_path / "echo_tools.py"
    python_path.write_text(
        "\n".join(
            [
                "from mtp.core.docgen import namespace, tool",
                "",
                "namespace('echo_tools')",
                "",
                "@tool",
                "def echo(value: str) -> str:",
                "    return value",
            ]
        ),
        encoding="utf-8",
    )

    command_path = tmp_path / "demo.cmd"
    command_path.write_text("@echo off\r\necho demo\r\n", encoding="utf-8")

    try:
        with (
            patch.object(add_cli, "show_header", return_value=None),
            patch.object(add_cli, "_capture_cmd_help", return_value="usage: demo"),
        ):
            python_entry, resolved_path = add_cli._add_python(
                path=python_path,
                name="echo_tools",
                module=None,
                infra_path=infra_path,
                force=False,
            )
            assert resolved_path == python_path.resolve()
            assert Path(python_entry.path).resolve() == python_path.resolve()

            add_cli._add_cmd(
                target="demo",
                command=str(command_path),
                arg=["--verbose"],
                env=["A=1"],
                cwd=str(tmp_path),
                shell=False,
                description=None,
                infra_path=infra_path,
                force=False,
            )
    finally:
        sys.modules.pop("mtp_dynamic.echo_tools", None)

    saved = load_infra(infra_path)
    saved_python = saved.get("echo_tools")
    assert saved_python is not None
    assert saved_python.type == "python"

    saved_cmd = saved.get("demo")
    assert saved_cmd is not None
    assert saved_cmd.type == "cmd"
    tool = saved_cmd.tools[0]
    assert tool.args == ["--verbose"]
    assert tool.env == {"A": "1"}
    assert "#### Help" in (tool.description or "")
    stored_command = Path(tool.command)
    assert stored_command.exists()
    assert stored_command.parent.name == "demo"
