"""
Infra registry utilities (YAML-backed).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
import yaml

__all__ = [
    "InfraConfig",
    "SdkEntry",
    "McpEntry",
    "PythonEntry",
    "CmdEntry",
    "InfraRegistry",
    "mtp_root",
    "registry_path_default",
    "load_registry",
    "save_registry",
]

def mtp_root() -> Path:
    return Path.home() / ".mtp"


def registry_path_default() -> Path:
    return mtp_root() / "infra.yaml"


class InfraConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    default_generator: str = "openapi"


class SdkEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    source: str
    type: str | None = None
    generator: str | None = None


class McpEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    transport: str
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    url: str | None = None
    headers: dict[str, str] = Field(default_factory=dict)
    server: str | None = None
    version: str | None = None
    description: str | None = None
    registry_type: str | None = None
    package: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class PythonEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    path: str
    module: str | None = None
    description: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class CmdEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    command: str
    args: list[str] = Field(default_factory=list)
    cwd: str | None = None
    env: dict[str, str] = Field(default_factory=dict)
    shell: bool = False
    description: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class InfraRegistry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    config: InfraConfig = Field(default_factory=InfraConfig)
    dependencies: list[str] = Field(default_factory=list)
    sdks: list[SdkEntry] = Field(default_factory=list)
    mcps: list[McpEntry] = Field(default_factory=list)
    python: list[PythonEntry] = Field(default_factory=list)
    cmd: list[CmdEntry] = Field(default_factory=list)

    def get(self, name: str) -> SdkEntry | None:
        for entry in self.sdks:
            if entry.name == name:
                return entry
        return None

    def upsert(self, entry: SdkEntry) -> None:
        existing = self.get(entry.name)
        if existing is None:
            self.sdks.append(entry)
            return
        for idx, item in enumerate(self.sdks):
            if item.name == entry.name:
                self.sdks[idx] = entry
                return

    def remove(self, name: str) -> None:
        self.sdks = [item for item in self.sdks if item.name != name]

    def get_mcp(self, name: str) -> McpEntry | None:
        for entry in self.mcps:
            if entry.name == name:
                return entry
        return None

    def upsert_mcp(self, entry: McpEntry) -> None:
        existing = self.get_mcp(entry.name)
        if existing is None:
            self.mcps.append(entry)
            return
        for idx, item in enumerate(self.mcps):
            if item.name == entry.name:
                self.mcps[idx] = entry
                return

    def remove_mcp(self, name: str) -> None:
        self.mcps = [item for item in self.mcps if item.name != name]

    def get_python(self, name: str) -> PythonEntry | None:
        for entry in self.python:
            if entry.name == name:
                return entry
        return None

    def upsert_python(self, entry: PythonEntry) -> None:
        existing = self.get_python(entry.name)
        if existing is None:
            self.python.append(entry)
            return
        for idx, item in enumerate(self.python):
            if item.name == entry.name:
                self.python[idx] = entry
                return

    def remove_python(self, name: str) -> None:
        self.python = [item for item in self.python if item.name != name]

    def get_cmd(self, name: str) -> CmdEntry | None:
        for entry in self.cmd:
            if entry.name == name:
                return entry
        return None

    def upsert_cmd(self, entry: CmdEntry) -> None:
        existing = self.get_cmd(entry.name)
        if existing is None:
            self.cmd.append(entry)
            return
        for idx, item in enumerate(self.cmd):
            if item.name == entry.name:
                self.cmd[idx] = entry
                return

    def remove_cmd(self, name: str) -> None:
        self.cmd = [item for item in self.cmd if item.name != name]

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(exclude_none=True, exclude_defaults=True)


def _normalize_entries(value: Any, *, kind: str) -> list[dict[str, Any]]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        entries: list[dict[str, Any]] = []
        for name, payload in value.items():
            if isinstance(payload, dict):
                entry = dict(payload)
                entry.setdefault("name", name)
            else:
                field = "path" if kind == "python" else "command"
                entry = {"name": name, field: payload}
            entries.append(entry)
        return entries
    return []


def load_registry(path: Path | None = None) -> InfraRegistry:
    path = path or registry_path_default()
    if not path.exists():
        return InfraRegistry()
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if isinstance(data, dict):
        data = dict(data)
        config = data.get("config")
        if isinstance(config, dict) and config.get("default_generator") == "fern":
            config["default_generator"] = "openapi"
        data["python"] = _normalize_entries(data.get("python"), kind="python")
        data["cmd"] = _normalize_entries(data.get("cmd"), kind="cmd")
        if isinstance(data.get("sdks"), list):
            for entry in data["sdks"]:
                if isinstance(entry, dict) and entry.get("generator") == "fern":
                    entry["generator"] = "openapi"
    return InfraRegistry.model_validate(data)


def save_registry(registry: InfraRegistry, path: Path | None = None) -> None:
    path = path or registry_path_default()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = registry.to_dict()
    path.write_text(
        yaml.safe_dump(payload, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
