"""
Helpers for managing the MTP git-backed registry and local infra cache.
"""

from __future__ import annotations

from pathlib import Path
from typing import Iterable
from urllib.parse import urlparse
from urllib.request import url2pathname
import shutil
import subprocess

import yaml
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from mtp.infra.models import (
    CmdInfra,
    InfraItem,
    McpInfra,
    OpenApiInfra,
    PythonInfra,
    MTP_ROOT,
)

__all__ = [
    "MTP_REGISTRY_ROOT",
    "MTP_REGISTRIES_PATH",
    "MTP_INFRA_ROOT",
    "RegistryEntry",
    "RegistryConfig",
    "load_registries",
    "save_registries",
    "registry_name_from_url",
    "add_registry",
    "ensure_registry_checkout",
    "find_registry_entry",
    "registry_entry_path",
    "read_mtp_yaml",
    "write_mtp_yaml",
    "local_infra_dir",
    "copy_registry_namespace",
    "normalize_entry_paths",
]

MTP_REGISTRY_ROOT = MTP_ROOT / "registry"
MTP_REGISTRIES_PATH = MTP_ROOT / "registries.yaml"
MTP_INFRA_ROOT = MTP_ROOT / "infra"

_INFRA_ADAPTER = TypeAdapter(InfraItem)


class RegistryEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    url: str
    path: str


class RegistryConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    registries: list[RegistryEntry] = Field(default_factory=list)


def load_registries(path: Path | None = None) -> RegistryConfig:
    path = path or MTP_REGISTRIES_PATH
    if not path.exists():
        return RegistryConfig()
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return RegistryConfig.model_validate(data)


def save_registries(config: RegistryConfig, path: Path | None = None) -> None:
    path = path or MTP_REGISTRIES_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = config.model_dump(exclude_none=True, exclude_defaults=True)
    path.write_text(
        yaml.safe_dump(payload, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )


def registry_name_from_url(url: str) -> str:
    parsed = urlparse(url)
    name = Path(parsed.path).name if parsed.scheme else Path(url).name
    if name.endswith(".git"):
        name = name[:-4]
    return name or "registry"


def add_registry(url: str, name: str | None = None) -> RegistryEntry:
    registry_name = name or registry_name_from_url(url)
    registry_root = MTP_REGISTRY_ROOT / registry_name

    config = load_registries()
    for entry in config.registries:
        if entry.name == registry_name:
            if entry.url != url:
                raise RuntimeError(
                    f"Registry name already exists with different URL: {registry_name}"
                )
            ensure_registry_checkout(entry, update=True)
            return entry

    registry_root.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "clone", url, str(registry_root)], check=True)
    entry = RegistryEntry(name=registry_name, url=url, path=str(registry_root))
    config.registries.append(entry)
    save_registries(config)
    return entry


def ensure_registry_checkout(entry: RegistryEntry, update: bool = True) -> None:
    repo_path = Path(entry.path)
    if not repo_path.exists():
        repo_path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "clone", entry.url, str(repo_path)], check=True)
        return
    if update:
        subprocess.run(["git", "pull", "--ff-only"], cwd=repo_path, check=True)


def registry_entry_path(entry: RegistryEntry, namespace: str) -> Path:
    return Path(entry.path) / "infra" / namespace / "mtp.yaml"


def find_registry_entry(
    namespace: str,
    registries: Iterable[RegistryEntry],
    *,
    update: bool = True,
) -> tuple[RegistryEntry, Path] | None:
    for entry in registries:
        ensure_registry_checkout(entry, update=update)
        path = registry_entry_path(entry, namespace)
        if path.exists():
            return entry, path
    return None


def read_mtp_yaml(path: Path) -> InfraItem:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if data is None:
        raise ValueError("mtp.yaml is empty")
    return _INFRA_ADAPTER.validate_python(data)


def write_mtp_yaml(path: Path, entry: InfraItem) -> None:
    payload = entry.model_dump(exclude_none=True, exclude_defaults=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(payload, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )


def local_infra_dir(namespace: str) -> Path:
    return MTP_INFRA_ROOT / namespace


def copy_registry_namespace(src_dir: Path, dest_dir: Path) -> None:
    if dest_dir.exists():
        shutil.rmtree(dest_dir)
    dest_dir.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src_dir, dest_dir)


def _normalize_source_value(source: str, base_dir: Path) -> str:
    parsed = urlparse(source)
    scheme = parsed.scheme.lower()
    if scheme in {"http", "https"}:
        return source
    if scheme == "file":
        local_raw = parsed.path
        if parsed.netloc == ".":
            local_raw = local_raw.lstrip("/")
        elif len(local_raw) >= 3 and local_raw[2] == ":":
            local_raw = local_raw.lstrip("/")
        local_path = Path(url2pathname(local_raw))
        if not local_path.is_absolute():
            local_path = base_dir / local_path
        return str(local_path.resolve())
    if scheme:
        return source
    local_path = Path(source)
    if not local_path.is_absolute():
        local_path = base_dir / local_path
    return str(local_path.resolve())


def normalize_entry_paths(entry: InfraItem, base_dir: Path) -> InfraItem:
    if entry.type == "python":
        path_obj = Path(entry.path)
        if not path_obj.is_absolute():
            resolved = str((base_dir / path_obj).resolve())
            if resolved != entry.path:
                return entry.model_copy(update={"path": resolved})
        return entry
    if entry.type in {"openapi", "grpc"}:
        normalized = _normalize_source_value(entry.source, base_dir)
        if normalized != entry.source:
            return entry.model_copy(update={"source": normalized})
        return entry
    return entry
