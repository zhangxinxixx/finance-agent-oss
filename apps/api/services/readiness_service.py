"""Read-only readiness checks, independent of process liveness and Redis."""
from __future__ import annotations

from alembic.migration import MigrationContext
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from database.migrations.runtime import get_expected_alembic_heads


class _SchemaOutOfDateError(Exception):
    pass


_startup_failure: tuple[str, tuple[str, ...] | None] | None = None


def reset_startup_migration_state() -> None:
    global _startup_failure
    _startup_failure = None


def record_startup_migration_result(succeeded: bool, *, error_code: str | None = None,
                                    observed_revisions: tuple[str, ...] | None = None) -> None:
    global _startup_failure
    _startup_failure = None if succeeded else (error_code or "migration_failed", observed_revisions)


def observed_revisions_after_failure(bind) -> tuple[str, ...] | None:
    try:
        with bind.connect() as connection:
            return tuple(sorted(MigrationContext.configure(connection).get_current_heads()))
    except (SQLAlchemyError, OSError):
        return None


def _probe_database() -> tuple[str, ...]:
    from database.models.engine import engine
    from database.models.analysis import AnalysisSnapshot
    from database.models.report import ReportItem
    from database.models.task import TaskRun, TaskStep

    # A dedicated short-lived connection bounds PostgreSQL startup probes and
    # never changes the transaction/pool of an in-flight application request.
    options = {"connect_timeout": 3, "options": "-c statement_timeout=3000"} if engine.dialect.name == "postgresql" else {}
    probe = create_engine(engine.url, poolclass=NullPool, connect_args=options)
    try:
        with probe.connect() as connection:
            connection.execute(text("SELECT 1"))
            revisions = tuple(sorted(MigrationContext.configure(connection).get_current_heads()))
            if revisions != get_expected_alembic_heads():
                raise _SchemaOutOfDateError
            for model in (TaskRun, TaskStep, AnalysisSnapshot, ReportItem):
                connection.execute(select(model).limit(0))
            return revisions
    finally:
        probe.dispose()


def get_readiness() -> dict:
    try:
        current = _probe_database()
    except _SchemaOutOfDateError:
        reason = "migration_failed" if _startup_failure else "schema_out_of_date"
    except (SQLAlchemyError, OSError):
        reason = "unavailable_or_schema_missing"
    else:
        if _startup_failure is None:
            return {"status": "ready", "checks": {"database": "ready"}}
        _, failed_revisions = _startup_failure
        if failed_revisions is None or current != failed_revisions:
            return {"status": "ready", "checks": {"database": "ready"}}
        reason = "migration_failed"
    return {"status": "not_ready", "checks": {"database": reason}}
