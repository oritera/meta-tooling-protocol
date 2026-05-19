"""
Infra command - generate internal SDKs from OpenAPI specs.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Literal, NoReturn, Optional, Any
from urllib.parse import urlparse
from urllib.request import url2pathname

import typer
import yaml
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from .utils import show_header, infra_root, sdk_root, cleanup_paths
from mtp.infra.models import (
    InfraManager,
    MTP_ROOT,
    OpenApiInfra,
    load_infra,
    resolve_infra_path as resolve_infra_path_model,
    save_infra,
)
from mtp.core.docgen import docs as generate_docs
from mtp.core.utils import find_openapi_spec_file, infer_api_type


console = Console()
infra_app = typer.Typer(help="Manage infra SDKs.")


def _fail(message: str) -> NoReturn:
    console.print(f"[red]? {message}[/red]")
    raise typer.Exit(1)


def _registry_path(path: Path | None = None, use_global: bool = False) -> Path:
    path = _normalize_path(path)
    use_global = _normalize_flag(use_global)
    if path is not None:
        return path.expanduser()
    if use_global:
        return MTP_ROOT / "infra.yaml"
    return resolve_infra_path_model()


def _normalize_flag(value: Any) -> bool:
    return value if isinstance(value, bool) else False


def _normalize_path(value: Path | str | None) -> Path | None:
    if isinstance(value, Path):
        return value
    if isinstance(value, str):
        return Path(value)
    return None


def _load_infra(path: Path | None = None, use_global: bool = False) -> InfraManager:
    return load_infra(_registry_path(path, use_global))


def _save_infra(registry: InfraManager, path: Path | None = None, use_global: bool = False) -> None:
    save_infra(registry, _registry_path(path, use_global))


def _find_entry(registry: InfraManager, name: str) -> Optional[OpenApiInfra]:
    return registry.get_openapi(name)


def _ensure_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def _download_url(url: str, target: Path) -> None:
    import httpx

    response = httpx.get(url, timeout=60)
    if response.status_code >= 400:
        _fail(f"Download failed: {response.status_code} {url}")
    target.write_bytes(response.content)


def _copy_source_path(source: Path, target_root: Path) -> Path:
    if source.is_dir():
        dest = target_root / source.name
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(source, dest)
        return dest
    dest = target_root / source.name
    shutil.copy2(source, dest)
    return dest


def _is_windows_path(source: str, scheme: str) -> bool:
    return len(scheme) == 1 and len(source) >= 3 and source[1] == ":" and source[2] in {"\\", "/"}


def _resolve_spec_path(api_type: Literal["openapi", "grpc"], source: str, sources_root: Path) -> Path:
    parsed = urlparse(source)
    scheme = parsed.scheme.lower()
    if scheme in {"http", "https"}:
        extension = Path(parsed.path).suffix.lower()
        if not extension:
            extension = ".json" if api_type == "openapi" else ".proto"
        filename = f"{api_type}{extension}"
        target = sources_root / filename
        _download_url(source, target)
        return target
    if scheme == "file":
        if parsed.netloc not in {"", "."}:
            _fail("file URL must be local (file://...)")
        local_raw = parsed.path
        if parsed.netloc == ".":
            local_raw = local_raw.lstrip("/")
        elif len(local_raw) >= 3 and local_raw[2] == ":":
            local_raw = local_raw.lstrip("/")
        local_path = Path(url2pathname(local_raw))
        return _copy_source_path(local_path, sources_root)
    if not scheme or _is_windows_path(source, scheme):
        local_path = Path(source)
        return _copy_source_path(local_path, sources_root)

    _fail("source must be a URL (http/https) or file URL (file://...)")


def _load_openapi_client_config(path: Path) -> dict[str, object]:
    raw = path.read_text(encoding="utf-8")
    data = yaml.safe_load(raw) or {}
    if not isinstance(data, Mapping):
        _fail(f"Invalid openapi-python-client config: {path}")
    if isinstance(data, dict):
        return data.copy()
    return dict(data)


def _write_openapi_client_config(
    config_path: Path,
    *,
    package_name: str,
    project_name: str,
    base_config: dict[str, object] | None,
) -> None:
    config = base_config.copy() if base_config else {}
    config["project_name_override"] = project_name
    config["package_name_override"] = package_name
    config_path.write_text(
        yaml.safe_dump(config, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )


def _find_openapi_spec_file(spec_root: Path) -> Path:
    try:
        return find_openapi_spec_file(spec_root)
    except ValueError as exc:
        _fail(str(exc))
    return spec_root  # Unreachable.


def _run_openapi_python_client(
    *,
    spec_path: Path,
    output_path: Path,
    config_path: Path,
) -> None:
    client_cmd = shutil.which("openapi-python-client")
    if client_cmd is None:
        _fail(
            "openapi-python-client CLI not found. Install it with `pip install openapi-python-client`."
        )
    cmd = [
        client_cmd,
        "generate",
        "--path",
        str(spec_path),
        "--output-path",
        str(output_path),
        "--config",
        str(config_path),
        "--overwrite",
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        message = result.stderr.strip() or result.stdout.strip()
        _fail(f"SDK generate failed: {message}")


def _patch_openapi_auth_defaults(
    *,
    sdk_root: Path,
    auth_header_name: str | None,
    auth_prefix: str | None,
) -> None:
    if auth_header_name is None and auth_prefix is None:
        return
    client_path: Path | None = None
    for candidate in sdk_root.rglob("client.py"):
        if not candidate.is_file():
            continue
        text = candidate.read_text(encoding="utf-8", errors="ignore")
        if "class AuthenticatedClient" in text:
            client_path = candidate
            break
    if not client_path:
        console.print("[yellow]Warn:[/yellow] AuthenticatedClient not found; auth override skipped.")
        return

    text = client_path.read_text(encoding="utf-8")
    updated = text
    if auth_prefix is not None:
        updated = re.sub(
            r'(?m)^\s*prefix:\s*str\s*=\s*".*?"\s*$',
            f'    prefix: str = "{auth_prefix}"',
            updated,
            count=1,
        )
    if auth_header_name is not None:
        updated = re.sub(
            r'(?m)^\s*auth_header_name:\s*str\s*=\s*".*?"\s*$',
            f'    auth_header_name: str = "{auth_header_name}"',
            updated,
            count=1,
        )
    if updated != text:
        client_path.write_text(updated, encoding="utf-8")


def _generate_sdk(
    *,
    name: str,
    api_type: Literal["openapi", "grpc"],
    source: str,
    client_config: Path | None,
    auth_header_name: str | None,
    auth_prefix: str | None,
    infra_path: Path | None,
) -> Path:
    if api_type != "openapi":
        _fail("gRPC SDK generation is not supported by openapi-python-client.")
    base_root = infra_root(infra_path)
    cache_root = base_root / "infra"
    sources_root = cache_root / "sources" / name
    client_root = cache_root / "openapi" / name
    sdk_root_path = sdk_root(infra_path) / name

    cleanup_paths(sources_root, client_root, sdk_root_path)
    _ensure_dir(sources_root)
    _ensure_dir(client_root)
    _ensure_dir(sdk_root_path)

    console.print(f"[cyan]-> Source: {source}[/cyan]")
    spec_path_resolved = _resolve_spec_path(
        api_type=api_type,
        source=source,
        sources_root=sources_root,
    )
    if spec_path_resolved.is_dir():
        spec_path_resolved = _find_openapi_spec_file(spec_path_resolved)

    base_config = _load_openapi_client_config(client_config) if client_config else {}
    config_path = client_root / "openapi-python-client.yml"
    _write_openapi_client_config(
        config_path,
        package_name=name,
        project_name=name,
        base_config=base_config,
    )

    console.print("[cyan]-> Running SDK generator (openapi-python-client)[/cyan]")
    _run_openapi_python_client(
        spec_path=spec_path_resolved,
        output_path=sdk_root_path,
        config_path=config_path,
    )
    _patch_openapi_auth_defaults(
        sdk_root=sdk_root_path,
        auth_header_name=auth_header_name,
        auth_prefix=auth_prefix,
    )
    return sdk_root_path


@infra_app.command("add")
def infra_add(
    name: str = typer.Argument(..., help="SDK name"),
    api_type: Optional[Literal["openapi", "grpc"]] = typer.Option(
        None, "--type", help="openapi or grpc (optional, inferred from source extension)"
    ),
    source: str = typer.Option(
        ...,
        "--source",
        help="Spec URL (http/https, file://..., or local path)",
    ),
    client_config: Optional[Path] = typer.Option(
        None, "--client-config", help="Path to openapi-python-client config (YAML/JSON)"
    ),
    auth_header_name: Optional[str] = typer.Option(
        None, "--auth-header", help="Override AuthenticatedClient header name (e.g. X-API-Key)"
    ),
    auth_prefix: Optional[str] = typer.Option(
        None, "--auth-prefix", help="Override AuthenticatedClient prefix (e.g. empty for API keys)"
    ),
    infra: Optional[Path] = typer.Option(None, "--infra", help="Path to infra.yaml"),
    use_global: bool = typer.Option(False, "-g", "--global", help="Use ~/.mtp/infra.yaml"),
    force: bool = typer.Option(False, "--force", help="Overwrite existing SDK entry"),
) -> None:
    """
    Add an SDK from OpenAPI or gRPC and generate it via openapi-python-client.
    """
    show_header("Infra SDK Generator", "Generate internal SDKs from OpenAPI (openapi-python-client)", console)

    infra_path = _registry_path(infra, use_global)
    registry = _load_infra(infra_path)
    existing = _find_entry(registry, name)
    if existing and not force:
        _fail(f"SDK already exists: {name} (use --force to overwrite)")

    resolved_type = api_type or infer_api_type(source)
    entry = OpenApiInfra(
        name=name,
        source=source,
        type=resolved_type,
        generator=registry.config.default_generator,
        auth_header_name=auth_header_name,
        auth_prefix=auth_prefix,
    )
    if resolved_type == "grpc":
        registry.upsert(entry)
        _save_infra(registry, infra_path)
        console.print(
            Panel.fit(
                f"[yellow]gRPC SDK generation is not supported yet.[/yellow]\n"
                f"[green]Registered:[/green] {name}",
                border_style="yellow",
            )
        )
        return
    sdk_root = _generate_sdk(
        name=name,
        api_type=resolved_type,
        source=source,
        client_config=client_config,
        auth_header_name=auth_header_name,
        auth_prefix=auth_prefix,
        infra_path=infra_path,
    )
    registry.upsert(entry)
    _save_infra(registry, infra_path)
    console.print(
        Panel.fit(
            f"[green]SDK generated:[/green] {name}\n"
            f"[green]Path:[/green] {sdk_root}",
            border_style="green",
        )
    )


@infra_app.command("list")
def infra_list(
    infra: Optional[Path] = typer.Option(None, "--infra", help="Path to infra.yaml"),
    use_global: bool = typer.Option(False, "-g", "--global", help="Use ~/.mtp/infra.yaml"),
) -> None:
    """List generated SDKs."""
    show_header("Infra SDK Registry", "Internal SDKs", console)
    infra_path = _registry_path(infra, use_global)
    registry = _load_infra(infra_path)
    table = Table(show_header=True)
    table.add_column("Name", style="cyan")
    table.add_column("Type", style="magenta")
    table.add_column("Source", style="yellow")
    for entry in registry.sdks:
        entry_type = entry.type or infer_api_type(entry.source)
        table.add_row(
            entry.name,
            entry_type,
            entry.source,
        )
    console.print(table)


@infra_app.command("remove")
def infra_remove(
    name: str = typer.Argument(..., help="SDK name"),
    keep_sources: bool = typer.Option(
        False, "--keep-sources", help="Keep cached sources and generator config"
    ),
    infra: Optional[Path] = typer.Option(None, "--infra", help="Path to infra.yaml"),
    use_global: bool = typer.Option(False, "-g", "--global", help="Use ~/.mtp/infra.yaml"),
) -> None:
    """Remove an SDK entry and generated output."""
    show_header("Infra SDK Remove", "Remove internal SDKs", console)

    infra_path = _registry_path(infra, use_global)
    registry = _load_infra(infra_path)
    entry = _find_entry(registry, name)
    if not entry:
        _fail(f"SDK not found: {name}")

    base_root = infra_root(infra_path)
    cache_root = base_root / "infra"
    sources_root = cache_root / "sources" / name
    client_root = cache_root / "openapi" / name
    sdk_root_path = sdk_root(infra_path) / name

    cleanup_paths(sdk_root_path)
    if not keep_sources:
        cleanup_paths(sources_root, client_root)

    registry.remove(name)
    _save_infra(registry, infra_path)
    console.print(f"[green]Removed SDK:[/green] {name}")


@infra_app.command("index")
def infra_index(
    infra: Optional[Path] = typer.Option(None, "--infra", help="Path to infra.yaml"),
    use_global: bool = typer.Option(False, "-g", "--global", help="Use ~/.mtp/infra.yaml"),
) -> None:
    """Regenerate all SDKs from infra.yaml (default: ./infra.yaml)."""
    show_header("Infra Index", "Regenerate infra SDKs", console)
    infra_path = _registry_path(infra, use_global)
    registry = _load_infra(infra_path)
    for entry in registry.sdks:
        generator = entry.generator or registry.config.default_generator
        if generator not in {"openapi", "openapi-python-client"}:
            console.print(f"[yellow]skip[/yellow] {entry.name} (generator={generator})")
            continue
        api_type = entry.type or infer_api_type(entry.source)
        if api_type == "grpc":
            console.print(f"[yellow]skip[/yellow] {entry.name} (grpc not supported)")
            continue
        _generate_sdk(
            name=entry.name,
            api_type=api_type,
            source=entry.source,
            client_config=None,
            auth_header_name=entry.auth_header_name,
            auth_prefix=entry.auth_prefix,
            infra_path=infra_path,
        )
        console.print(f"[green]Regenerated SDK:[/green] {entry.name}")


@infra_app.command("doc")
def infra_doc(
    namespace: Optional[str] = typer.Option(None, "--namespace", help="SDK namespace (e.g. petstore)"),
    toolset: Optional[str] = typer.Option(None, "--toolset", help="Toolset name (e.g. fingerprint)"),
    tool: Optional[str] = typer.Option(None, "--tool", help="Tool name (e.g. list_pets)"),
    output: Optional[Path] = typer.Option(None, "--output", help="Write docs to file"),
    infra: Optional[Path] = typer.Option(None, "--infra", help="Path to infra.yaml"),
    use_global: bool = typer.Option(False, "-g", "--global", help="Use ~/.mtp/infra.yaml"),
) -> None:
    """Generate multi-level docs for infra SDKs."""
    show_header("Infra Docs", "Generate infra docs", console)
    infra_path = _registry_path(infra, use_global)
    registry = _load_infra(infra_path)
    if not registry.sdks:
        _fail("No infra SDKs registered. Run `mtp add openapi <name> <spec>` first.")
    try:
        sys.path.insert(0, str(sdk_root(infra_path)))
        content = generate_docs(
            namespace=namespace,
            toolset=toolset,
            tool=tool,
            generator="openapi",
            infra=registry,
        )
    except Exception as exc:
        _fail(f"Failed to generate docs: {exc}")
    if not content.strip():
        _fail("No docs generated. Check that the SDK package exists and is importable.")

    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        with open(output, "w", encoding="utf-8") as f:
            f.write(content)
        console.print(f"[green]Docs saved to {output}[/green]")
    else:
        console.print(content)
