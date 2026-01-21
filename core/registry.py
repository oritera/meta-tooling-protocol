"""
Infra SDK registry utilities (YAML-backed).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field
import yaml

__all__ = [
    "InfraConfig",
    "SdkEntry",
    "InfraRegistry",
    "registry_path_default",
    "load_registry",
    "save_registry",
]


def registry_path_default() -> Path:
    return Path.cwd() / "infra.yaml"


class InfraConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    default_generator: str = "fern"


class SdkEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    source: str
    type: str | None = None
    generator: str | None = None


class InfraRegistry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    config: InfraConfig = Field(default_factory=InfraConfig)
    sdks: list[SdkEntry] = Field(default_factory=list)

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

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump(exclude_none=True, exclude_defaults=True)


def load_registry(path: Path | None = None) -> InfraRegistry:
    path = path or registry_path_default()
    if not path.exists():
        return InfraRegistry()
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return InfraRegistry.model_validate(data)


def save_registry(registry: InfraRegistry, path: Path | None = None) -> None:
    path = path or registry_path_default()
    payload = registry.to_dict()
    path.write_text(
        yaml.safe_dump(payload, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
