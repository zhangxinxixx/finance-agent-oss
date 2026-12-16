"""SQLite returns UTC DB timestamps without tzinfo; host TZ must not shift them."""
from datetime import datetime, timedelta, timezone
import os
import time
from types import SimpleNamespace

import pytest

from apps.api.services.report_index_service import _generated_at_from_artifacts
from apps.api.services.report_reading.common import _generated_at_from_datetime
from apps.api.services.report_reading.artifacts import _to_report_artifact_schema
from apps.api.services.report_reading.detail import _build_report_detail_from_item
from database.models.report import ReportArtifact, ReportItem


@pytest.fixture
def shanghai_host():
    previous = os.environ.get("TZ")
    os.environ["TZ"] = "Asia/Shanghai"
    time.tzset()
    yield
    if previous is None:
        os.environ.pop("TZ", None)
    else:
        os.environ["TZ"] = previous
    time.tzset()


@pytest.mark.parametrize("stamp", [
    datetime(2026, 10, 20, 7, 17, 37),
    datetime(2026, 10, 20, 15, 17, 37, tzinfo=timezone(timedelta(hours=8))),
])
def test_report_index_normalizes_database_utc_independently_of_host(shanghai_host, stamp):
    expected = "2026-10-20T07:17:37+00:00"
    assert _generated_at_from_datetime(stamp) == expected
    artifact = SimpleNamespace(generated_at=stamp, updated_at=None, created_at=None)
    assert _generated_at_from_artifacts([artifact]) == expected


def test_registered_detail_and_attachment_serialize_utc(shanghai_host):
    stamp = datetime(2026, 10, 20, 7, 17, 37)
    item = ReportItem(report_id="example", family="macro_report", title="example",
        data_status="partial", lifecycle_status="needs_review",
        source_refs=[], report_metadata={}, created_at=stamp, updated_at=stamp)
    artifact = ReportArtifact(artifact_id="body", report_id="example", artifact_type="analysis_md",
        file_path="storage/outputs/example.md", generated_at=stamp, is_primary=True)
    detail = _build_report_detail_from_item(item, [])
    assert detail.model_dump(mode="json")["generated_at"] == "2026-10-20T07:17:37Z"
    assert _to_report_artifact_schema(artifact).model_dump(mode="json")["generated_at"] == "2026-10-20T07:17:37Z"
