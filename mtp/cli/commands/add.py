"""
Add commands for mtp.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from urllib.request import url2pathname

import typer

from mtp.core.mcp_registry import (
    MCP_REGISTRY_BASE,
    InputDef,
    PackageDef,
    RemoteDef,
    ServerSearchItem,
    fetch_server,
    fetch_servers,
)
from mtp.core.mtp_registry import local_infra_dir, write_mtp_yaml
from mtp.core.python_tools import (
    import_module,
    name_module,
    resolve_path,
    store_path,
)
from mtp.core.utils import split_cmd
from mtp.infra.models import (
    CmdInfra,
    CmdTool,
    McpInfra,
    OpenApiInfra,
    PythonInfra,
    load_infra,
    save_infra,
)

from .. import infra as infra_cli
from ..utils import show_header, infra_root
from ..shared import console, fail, resolve_infra_path, resolve_value


add_app = typer.Typer(help="Add tools to infra.yaml")


def _normalize_transport(value: str | None) -> str | None:
    if value is None:
        return None
    norm = value.lower().replace("_", "-")
    if norm in {"streamhttp", "stream-http", "streamable-http", "http"}:
        return "streamable-http"
    if norm == "stdio":
        return "stdio"
    fail("transport must be stdio or streamhttp")
    return None


def _parse_kv(items: list[str] | None) -> dict[str, str]:
    result: dict[str, str] = {}
    for item in items or []:
        if "=" not in item:
            fail(f"Invalid KEY=VALUE pair: {item}")
        key, value = item.split("=", 1)
        key = key.strip()
        if not key:
            fail(f"Invalid KEY=VALUE pair: {item}")
        result[key] = value
    return result


def _alias_cmd(command: str) -> str:
    if not command:
        return "cmd"
    tokens = shlex.split(command, posix=os.name != "nt")
    if not tokens:
        return command
    return Path(tokens[0]).stem or tokens[0]


def _split_cmd_value(command: str) -> tuple[str, list[str]]:
    try:
        return split_cmd(command)
    except ValueError as exc:
        fail(str(exc))
    return "", []


def _format_cmd_value(tokens: list[str]) -> str:
    if os.name == "nt":
        return subprocess.list2cmdline(tokens)
    return shlex.join(tokens)


def _resolve_cmd_path(cmd_name: str) -> Path | None:
    candidate = Path(cmd_name).expanduser()
    if not candidate.is_absolute():
        candidate = Path.cwd() / candidate
    if candidate.exists() and candidate.is_file():
        return candidate.resolve()
    return None


def _infra_cmd_root(infra_path: Path | None) -> Path:
    return infra_root(infra_path) / "infra" / "cmd"


def _args_from_inputs(items: list[InputDef] | None) -> list[str]:
    args: list[str] = []
    for item in items or []:
        name = item.name.strip()
        value = item.value
        if name:
            args.append(name)
            if value not in (None, ""):
                args.append(str(value))
        elif value not in (None, ""):
            args.append(str(value))
    return args


def _pick_server(
    candidates: list[ServerSearchItem],
    query: str,
) -> tuple[ServerSearchItem, list[ServerSearchItem]]:
    if not candidates:
        fail(f"No MCP servers found for: {query}")
    query_norm = query.lower()
    scored: list[tuple[tuple[int, int], ServerSearchItem]] = []
    for item in candidates:
        name = item.server.name
        full = name.lower()
        short = full.split("/")[-1]
        score = 10
        if full == query_norm:
            score = 0
        elif short == query_norm:
            score = 0
        elif short == f"{query_norm}-mcp":
            score = 1
        elif short.startswith(query_norm):
            score = 2
        elif query_norm in short:
            score = 3
        scored.append(((score, len(short)), item))
    scored.sort(key=lambda item: item[0])
    best = scored[0][1]
    others = [server for _, server in scored[1:]]
    return best, others


def _pick_package(
    packages: list[PackageDef],
    *,
    transport: str,
    registry_type: str | None,
) -> PackageDef | None:
    candidates = [
        pkg
        for pkg in packages
        if pkg.transport is not None and pkg.transport.type == transport
    ]
    if registry_type:
        candidates = [pkg for pkg in candidates if pkg.registryType == registry_type]
    if not candidates:
        return None
    priority = ["pypi", "npm", "mcpb", "oci", "nuget"]
    for reg in priority:
        for pkg in candidates:
            if pkg.registryType == reg:
                return pkg
    return candidates[0]


def _pick_remote(remotes: list[RemoteDef], transport: str) -> RemoteDef | None:
    candidates = [remote for remote in remotes if remote.type == transport]
    return candidates[0] if candidates else None


def _build_stdio_command(package: PackageDef) -> tuple[str | None, list[str]]:
    registry_type = package.registryType
    runtime_hint = package.runtimeHint
    runtime_args = _args_from_inputs(package.runtimeArguments)
    package_args = _args_from_inputs(package.packageArguments)
    identifier = package.identifier

    if registry_type == "npm":
        cmd = runtime_hint or "npx"
        args = runtime_args + ([identifier] if identifier else []) + package_args
        return cmd, args
    if registry_type == "pypi":
        cmd = runtime_hint or "python"
        args = runtime_args + (["-m", identifier] if identifier else []) + package_args
        return cmd, args
    if registry_type == "oci":
        cmd = runtime_hint or "docker"
        args = runtime_args or ["run", "--rm"]
        if identifier:
            args = args + [identifier]
        args += package_args
        return cmd, args

    cmd = runtime_hint
    args = runtime_args + package_args
    if identifier:
        args = args + [identifier]
    return cmd, args


def _apply_defaults(defs: list[InputDef], target: dict[str, str]) -> list[str]:
    missing: list[str] = []
    for item in defs:
        name = item.name
        value = item.value
        if name not in target and value not in (None, ""):
            target[name] = str(value)
        if item.isRequired and name not in target:
            missing.append(name)
    return missing


def _capture_cmd_help(
    *,
    cmd_name: str,
    cmd_args: list[str],
    base_args: list[str],
    shell: bool,
    cwd: str | None,
    env: dict[str, str],
) -> str | None:
    help_tokens = [cmd_name, *cmd_args, *base_args, "--help"]
    exec_env = os.environ.copy()
    exec_env.update(env)
    try:
        if shell:
            cmd_str = _format_cmd_value(help_tokens)
            result = subprocess.run(
                cmd_str,
                capture_output=True,
                text=True,
                timeout=10,
                cwd=cwd,
                env=exec_env,
                shell=True,
            )
        else:
            result = subprocess.run(
                help_tokens,
                capture_output=True,
                text=True,
                timeout=10,
                cwd=cwd,
                env=exec_env,
                shell=False,
            )
    except Exception:
        return None
    output = (result.stdout or "").strip()
    err = (result.stderr or "").strip()
    if err:
        output = "\n".join([output, err]).strip() if output else err
    return output or None


def _is_windows_path(source: str, scheme: str) -> bool:
    return len(scheme) == 1 and len(source) >= 3 and source[1] == ":" and source[2] in {"\\", "/"}


def _local_source_path(source: str) -> Path | None:
    parsed = urlparse(source)
    scheme = parsed.scheme.lower()
    if scheme in {"http", "https"}:
        return None
    if scheme == "file":
        local_raw = parsed.path
        if parsed.netloc == ".":
            local_raw = local_raw.lstrip("/")
        elif len(local_raw) >= 3 and local_raw[2] == ":":
            local_raw = local_raw.lstrip("/")
        local_path = Path(url2pathname(local_raw))
    elif scheme and not _is_windows_path(source, scheme):
        return None
    else:
        local_path = Path(source)
    if not local_path.is_absolute():
        local_path = Path.cwd() / local_path
    if not local_path.exists():
        return None
    return local_path.resolve()


def _stage_python_infra(entry: PythonInfra, source_path: Path) -> None:
    dest_dir = local_infra_dir(entry.name)
    dest_dir.mkdir(parents=True, exist_ok=True)
    resolved = resolve_path(source_path.expanduser())
    dest_path = dest_dir / resolved.name
    if dest_path.exists():
        if dest_path.is_dir():
            shutil.rmtree(dest_path)
        else:
            dest_path.unlink()
    if resolved.is_dir():
        shutil.copytree(resolved, dest_path)
    else:
        shutil.copy2(resolved, dest_path)
    local_entry = entry.model_copy(update={"path": f"./{dest_path.name}"})
    write_mtp_yaml(dest_dir / "mtp.yaml", local_entry)


def _stage_openapi_infra(entry: OpenApiInfra) -> None:
    dest_dir = local_infra_dir(entry.name)
    dest_dir.mkdir(parents=True, exist_ok=True)
    local_source = entry.source
    source_path = _local_source_path(entry.source)
    if source_path:
        dest_path = dest_dir / source_path.name
        if dest_path.exists():
            if dest_path.is_dir():
                shutil.rmtree(dest_path)
            else:
                dest_path.unlink()
        if source_path.is_dir():
            shutil.copytree(source_path, dest_path)
        else:
            shutil.copy2(source_path, dest_path)
        local_source = f"./{dest_path.name}"
    local_entry = entry.model_copy(update={"source": local_source})
    write_mtp_yaml(dest_dir / "mtp.yaml", local_entry)


def _stage_cmd_infra(entry: CmdInfra) -> None:
    dest_dir = local_infra_dir(entry.name)
    dest_dir.mkdir(parents=True, exist_ok=True)
    write_mtp_yaml(dest_dir / "mtp.yaml", entry)


def _add_openapi(
    *,
    name: str,
    api_type: str | None,
    source: str,
    client_config: Path | None,
    auth_header_name: str | None,
    auth_prefix: str | None,
    infra_path: Path | None,
    force: bool,
) -> OpenApiInfra:
    infra_cli.infra_add(
        name=name,
        api_type=api_type,
        source=source,
        client_config=client_config,
        auth_header_name=auth_header_name,
        auth_prefix=auth_prefix,
        infra=infra_path,
        force=force,
    )
    registry = load_infra(infra_path)
    entry = registry.get_openapi(name)
    if entry is None:
        fail(f"OpenAPI infra not found after add: {name}")
    return entry


def _add_python(
    *,
    path: Path,
    name: str,
    module: str | None,
    infra_path: Path | None,
    force: bool,
) -> tuple[PythonInfra, Path]:
    show_header("Python Add", "Register Python tools", console)
    registry = load_infra(infra_path)

    resolved = resolve_path(path.expanduser())
    alias = name
    module_name = module or name_module(alias)

    existing = registry.get(alias)
    if existing and not force:
        fail(f"Infra entry already exists: {alias} (use --force to overwrite)")

    try:
        import_module(resolved, module_name)
    except Exception as exc:
        fail(str(exc))

    stored_path = store_path(resolved, base=Path.cwd())

    entry = PythonInfra(type="python", name=alias, path=stored_path, module=module_name)
    registry.upsert(entry)
    save_infra(registry, infra_path)

    console.print(f"[green]Registered Python module:[/green] {alias}")
    console.print(f"[green]Path:[/green] {stored_path}")
    return entry, resolved


def _add_cmd(
    *,
    target: str,
    command: str | None,
    arg: list[str] | None,
    env: list[str] | None,
    cwd: str | None,
    shell: bool,
    description: str | None,
    infra_path: Path | None,
    force: bool,
) -> CmdInfra:
    show_header("Cmd Add", "Register command tools", console)
    registry = load_infra(infra_path)

    if not command:
        fail("Command is required.")
    cmd_value = command
    cmd_name, cmd_args = _split_cmd_value(command)
    env_values = _parse_kv(env)
    alias = target
    existing = registry.get(alias)
    if existing and not force:
        fail(f"Infra entry already exists: {alias} (use --force to overwrite)")

    cmd_path = _resolve_cmd_path(cmd_name)
    stored_path: Path | None = None
    if cmd_path:
        which_path = shutil.which(cmd_path.name)
        if which_path:
            try:
                if Path(which_path).resolve().samefile(cmd_path):
                    cmd_path = None
            except FileNotFoundError:
                pass
        if cmd_path:
            path_env = os.environ.get("PATH", "")
            path_items = [p.strip().lower() for p in path_env.split(os.pathsep) if p.strip()]
            if str(cmd_path.parent).lower() in path_items:
                cmd_path = None
        if cmd_path:
            cmd_root = _infra_cmd_root(infra_path)
            dest_dir = cmd_root / alias
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest_path = dest_dir / cmd_path.name
            same_target = False
            if dest_path.exists():
                try:
                    same_target = dest_path.resolve() == cmd_path
                except FileNotFoundError:
                    same_target = False
            if dest_path.exists() and not same_target:
                if not force:
                    fail(f"Command file already exists: {dest_path} (use --force to overwrite)")
                if dest_path.is_dir():
                    shutil.rmtree(dest_path)
                else:
                    dest_path.unlink()
            if not same_target:
                try:
                    shutil.copy2(str(cmd_path), str(dest_path))
                except Exception as exc:
                    fail(f"Failed to copy command to infra: {exc}")
            stored_path = dest_path
            cmd_name = str(dest_path)
    else:
        if shutil.which(cmd_name) is None:
            fail(f"Command not found: {cmd_name} (provide a file path or install it)")

    cmd_value = _format_cmd_value([cmd_name, *cmd_args])
    base_args = arg or []
    help_text = _capture_cmd_help(
        cmd_name=cmd_name,
        cmd_args=cmd_args,
        base_args=base_args,
        shell=shell,
        cwd=cwd,
        env=env_values,
    )
    desc = description or f"Run command: {cmd_value}"
    if help_text and "#### Help" not in desc:
        desc = f"{desc}\n\n#### Help\n\n```text\n{help_text}\n```"

    tool = CmdTool(
        name=alias,
        command=cmd_value,
        args=base_args,
        cwd=cwd,
        env=env_values,
        shell=shell,
        description=desc,
    )
    entry = CmdInfra(type="cmd", name=alias, tools=[tool])
    registry.upsert(entry)
    save_infra(registry, infra_path)

    console.print(f"[green]Registered command:[/green] {alias}")
    console.print(f"[green]Command:[/green] {cmd_value} {' '.join(entry.args)}")
    if stored_path:
        console.print(f"[green]Command stored:[/green] {stored_path}")
    return entry


def add_mcp_entry(
    *,
    query: str,
    name: str | None,
    server: str | None,
    version: str,
    transport: str | None,
    registry_type: str | None,
    command: str | None,
    arg: list[str] | None,
    env: list[str] | None,
    header: list[str] | None,
    registry_base: str,
    infra_path: Path | None,
    force: bool,
) -> None:
    show_header("MCP Add", "Register MCP servers from the registry", console)
    registry = load_infra(infra_path)
    alias = name or query
    existing = registry.get(alias)
    if existing and not force:
        fail(f"Infra entry already exists: {alias} (use --force to overwrite)")

    registry_type = registry_type.lower() if registry_type else None

    try:
        if server:
            server_data = fetch_server(server_name=server, version=version, registry_base=registry_base)
        else:
            matches = fetch_servers(search=query, version=version, registry_base=registry_base)
            best, others = _pick_server(matches, query)
            if others:
                other_names = [item.server.name for item in others]
                if other_names:
                    console.print(f"[yellow]Multiple matches found.[/yellow] Selected: {best.server.name}")
                    console.print(f"[yellow]Other matches:[/yellow] {', '.join(other_names)}")
            server_data = fetch_server(
                server_name=best.server.name,
                version=version,
                registry_base=registry_base,
            )
    except Exception as exc:
        fail(f"Failed to query MCP registry: {exc}")

    packages = server_data.packages
    remotes = server_data.remotes
    desired_transport = _normalize_transport(transport)

    if desired_transport is None:
        if any(pkg.transport is not None and pkg.transport.type == "stdio" for pkg in packages):
            desired_transport = "stdio"
        elif any(remote.type == "streamable-http" for remote in remotes):
            desired_transport = "streamable-http"
        elif packages:
            desired_transport = packages[0].transport.type if packages[0].transport else "stdio"
        elif remotes:
            desired_transport = remotes[0].type
        else:
            fail("Registry entry has no packages or remotes to install.")

    if desired_transport not in {"stdio", "streamable-http"}:
        fail(f"Unsupported MCP transport: {desired_transport}")

    selected_package = _pick_package(packages, transport=desired_transport, registry_type=registry_type)
    selected_remote = _pick_remote(remotes, desired_transport)
    if desired_transport == "streamable-http" and selected_remote is not None:
        selected_package = None

    if desired_transport == "streamable-http" and selected_remote is None and selected_package is None:
        fail("No streamable-http endpoint found for this server.")
    if desired_transport == "stdio" and selected_package is None:
        fail("No stdio package found for this server.")

    env_values = _parse_kv(env)
    header_values = _parse_kv(header)

    missing_env: list[str] = []
    header_defs: list[InputDef] = []
    url: str | None = None
    if selected_package:
        missing_env = _apply_defaults(selected_package.environmentVariables, env_values)
        if selected_package.transport:
            header_defs = selected_package.transport.headers
            url = selected_package.transport.url
    if selected_remote:
        header_defs = selected_remote.headers
        url = selected_remote.url
    missing_headers = _apply_defaults(header_defs, header_values)

    if missing_env:
        console.print(f"[yellow]Missing required env:[/yellow] {', '.join(missing_env)}")
    if missing_headers:
        console.print(f"[yellow]Missing required headers:[/yellow] {', '.join(missing_headers)}")

    cmd = command
    args: list[str] = []
    if desired_transport == "stdio":
        if selected_package:
            inferred_cmd, inferred_args = _build_stdio_command(selected_package)
            cmd = cmd or inferred_cmd
            args = inferred_args
        if arg:
            args = args + arg
        if not cmd:
            fail("Unable to determine stdio command. Provide --command explicitly.")

    if desired_transport == "streamable-http" and not url:
        fail("streamable-http transport requires a URL.")
    metadata: dict[str, Any] = {}
    if selected_package:
        metadata["package"] = selected_package.model_dump(exclude_none=True)
    if selected_remote:
        metadata["remote"] = selected_remote.model_dump(exclude_none=True)

    entry = McpInfra(
        type="mcp",
        name=alias,
        transport=desired_transport or "stdio",
        command=cmd,
        args=args,
        env=env_values,
        url=url,
        headers=header_values,
        server=server_data.name,
        version=server_data.version,
        description=server_data.description,
        registry_type=selected_package.registryType if selected_package else None,
        package=selected_package.identifier if selected_package else None,
        metadata=metadata,
    )

    registry.upsert(entry)
    save_infra(registry, infra_path)
    console.print(f"[green]Registered MCP:[/green] {alias}")
    console.print(f"[green]Transport:[/green] {entry.transport}")
    if entry.command:
        console.print(f"[green]Command:[/green] {entry.command} {' '.join(entry.args)}")
    if entry.url:
        console.print(f"[green]URL:[/green] {entry.url}")


@add_app.command("python")
def add_python(
    name: str = typer.Argument(..., help="Infra name"),
    path: str | None = typer.Argument(None, help="Python file or package path"),
    path_opt: str | None = typer.Option(None, "--path", help="Python file or package path"),
    module: str | None = typer.Option(None, "--module", help="Import module name"),
    infra: Path | None = typer.Option(None, "--infra", help="Path to infra.yaml"),
    use_global: bool = typer.Option(False, "-g", "--global", help="Use ~/.mtp/infra.yaml"),
    force: bool = typer.Option(False, "--force", help="Overwrite existing entry"),
) -> None:
    infra_path = resolve_infra_path(None, infra, use_global)
    resolved_path = resolve_value(path, path_opt, "path", required=True)
    entry, resolved = _add_python(
        path=Path(resolved_path),
        name=name,
        module=module,
        infra_path=infra_path,
        force=force,
    )
    _stage_python_infra(entry, resolved)


@add_app.command("openapi")
def add_openapi(
    name: str = typer.Argument(..., help="SDK name"),
    source: str | None = typer.Argument(None, help="OpenAPI/gRPC spec URL or path"),
    source_opt: str | None = typer.Option(None, "--source", help="OpenAPI/gRPC spec URL or path"),
    api_type: str | None = typer.Option(
        None, "--type", help="openapi or grpc (optional, inferred from source extension)"
    ),
    client_config: Path | None = typer.Option(
        None, "--client-config", help="Path to openapi-python-client config (YAML/JSON)"
    ),
    auth_header_name: str | None = typer.Option(
        None, "--auth-header", help="Override AuthenticatedClient header name (e.g. X-API-Key)"
    ),
    auth_prefix: str | None = typer.Option(
        None, "--auth-prefix", help="Override AuthenticatedClient prefix (e.g. empty for API keys)"
    ),
    infra: Path | None = typer.Option(None, "--infra", help="Path to infra.yaml"),
    use_global: bool = typer.Option(False, "-g", "--global", help="Use ~/.mtp/infra.yaml"),
    force: bool = typer.Option(False, "--force", help="Overwrite existing entry"),
) -> None:
    infra_path = resolve_infra_path(None, infra, use_global)
    resolved_source = resolve_value(source, source_opt, "source", required=True)
    entry = _add_openapi(
        name=name,
        api_type=api_type,
        source=resolved_source,
        client_config=client_config,
        auth_header_name=auth_header_name,
        auth_prefix=auth_prefix,
        infra_path=infra_path,
        force=force,
    )
    _stage_openapi_infra(entry)


@add_app.command("cmd")
def add_cmd(
    name: str = typer.Argument(..., help="Infra name"),
    command: str | None = typer.Argument(None, help="Command string or executable path"),
    command_opt: str | None = typer.Option(None, "--cmd", help="Command string or executable path"),
    arg: list[str] = typer.Option(None, "--arg", help="Extra args for --cmd"),
    env: list[str] = typer.Option(None, "--env", help="KEY=VALUE for environment variables"),
    cwd: str | None = typer.Option(None, "--cwd", help="Working directory for command tools"),
    shell: bool = typer.Option(False, "--shell", help="Run command through the shell"),
    description: str | None = typer.Option(None, "--description", help="Description for command tools"),
    infra: Path | None = typer.Option(None, "--infra", help="Path to infra.yaml"),
    use_global: bool = typer.Option(False, "-g", "--global", help="Use ~/.mtp/infra.yaml"),
    force: bool = typer.Option(False, "--force", help="Overwrite existing entry"),
) -> None:
    infra_path = resolve_infra_path(None, infra, use_global)
    resolved_command = resolve_value(command, command_opt, "command", required=True)
    entry = _add_cmd(
        target=name,
        command=resolved_command,
        arg=arg,
        env=env,
        cwd=cwd,
        shell=shell,
        description=description,
        infra_path=infra_path,
        force=force,
    )
    _stage_cmd_infra(entry)


@add_app.command("mcp")
def add_mcp(
    query: str = typer.Argument(..., help="MCP query or server name"),
    name: str | None = typer.Option(None, "--name", help="Local alias for the server/module"),
    server: str | None = typer.Option(None, "--server", help="Exact registry server name"),
    version: str = typer.Option("latest", "--version", help="Registry version to resolve"),
    transport: str | None = typer.Option(None, "--transport", help="stdio or streamhttp"),
    registry_type: str | None = typer.Option(None, "--registry-type", help="Prefer a registry type (npm/pypi/oci/nuget/mcpb)"),
    command: str | None = typer.Option(None, "--command", help="Override stdio command for MCP"),
    arg: list[str] = typer.Option(None, "--arg", help="Extra args for stdio command"),
    env: list[str] = typer.Option(None, "--env", help="KEY=VALUE for environment variables"),
    header: list[str] = typer.Option(None, "--header", help="KEY=VALUE for HTTP headers"),
    registry_base: str = typer.Option(MCP_REGISTRY_BASE, "--registry-base", help="Registry API base URL"),
    infra: Path | None = typer.Option(None, "--infra", help="Path to infra.yaml"),
    use_global: bool = typer.Option(False, "-g", "--global", help="Use ~/.mtp/infra.yaml"),
    force: bool = typer.Option(False, "--force", help="Overwrite existing entry"),
) -> None:
    infra_path = resolve_infra_path(None, infra, use_global)
    add_mcp_entry(
        query=query,
        name=name,
        server=server,
        version=version,
        transport=transport,
        registry_type=registry_type,
        command=command,
        arg=arg,
        env=env,
        header=header,
        registry_base=registry_base,
        infra_path=infra_path,
        force=force,
    )
