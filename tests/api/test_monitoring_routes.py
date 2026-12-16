import json

import pytest
from fastapi.testclient import TestClient

from apps.api.main import app
from apps.monitoring import system_health


@pytest.mark.parametrize("slug,folder", [("system-health", "system_monitor"), ("warehouse-freshness", "warehouse_freshness")])
def test_monitoring_routes_only_read_existing_snapshot(monkeypatch, tmp_path, slug, folder):
    monkeypatch.setenv("FINANCE_AGENT_STORAGE_ROOT", str(tmp_path))
    monkeypatch.setattr(system_health, "collect_system_health", lambda **kw: pytest.fail("unexpected probes"))
    client = TestClient(app)
    url = f"/api/monitoring/{slug}/latest"
    assert client.get(url).status_code == 404
    path = tmp_path / "monitoring" / folder / "latest.json"
    path.parent.mkdir(parents=True)
    payload = {"status": "warn", "items": [{"source": "fred", "status": "late"}]}
    path.write_text(json.dumps(payload))
    assert client.get(url).json() == payload
    path.write_text("bad JSON")
    assert client.get(url).status_code == 503
