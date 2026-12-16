"""Health endpoint tests。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from apps.api.main import app

client = TestClient(app)


def test_health_returns_ok():
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_readiness_tracks_migration_failure_and_external_recovery(tmp_path, monkeypatch):
    from alembic import command
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from apps.api import main
    from apps.api.services import ds_status_init, readiness_service
    from database.migrations.runtime import build_alembic_config, run_database_migrations
    from database.models import engine as models

    url = f"sqlite:///{tmp_path / 'schema.db'}"
    engine = create_engine(url)
    command.upgrade(build_alembic_config(url), "20261105_0033")
    monkeypatch.setattr(models, "engine", engine)
    monkeypatch.setattr(models, "SessionLocal", sessionmaker(engine))
    monkeypatch.setattr(main, "_database_reachable", lambda: True)
    monkeypatch.setattr(ds_status_init, "init_data_source_status", lambda: None)

    def fail(_url):
        raise RuntimeError("secret-db-password")

    def check(api, status, database):
        response = api.get("/ready")
        assert response.status_code == status
        assert response.json() == {"status": "ready" if status == 200 else "not_ready",
                                   "checks": {"database": database}}
        assert api.get("/health").json() == {"status": "ok"}

    readiness_service.reset_startup_migration_state()
    try:
        check(client, 503, "schema_out_of_date")
        monkeypatch.setattr(main, "run_database_migrations", fail)
        with TestClient(app) as api:
            check(api, 503, "migration_failed")
            run_database_migrations(url)
            check(api, 200, "ready")
        with TestClient(app) as api:
            check(api, 503, "migration_failed")  # Failure at head needs a successful startup.
        readiness_service.record_startup_migration_result(False, error_code="OperationalError", observed_revisions=None)
        check(client, 200, "ready")  # Transient startup failure with unobserved revision recovers once DB is at head.
        monkeypatch.setattr(main, "run_database_migrations", run_database_migrations)
        with TestClient(app) as api:
            check(api, 200, "ready")
    finally:
        readiness_service.reset_startup_migration_state()
        engine.dispose()
