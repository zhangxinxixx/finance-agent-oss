"""Archive configuration shared by the premarket collectors and readers."""
from pathlib import Path

from dagster import Config
from pydantic import Field

from apps.runtime.storage_paths import project_artifact_path


def _default_storage_root() -> str:
    return str(project_artifact_path("storage", project_root=Path.cwd()))


class StorageConfig(Config):
    storage_root: str = Field(default_factory=_default_storage_root)
