"""Real PostgreSQL documents must prove business identity at the HTTP boundary."""

from hashlib import sha256
from contextlib import nullcontext
import json
from pathlib import Path

from fastapi.testclient import TestClient
from fastapi import FastAPI
import pytest
from sqlalchemy import event, select
from sqlalchemy.orm import Session

from apps.api.main import app
from database.models.cme_serving import CmeServingDocument
from database.models.engine import get_db
from database.queries.cme_readmodel import read_cme_published_document
from database.queries.cme_serving import DOCUMENT_TEMPLATE_VERSION, put_serving_document
from tests.database.test_cme_readmodel import TRADE, documents_for, identity_body, pg as pg_fixture, publish
from tests.database.test_cme_document_identity_phase import phase_publication as phase_fixture

pg = pg_fixture
phase_publication = phase_fixture


@pytest.mark.parametrize("kind", ["snapshot", "decision"])
@pytest.mark.parametrize("header,body_phase,missing,code", [
    ("FINAL", "FINAL", False, 200),
    ("PRELIMINARY", "PRELIM", False, 200),
    ("PRELIMINARY", "FINAL", False, 409),
    ("FINAL", "PRELIM", False, 409),
    ("FINAL", "UNKNOWN", False, 409),
    ("FINAL", "PRELIM_assumed", False, 409),
    ("FINAL", None, True, 409),
])
def test_phase_checked_reader_reaches_http_without_repair(
    phase_publication, monkeypatch, kind, header, body_phase, missing, code,
):
    from apps.api.routes.options_routes import router
    from apps.api.services import options_service

    session, structure, document, reads = phase_publication(
        kind=kind, header_phase=header, body_phase=body_phase, missing_phase=missing)
    original = vars(document).copy()
    # The real router/service/reader run; only ledger SELECTs and session
    # ownership are replaced. This is not a PostgreSQL integration test.
    monkeypatch.setattr(options_service, "_committed_reader", lambda _: nullcontext(session))
    local_app = FastAPI()
    local_app.include_router(router)
    local_app.dependency_overrides[get_db] = lambda: session

    def forbidden(*_args, **_kwargs):
        raise AssertionError("HTTP phase validation must not calculate or read files")

    monkeypatch.setattr("apps.analysis.options.decision.build_options_decision", forbidden)
    monkeypatch.setattr("apps.analysis.options.snapshot.build_options_snapshot", forbidden)
    monkeypatch.setattr("apps.worker.pipelines.cme_persistence.generate_cme_serving_documents", forbidden)
    with TestClient(local_app) as client, monkeypatch.context() as files:
        files.setattr(Path, "read_text", forbidden)
        files.setattr(Path, "read_bytes", forbidden)
        response = client.get(f"/api/options/{kind}?date={TRADE.isoformat()}&lookback_days=5")
    assert response.status_code == code, response.text
    if code == 409:
        assert response.json()["detail"]["reason"] == "document_identity_mismatch"
    else:
        expected = json.loads(document.body_text)
        if kind == "snapshot":
            # The read projection binds quality to the verified structure result.
            expected.update(quality_snapshot_id=structure.id, active_expiries=[], expiry_selection={
                "selected_expiries": [], "all_expiry_count": 0, "hidden_expiry_count": 0,
                "policy": "nearest_two_plus_10pct_oi_share_cap_3",
            })
        assert response.json() == expected
    assert len(reads) == 1
    assert vars(document) == original


@pytest.mark.parametrize("case", [
    "snapshot_wrong_date", "snapshot_missing_id", "snapshot_wrong_phase",
    "decision_wrong_parent", "decision_wrong_lookback", "decision_wrong_phase",
])
def test_valid_hash_with_wrong_or_missing_identity_is_409_without_v1_fallback(pg, monkeypatch, case):
    engine, _ = pg
    structure, variants, _sources, _events = publish(engine, documents=False)
    decision = variants[4]
    kind = "snapshot" if case.startswith("snapshot") else "decision"
    result = structure if kind == "snapshot" else decision
    body = identity_body(kind, structure, decision)
    if case == "snapshot_wrong_date":
        body["trade_date"] = "2000-01-01"
    elif case == "snapshot_missing_id":
        del body["snapshot_id"]
    elif case == "snapshot_wrong_phase":
        body["data_source"]["status"] = "PRELIM"
    elif case == "decision_wrong_phase":
        body["data_quality"]["cme_status"] = "PRELIM"
    elif case == "decision_wrong_parent":
        body["meta"]["structure_result_id"] = "another-structure"
    else:
        body["meta"]["lookback_days"] = 6
    encoded = json.dumps(body)
    assert DOCUMENT_TEMPLATE_VERSION != "cme-serving.v1"
    with Session(engine) as db, db.begin():
        # A fully valid immutable v1 bundle exists. A bad v2 must never select
        # that older body or silently repair itself from typed business values.
        documents_for(db, structure, variants, template_version="cme-serving.v1")
        bad = put_serving_document(db, result_id=result.id, kind=kind, body_text=encoded)
        bad_id = bad.id
        assert bad.content_sha256 == sha256(encoded.encode()).hexdigest()
        other_kind = "decision" if kind == "snapshot" else "snapshot"
        other = decision if other_kind == "decision" else structure
        put_serving_document(db, result_id=other.id, kind=other_kind,
            body_text=json.dumps(identity_body(other_kind, structure, decision)))

    with Session(engine) as caller:
        def get_test_db():
            yield caller

        def forbidden(*_args, **_kwargs):
            raise AssertionError("HTTP identity rejection must not calculate or read files")

        # Import before patching snapshot_to_dict: a lazy module import must
        # not retain a forbidden alias after monkeypatch restores the source.
        from apps.analysis.options import persistence
        from apps.worker.pipelines import cme_persistence
        monkeypatch.setattr(persistence, "get_structure_result", forbidden)
        monkeypatch.setattr(persistence, "get_decision_result", forbidden)
        monkeypatch.setattr(cme_persistence, "generate_cme_serving_documents", forbidden)
        for path in (
            "apps.analysis.options.decision.build_options_decision",
            "apps.analysis.options.snapshot.build_options_snapshot",
            "apps.analysis.options.snapshot.snapshot_to_dict",
            "apps.renderer.html.options_visual.render_options_visual_html",
            "database.queries.warehouse_cme.get_cme_option_rows",
        ):
            monkeypatch.setattr(path, forbidden)
        statements = []

        def capture(_conn, _cursor, sql, _parameters, _context, _many):
            statements.append(sql)

        previous = app.dependency_overrides.get(get_db)
        app.dependency_overrides[get_db] = get_test_db
        event.listen(engine, "before_cursor_execute", capture)
        try:
            with TestClient(app) as client, monkeypatch.context() as files:
                files.setattr(Path, "read_text", forbidden)
                files.setattr(Path, "read_bytes", forbidden)
                suffix = f"?date={TRADE.isoformat()}&lookback_days=5"
                response = client.get(f"/api/options/{kind}{suffix}")
                assert response.status_code == 409, response.text
                assert response.json()["detail"]["reason"] == "document_identity_mismatch"
                valid = client.get(f"/api/options/{other_kind}{suffix}")
                assert valid.status_code == 200, valid.text
                if other_kind == "snapshot":
                    assert valid.json()["trade_date"] == TRADE.isoformat()
                    assert valid.json()["snapshot_id"] == structure.id
                    assert valid.json()["quality_snapshot_id"] == structure.id
                else:
                    assert valid.json()["meta"]["current_trade_date"] == TRADE.isoformat()
                    assert valid.json()["meta"]["input_snapshot_ids"] == [structure.id]
                view = read_cme_published_document(caller, kind=kind, trade_date=TRADE, lookback_days=5)
                assert (view.status, view.reason, view.trade_date, view.result_id, view.structure_result_id) == (
                    "blocked", "document_identity_mismatch", TRADE, result.id, structure.id,
                )
                assert view.content is None
            assert statements and all(sql.lstrip().upper().startswith("SELECT") for sql in statements)
            assert not any("dwh_fact_cme_option" in sql.lower() for sql in statements)
        finally:
            event.remove(engine, "before_cursor_execute", capture)
            if previous is None:
                app.dependency_overrides.pop(get_db, None)
            else:
                app.dependency_overrides[get_db] = previous
        documents = list(caller.scalars(select(CmeServingDocument)))
        assert len(documents) == 26
        assert sum(doc.template_version == "cme-serving.v1" for doc in documents) == 24
        assert next(doc for doc in documents if doc.id == bad_id).body_text == encoded


@pytest.mark.parametrize("coverage", ["proxy_only", "partial_month", "false_zero_flip", "complete", "missing_snapshot"])
def test_historical_http_reports_require_their_frozen_snapshot_coverage(pg, monkeypatch, tmp_path, coverage):
    from apps.api.routes.options_routes import router

    engine, _ = pg
    structure, _, _, _ = publish(engine, documents=False)
    flip, net = 4026.6, 4_975_086.61
    markdown = f"# CME 黄金期权\n\nSelected Expiry Window Proxy Gamma Flip: **{flip}**\n"
    html = f"<main><strong>OI-Signed GEX Proxy</strong><span>{net:+,.2f}</span></main>"
    black76 = 0 if coverage == "proxy_only" else 1
    proxies = int(coverage in {"proxy_only", "partial_month"})
    snapshot = {
        **identity_body("snapshot", structure, None),
        "gex": {
            "by_expiry": {
                "JUN27": {"summary": {"net_gex": net - black76}},
                "AUG27": {"summary": {"net_gex": black76}},
            },
            "netgex_aggregate": {
                "net_gex": net, "gamma_zero": {"price": flip, "method": "linear_interpolation"},
                "price_grid": [4000, 4050], "net_gex_values": [-1, 1],
            },
        },
        "audit": {"data_audit": {
            "black76_rows_by_expiry": {"JUN27": 2, "AUG27": black76},
            "proxy_rows_by_expiry": {"JUN27": 0, "AUG27": proxies},
        }},
        "data_quality": {"warnings": ["grid_skipped_rows_without_iv"] if proxies else []},
    }
    if coverage == "false_zero_flip":
        snapshot["gex"]["by_expiry"]["JUN27"]["summary"]["net_gex"] = -black76
        snapshot["gex"]["netgex_aggregate"].update(net_gex=0, net_gex_values=[0, 0])
    frozen = {"markdown": markdown, "html": html}
    if coverage != "missing_snapshot":
        frozen["snapshot"] = json.dumps(snapshot)
    with Session(engine) as db, db.begin():
        for kind, body in frozen.items():
            put_serving_document(db, result_id=structure.id, kind=kind, body_text=body)
            (tmp_path / kind).write_bytes(body.encode())

    def forbidden(*_args, **_kwargs):
        raise AssertionError("HTTP must use prepared bodies and perform no calculation or file IO")

    for path in (
        "apps.analysis.options.snapshot.build_options_snapshot",
        "apps.analysis.options.report.render_options_report_markdown",
        "apps.analysis.options.visual_report.build_options_visual_report_vm",
        "apps.renderer.html.options_visual.render_options_visual_html",
    ):
        monkeypatch.setattr(path, forbidden)

    def dependency():
        with Session(engine) as caller:
            yield caller

    local_app = FastAPI()
    local_app.include_router(router)
    local_app.dependency_overrides[get_db] = dependency
    date_query = f"?date={TRADE.isoformat()}"
    with TestClient(local_app) as client, monkeypatch.context() as files:
        for action in ("read_text", "read_bytes", "write_text", "write_bytes"):
            files.setattr(Path, action, forbidden)
        if coverage != "missing_snapshot":
            response = client.get(f"/api/options/snapshot{date_query}")
            assert response.status_code == 200, response.text
            gex = response.json()["gex"]
            aggregate = gex["netgex_aggregate"]
            if coverage == "complete":
                assert aggregate["net_gex"] == net and aggregate["gamma_zero"]["price"] == flip
            elif coverage == "false_zero_flip":
                assert aggregate["net_gex"] == 0 and aggregate["net_gex_direction"] == "neutral"
                assert aggregate["gamma_zero"]["price"] is None
            else:
                assert gex["by_expiry"]["AUG27"]["summary"]["net_gex"] is None
                assert aggregate["net_gex"] is aggregate["gamma_zero"]["price"] is None
                assert aggregate["price_grid"] == aggregate["net_gex_values"] == []
        for path, kind, query in (
            ("report", "markdown", date_query), ("visual-report", "html", f"{date_query}&run_id=run-current"),
        ):
            response = client.get(f"/api/options/{path}{query}")
            if coverage == "complete":
                assert response.status_code == 200 and response.json()["content"] == frozen[kind]
            else:
                reason = "page_bundle_unpaired" if coverage == "missing_snapshot" else "selected_expiry_gex_unavailable"
                assert response.status_code == 409 and response.json()["detail"]["reason"] == reason
                assert str(flip) not in response.text and f"{net:+,.2f}" not in response.text

    with Session(engine) as db:
        stored = {row.kind: row.body_text for row in db.scalars(select(CmeServingDocument))}
    assert stored == frozen
    for kind, body in frozen.items():
        assert (tmp_path / kind).read_bytes() == body.encode()
