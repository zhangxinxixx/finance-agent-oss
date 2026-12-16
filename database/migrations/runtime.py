"""Runtime entrypoints for applying Alembic migrations."""

from __future__ import annotations

import os
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory


_MIGRATIONS_DIR = Path(__file__).resolve().parent
_ALEMBIC_INI = _MIGRATIONS_DIR / "alembic.ini"


def alembic_config_value(value: str) -> str:
    """Escape ConfigParser interpolation while preserving the resolved URL."""
    return value.replace("%", "%%")


def build_alembic_config(database_url: str | None = None) -> Config:
    """Build an Alembic config pinned to this repo's migrations directory."""
    config = Config(str(_ALEMBIC_INI))
    config.set_main_option("script_location", str(_MIGRATIONS_DIR))
    resolved_url = database_url or os.getenv("DATABASE_URL")
    if resolved_url:
        config.set_main_option("sqlalchemy.url", alembic_config_value(resolved_url))
    config.attributes["database_url_explicit"] = database_url is not None
    return config


def get_expected_alembic_heads(database_url: str | None = None) -> tuple[str, ...]:
    config = build_alembic_config(database_url)
    # Reading revision metadata must not mutate sys.path on every readiness check.
    config.set_main_option("prepend_sys_path", "")
    return tuple(sorted(ScriptDirectory.from_config(config).get_heads()))


def get_repository_alembic_head(database_url: str | None = None) -> str:
    heads = get_expected_alembic_heads(database_url)
    if len(heads) != 1:
        raise RuntimeError(f"Expected one repository Alembic head, found {len(heads)}: {heads}")
    return heads[0]


def run_database_migrations(database_url: str | None = None) -> None:
    """Upgrade the configured database to the latest Alembic revision."""
    command.upgrade(build_alembic_config(database_url), "head")
