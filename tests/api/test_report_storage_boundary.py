"""Final-report reads stay inside the trusted outputs artifact boundary."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from apps.api.services import report_storage_service as service
from database.models.analysis import ensure_analysis_tables
from database.models.report import ReportArtifact, ReportBase, ReportItem


DATE = "2026-05-14"
RUN_ID = "run-001"
REPORT_RELATIVE = f"storage/outputs/final_report/XAUUSD/{DATE}/{RUN_ID}/final_report.md"


@pytest.fixture
def db_session() -> Session:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    ensure_analysis_tables(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as session:
        yield session
    engine.dispose()


def _write_report(root: Path, relative_path: str = REPORT_RELATIVE, content: str = "# Final report") -> Path:
    path = root / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _seed_final(session: Session, final_report_path: str) -> None:
    from database.queries.analysis import upsert_final_analysis_result

    upsert_final_analysis_result(
        session,
        payload={
            "asset": "XAUUSD",
            "trade_date": DATE,
            "run_id": RUN_ID,
            "snapshot_id": None,
            "analysis_snapshot_db_id": None,
            "final_bias": "bullish",
            "confidence": 0.72,
            "market_state": "risk-on",
            "scenario_summary": "Gold bullish",
            "is_trade_instruction": False,
            "input_snapshot_ids": {},
            "source_refs": [],
            "source_agent_outputs": [],
            "risk_points": [],
            "watchlist": [],
            "invalid_conditions": [],
            "strategy_card": None,
            "run_summaries": {},
            "payload": {"final": "report"},
        },
        paths={
            "final_report_path": final_report_path,
            "strategy_card_json_path": None,
            "strategy_card_md_path": None,
            "run_summary_path": None,
            "final_report_sha256": None,
            "strategy_card_sha256": None,
        },
    )
    session.commit()


def _bind_service(monkeypatch: pytest.MonkeyPatch, root: Path, db_session: Session | None = None) -> None:
    monkeypatch.setattr(service._storage, "_PROJECT_ROOT", root)
    monkeypatch.setattr(service._storage, "_try_db_session", lambda: db_session)


def test_purged_artifact_remains_visible_to_reader_holding_last_pool_connection(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/reports.db", pool_size=1, max_overflow=0, pool_timeout=0.1)
    ReportBase.metadata.create_all(engine)
    with Session(engine) as db:
        artifact = ReportArtifact(
            artifact_id="md", artifact_type="analysis_md", file_path=REPORT_RELATIVE, status="purged"
        )
        db.add(ReportItem(report_id="one", family="final_report_markdown", title="Report", artifacts=[artifact]))
        db.commit()
        db.connection()
        anchors = service._purged_final_report_anchors(db, "XAUUSD")
        assert [row["report_id"] for row in anchors] == ["one"]
    engine.dispose()


def test_exact_db_report_preserves_existing_response_shape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, db_session: Session
) -> None:
    content = "# Exact via DB"
    report_path = _write_report(tmp_path, content=content)
    (report_path.parent / "structured_report.json").write_text('{"summary": "db"}', encoding="utf-8")
    _seed_final(db_session, REPORT_RELATIVE)
    _bind_service(monkeypatch, tmp_path, db_session)

    result = service.get_final_report(DATE, RUN_ID)

    assert result == {
        "asset": "XAUUSD",
        "trade_date": DATE,
        "run_id": RUN_ID,
        "content": content,
        "format": "markdown",
        "path": REPORT_RELATIVE,
        "structured_sections": {"summary": "db"},
    }


@pytest.mark.parametrize("path_kind", ["raw", "parsed", "absolute", "traversal"])
def test_exact_db_report_rejects_paths_outside_canonical_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    path_kind: str,
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    if path_kind == "raw":
        row_path = "storage/raw/XAUUSD/2026-05-14/source/final_report.md"
        _write_report(tmp_path, row_path, "raw content")
    elif path_kind == "parsed":
        row_path = "storage/parsed/XAUUSD/2026-05-14/source/final_report.md"
        _write_report(tmp_path, row_path, "parsed content")
    elif path_kind == "absolute":
        absolute_path = outside / "final_report.md"
        absolute_path.write_text("outside content", encoding="utf-8")
        row_path = str(absolute_path)
    elif path_kind == "traversal":
        row_path = "storage/outputs/final_report/XAUUSD/2026-05-14/../other/final_report.md"
    _seed_final(db_session, row_path)
    _bind_service(monkeypatch, tmp_path, db_session)

    assert service.get_final_report(DATE, RUN_ID) is None


def test_exact_db_report_accepts_registered_output_path_without_canonical_layout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, db_session: Session
) -> None:
    row_path = "storage/outputs/archive/2026-05-14/run-001/final_report.md"
    content = "# Registered historical report"
    _write_report(tmp_path, row_path, content)
    _seed_final(db_session, row_path)
    _bind_service(monkeypatch, tmp_path, db_session)

    result = service.get_final_report(DATE, RUN_ID)

    assert result is not None
    assert result["content"] == content
    assert result["path"] == row_path


def test_exact_db_report_accepts_configured_legacy_storage_alias(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, db_session: Session
) -> None:
    runtime_storage = tmp_path / "runtime-storage"
    runtime_storage.mkdir()
    project_root = tmp_path / "project"
    project_root.mkdir()
    (project_root / "storage").symlink_to(runtime_storage, target_is_directory=True)
    alias_root = tmp_path / "legacy-storage"
    row_path = alias_root / "outputs/archive/2026-05-14/run-001/final_report.md"
    relative_runtime_path = "storage/outputs/archive/2026-05-14/run-001/final_report.md"
    _write_report(project_root, relative_runtime_path, "# Legacy alias report")
    _seed_final(db_session, str(row_path))
    monkeypatch.setenv("FINANCE_AGENT_STORAGE_ROOT", str(runtime_storage))
    monkeypatch.setenv("FINANCE_AGENT_LEGACY_STORAGE_ROOTS", str(alias_root))
    _bind_service(monkeypatch, project_root, db_session)

    result = service.get_final_report(DATE, RUN_ID)

    assert result is not None
    assert result["content"] == "# Legacy alias report"
    assert result["path"] == relative_runtime_path


@pytest.mark.parametrize("escape_kind", ["file", "directory"])
def test_latest_report_rejects_symlink_escape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, escape_kind: str, db_session: Session
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_report = outside / "final_report.md"
    outside_report.write_text("outside content", encoding="utf-8")
    date_dir = tmp_path / "storage/outputs/final_report/XAUUSD/2026-05-14"
    date_dir.mkdir(parents=True)
    if escape_kind == "file":
        run_dir = date_dir / RUN_ID
        run_dir.mkdir()
        (run_dir / "final_report.md").symlink_to(outside_report)
    else:
        (date_dir / RUN_ID).symlink_to(outside, target_is_directory=True)
    _bind_service(monkeypatch, tmp_path, db_session)

    assert service.get_final_report_latest() is None


def test_latest_report_reads_structured_json_only_inside_outputs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, db_session: Session
) -> None:
    report_path = _write_report(tmp_path, content="# Filesystem report")
    outside_json = tmp_path / "outside" / "structured_report.json"
    outside_json.parent.mkdir()
    outside_json.write_text('{"secret": true}', encoding="utf-8")
    structured_path = report_path.parent / "structured_report.json"
    structured_path.symlink_to(outside_json)
    _bind_service(monkeypatch, tmp_path, db_session)

    escaped = service.get_final_report_latest()
    assert escaped is not None
    assert escaped["content"] == "# Filesystem report"
    assert escaped["structured_sections"] is None

    structured_path.unlink()
    structured_path.write_text('{"summary": "inside"}', encoding="utf-8")
    safe = service.get_final_report_latest()
    assert safe is not None
    assert safe["structured_sections"] == {"summary": "inside"}


def test_legal_runtime_storage_symlink_remains_readable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, db_session: Session
) -> None:
    runtime_storage = tmp_path / "runtime-storage"
    runtime_storage.mkdir()
    project_root = tmp_path / "project"
    project_root.mkdir()
    (project_root / "storage").symlink_to(runtime_storage, target_is_directory=True)
    _write_report(project_root, content="# Runtime report")
    monkeypatch.setenv("FINANCE_AGENT_STORAGE_ROOT", str(runtime_storage))
    _bind_service(monkeypatch, project_root, db_session)

    result = service.get_final_report_latest()

    assert result is not None
    assert result["content"] == "# Runtime report"
    assert result["path"] == REPORT_RELATIVE


@pytest.mark.parametrize("bad_date", ["../2026-05-14", "/tmp/2026-05-14"])
def test_exact_report_rejects_path_components_before_db_lookup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad_date: str
) -> None:
    _write_report(tmp_path)
    _bind_service(monkeypatch, tmp_path)

    assert service.get_final_report(bad_date, RUN_ID) is None


@pytest.mark.parametrize("layout", ["outputs", "final_report"])
def test_outputs_boundary_rejects_external_symlink_layout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, layout: str, db_session: Session
) -> None:
    outside = tmp_path / "outside"
    _write_report(outside, content="# Escaped report")
    project_root = tmp_path / "project"
    (project_root / "storage").mkdir(parents=True)
    if layout == "outputs":
        (project_root / "storage" / "outputs").symlink_to(
            outside / "storage" / "outputs", target_is_directory=True
        )
    else:
        outputs = project_root / "storage" / "outputs"
        outputs.mkdir()
        (outputs / "final_report").symlink_to(
            outside / "storage" / "outputs" / "final_report", target_is_directory=True
        )
    _bind_service(monkeypatch, project_root, db_session)

    assert service.get_final_report_latest() is None


@pytest.mark.parametrize("link_kind", ["final_report", "asset"])
def test_latest_report_rejects_external_regular_file_directory_links(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, link_kind: str, db_session: Session
) -> None:
    outside_file = tmp_path / "outside-report-file"
    outside_file.write_text("not a directory", encoding="utf-8")
    outputs = tmp_path / "storage/outputs"
    outputs.mkdir(parents=True)
    if link_kind == "final_report":
        (outputs / "final_report").symlink_to(outside_file)
    else:
        final_report = outputs / "final_report"
        final_report.mkdir()
        (final_report / "XAUUSD").symlink_to(outside_file)
    _bind_service(monkeypatch, tmp_path, db_session)

    assert service.get_final_report_latest() is None


def test_report_body_uses_configured_root_and_rejects_raw_or_escaped_files(tmp_path, monkeypatch):
    from apps.api.schemas.common import ArtifactType
    from apps.api.services.report_reading.artifacts import _artifact_schema, _build_artifact_payload, _load_structured_payload

    project, archive, legacy = (tmp_path / name for name in ("project", "archive", "legacy"))
    monkeypatch.setattr(service._storage, "_PROJECT_ROOT", project)
    monkeypatch.setenv("FINANCE_AGENT_STORAGE_ROOT", str(archive))
    monkeypatch.setenv("FINANCE_AGENT_LEGACY_STORAGE_ROOTS", str(legacy))
    relative = Path("outputs/macro/report.md")
    target = archive / relative
    target.parent.mkdir(parents=True)
    target.write_text("# warehouse report")
    raw = archive / "raw" / "private.md"
    raw.parent.mkdir()
    raw.write_text("private")
    escaped = target.with_name("link.md")
    escaped.symlink_to(raw)
    for path in (target, legacy / relative, Path("storage") / relative, escaped, raw, project / relative):
        artifact = _artifact_schema(artifact_id="doc", artifact_type=ArtifactType.analysis_md,
                                    file_path=str(path), generated_at=None)
        body = _build_artifact_payload(artifact, report_id="report")
        if path in (target, legacy / relative, Path("storage") / relative):
            assert artifact.file_path == "storage/outputs/macro/report.md"
            assert body["content"] == "# warehouse report"
        else:
            assert body is None
    private_json = raw.with_suffix(".json")
    private_json.write_text('{"private": true}')
    structured = _artifact_schema(artifact_id="metadata", artifact_type=ArtifactType.structured_json,
                                  file_path=str(private_json), generated_at=None)
    assert _load_structured_payload([structured]) is None


def test_named_evidence_survives_reordered_attachments_and_rejects_changed_bytes(tmp_path, monkeypatch):
    from hashlib import sha256

    from apps.api.schemas.common import ArtifactType
    from apps.api.services.report_reading.artifacts import _artifact_schema, _load_structured_payload, _structured_artifact

    monkeypatch.setenv("FINANCE_AGENT_STORAGE_ROOT", str(tmp_path))
    output = tmp_path / "outputs"
    output.mkdir()

    def register(filename, raw):
        path = output / filename
        path.write_bytes(raw)
        return _artifact_schema(artifact_id=filename, report_id="edition", artifact_type=ArtifactType.structured_json,
                                file_path=str(path), generated_at=None, sha256=sha256(raw).hexdigest())

    analysis = register("options_analysis.json", b'{"bulletin":237}')
    checks = register("validation_237.json", b'{"other":true}')
    for artifacts in ([checks, analysis], [analysis, checks]):
        assert _structured_artifact(artifacts, evidence=True) is analysis
        assert _load_structured_payload(artifacts) == {"bulletin": 237}
    (output / "options_analysis.json").write_bytes(b'{"bulletin":238}')
    assert _load_structured_payload([analysis, checks]) is None
    assert _structured_artifact([checks], evidence=True) is None
    assert _structured_artifact([analysis, analysis], evidence=True) is None
    assert _structured_artifact([checks, register("extra.json", b"{}")], evidence=True) is None
    inputs = register("macro_snapshot.json", b'{"inputs":42}')
    conclusion = register("macro_conclusion.json", b'{"summary":"original"}')
    assert _load_structured_payload([inputs, conclusion]) == {"summary": "original"}


@pytest.mark.parametrize(("bound_id", "status", "can_analyze", "show"), [
    ("same", "available", True, True),
    ("other", "available", True, False),
    ("same", "unavailable", True, False),
    ("same", "available", False, False),
])
def test_article_only_links_an_available_bound_cme_input(bound_id, status, can_analyze, show):
    from apps.api.schemas.report import ReportDetail
    from apps.api.services.report_reading.detail import _article_payload

    detail = ReportDetail.model_construct(family="gold_macro_daily_markdown", input_snapshot_ids=["same"],
        structured_payload={"analysis_input": {
            "input_snapshot_ids": {"options": bound_id},
            "input_validation": {"can_analyze": can_analyze, "domains": {"options": {"status": status}}},
            "options": {"status": "available", "data": {"snapshot_id": "same", "large": "not for article"}},
        }})
    assert _article_payload(detail) == ({"cme_input_snapshot_id": "same"} if show else {})


def test_options_article_retains_edition_and_leaves_full_chain_for_frozen_reader():
    from apps.api.schemas.report import ReportDetail
    from apps.api.services.report_reading.detail import _article_payload

    identity = {"schema_version": "cme_main_analysis.v1", "trade_date": "2026-12-09", "snapshot_id": "same",
                "run_id": "run", "data_source": {"product": "OG", "status": "FINAL"}}
    detail = ReportDetail.model_construct(family="cme_options_research_markdown",
        structured_payload={**identity, "cme_main_analysis": {"bulletin": "237"}})
    assert _article_payload(detail) == identity
    assert detail.structured_payload["cme_main_analysis"] == {"bulletin": "237"}
