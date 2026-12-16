"""Background-only bridge from computed macro features to published DB views."""
from datetime import UTC, date, datetime, time
from copy import deepcopy
import hashlib
import json
import logging
from uuid import UUID

from database.models.task import TaskRun
from database.queries.macro_results import persist_macro_result

RULE_VERSION = "macro_snapshot.v1+inflation_momentum.v4+growth.v1+legacy_conclusion.v1"
logger = logging.getLogger(__name__)
_SERVING_SOURCE_REF_FIELDS = {
    "source", "source_key", "symbol", "series_id", "source_url", "reference", "raw_path",
    "raw_sha256", "sha256", "raw_artifact_id", "parsed_artifact_id", "retrieved_at",
    "provider_bar_time", "provider_observation_time", "quality_status", "status", "reason",
    "previous_close", "reported_daily_change", "comparison", "previous_close_status",
    "previous_close_field", "previous_observation_date", "previous_observation_status",
    "previous_observation_reason",
}


def task_context(session, run_id):
    if session is None or run_id is None:
        return None
    try:
        identity = UUID(str(run_id))
    except ValueError:
        return None  # Legacy/manual artifact rendering is not publication.
    run = session.get(TaskRun, identity)
    if run is None:
        return None
    if run.started_at is None or not run.trade_date:
        # Historical/manual artifact callers did not always create a dated,
        # started task. They remain renderable but cannot publish authority.
        return None
    started = run.started_at
    if started.tzinfo is None:
        if session.get_bind().dialect.name == "postgresql":
            # Legacy PostgreSQL stores this column without time zone, in the
            # database's session zone. Restore its instant before assigning the publication identity.
            from sqlalchemy import DateTime, cast, select
            started = session.scalar(select(cast(TaskRun.started_at, DateTime(timezone=True))).where(TaskRun.id == identity))
        else:
            started = started.replace(tzinfo=UTC)  # SQLite stores UTC.
    return dict(run_id=str(identity), requested_at=started.astimezone(UTC), trade_date=date.fromisoformat(run.trade_date))


def publish_macro_state(session, state, run_id, *, status, reason=None):
    from database.queries.macro_serving import persist_macro_publication
    context = task_context(session, run_id)
    if context is None:
        return None
    cutoff = state.typed_analysis_cutoff or state.run_time or context["requested_at"]
    return persist_macro_publication(
        session, channel="market", asset="XAUUSD", **context,
        analysis_cutoff=cutoff, status=status, result_id=state.typed_result_id,
        feature_snapshot_id=state.typed_feature_snapshot_id, reason=reason,
    )


def macro_facts_published(session, run_id):
    from database.queries.macro_serving import MacroServingError, read_macro_publication
    context = task_context(session, run_id)
    if context is None:
        return False
    try:
        publication = read_macro_publication(
            session, channel="market", asset="XAUUSD", run_id=context["run_id"],
            trade_date=context["trade_date"],
        )
        return publication is not None and publication.status == "ready"
    except MacroServingError:
        return False


def persist_computed_macro(session, state, run_id):
    """Save exact computed output and refs; never collect or reconstruct lineage."""
    from apps.features.macro.liquidity_projection import build_liquidity_projection
    from database.queries.macro_results import load_macro_result
    from database.queries.macro_serving import persist_liquidity_view, persist_macro_document
    context = task_context(session, run_id)
    if context is None:
        return None
    if state.warehouse_status != "loaded" or context["trade_date"].isoformat() != state.as_of:
        publish_macro_state(session, state, run_id, status="unavailable", reason="macro_inputs_not_bound")
        return None
    cutoff = state.run_time or datetime.combine(date.fromisoformat(state.as_of), time.max, tzinfo=UTC)
    payload = state.snapshot_dict
    inputs = list(state.input_bindings)
    # The old conclusion uses precisely these indicator inputs. Its result is
    # retained only as legacy audit; it never grants current Gold authority.
    indicators = {(item["macro_fact_id"], item["version_sha256"])
                  for item in inputs if item["output_kind"] == "indicator"}
    inputs.extend(dict(output_kind="conclusion", output_key="legacy", role="component",
                       ordinal=index, macro_fact_id=identity, version_sha256=version)
                  for index, (identity, version) in enumerate(sorted(indicators)))
    selected = {(item["macro_fact_id"], item["version_sha256"]) for item in inputs}
    known = []
    for point in state.warehouse_points:
        if (point.get("warehouse_fact_id"), point.get("version_sha256")) not in selected:
            continue
        raw = point.get("retrieved_at")
        if raw:
            instant = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if instant.tzinfo is None:
                raise ValueError("macro input known time must be timezone-aware")
            known.append(instant.astimezone(UTC))
    missing = payload.get("unavailable_symbols") or []
    status = "partial" if missing else "ready"
    feature_id = f"feature:macro:macro_snapshot:{state.as_of}:{context['run_id']}"
    now = datetime.now(UTC)
    result = persist_macro_result(
        session,
        header=dict(asset="XAUUSD", trade_date=date.fromisoformat(state.as_of),
                    analysis_cutoff=cutoff, schema_version="macro_result.v1",
                    rule_version=RULE_VERSION, status=status,
                    quality_status="unknown" if missing or not inputs else "pass",
                    quality_reason="partial_source_coverage" if missing else None,
                    input_known_at=max(known) if known else cutoff,
                    computed_at=now, persisted_at=now, publishable=False),
        indicators=payload.get("indicators") or {}, inputs=inputs,
        inflation=payload.get("inflation"), growth=payload.get("growth"),
        conclusion=state.conclusion_dict,
        compatibility={key: payload[key] for key in ("employment", "official_etf", "cot_reports") if key in payload},
        aliases=[dict(kind="run", value=context["run_id"]), dict(kind="feature", value=feature_id)],
    )
    for kind, body in (("snapshot", payload), ("conclusion", state.conclusion_dict)):
        document = {**body, "result_id": result.result_id}
        if kind == "snapshot":
            document.pop("macro_feature_snapshot_id", None)
            document.update(macro_result_id=result.result_id)
            # Source references identify evidence. Release bodies and numeric
            # collector metadata remain in the frozen feature/raw artifacts,
            # not in the serving document's untyped reference fields.
            document["source_refs"] = {
                symbol: {key: value for key, value in ref.items() if key in _SERVING_SOURCE_REF_FIELDS}
                for symbol, ref in body["source_refs"].items()
            }
        persist_macro_document(session, result_id=result.result_id, document_kind=kind,
                               body=document, content_type="application/json",
                               template_version="macro_document.v1", generated_at=now)
    typed = load_macro_result(session, result.result_id)
    if typed is None:
        raise RuntimeError("typed macro result disappeared before liquidity view persistence")
    persist_liquidity_view(
        session,
        result_id=result.result_id,
        view=build_liquidity_projection(typed),
        generated_at=now,
    )
    if state.research_enabled:
        from apps.worker.flow_persistence import persist_flow_results
        state.flow_result_ids = {}
        try:
            # Flow is optional. Its reads and attempt writes must also be
            # isolated, beyond the per-result savepoints in the flow bridge.
            with session.begin_nested():
                flow_ids = persist_flow_results(
                    session, snapshot=payload, input_bindings=state.flow_input_bindings,
                    run_id=context["run_id"], parent_macro_result_id=result.result_id,
                    publication_channel="market", computed_at=now,
                )
            state.flow_result_ids = flow_ids
        except Exception:
            logger.warning("Optional market flow persistence failed", exc_info=True)
    state.typed_result_id = result.result_id
    state.typed_feature_snapshot_id = feature_id
    state.typed_analysis_cutoff = cutoff
    state.snapshot_dict.update(macro_result_id=result.result_id, macro_feature_snapshot_id=feature_id)
    publish_macro_state(session, state, run_id, status="ready" if inputs else "unavailable",
                        reason=None if inputs else "input_identity_unproven")
    return result


def persist_macro_reports(session, state, run_id):
    from database.queries.macro_serving import persist_macro_document
    context = task_context(session, run_id)
    if context is None:
        return
    if state.typed_result_id is None:
        persist_computed_macro(session, state, run_id)
    if state.typed_result_id is None:
        return
    now = datetime.now(UTC)
    for kind, body in (("snapshot_report", state.report_md), ("full_report", state.full_report_md)):
        if body is not None:
            version = "macro_research.v2" if kind == "full_report" else "legacy_macro_report.v1"
            audit_body = body if kind == "full_report" else "> 旧版宏观规则审计记录；不作为当前黄金研究或交易资格依据。\n\n" + body
            persist_macro_document(session, result_id=state.typed_result_id, document_kind=kind,
                                   body=audit_body, content_type="text/markdown",
                                   template_version=f"{version}:{context['run_id']}", generated_at=now)


def publish_macro_research(session, snapshot, report_id):
    """Bind verified frozen research to its own macro result at registry publication."""
    from database.queries.macro_results import bind_macro_result_alias
    from database.queries.macro_serving import read_macro_document, persist_macro_publication
    result_id = (snapshot.get("input_snapshot_ids") or {}).get("macro_result")
    if not result_id:
        return None  # Legacy history is not silently backfilled or date-matched.
    context = task_context(session, snapshot["run_id"])
    if context is None or context["trade_date"].isoformat() != snapshot["trade_date"]:
        raise ValueError("research macro task identity mismatch")
    from database.models.analysis import AnalysisSnapshot
    from sqlalchemy import select
    frozen_row = session.scalar(select(AnalysisSnapshot).where(
        AnalysisSnapshot.snapshot_id == snapshot["snapshot_id"],
        AnalysisSnapshot.run_id == snapshot["run_id"],
        AnalysisSnapshot.asset == snapshot.get("asset", "XAUUSD"),
        AnalysisSnapshot.trade_date == context["trade_date"],
    ))
    if (frozen_row is None or frozen_row.status != "success"
            or frozen_row.macro != snapshot.get("macro")
            or (frozen_row.input_snapshot_ids or {}).get("macro_result") != result_id
            or hashlib.sha256(json.dumps(frozen_row.payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
            != frozen_row.payload_sha256):
        raise ValueError("research macro parent is not a verified persisted snapshot")
    document = read_macro_document(session, result_id=result_id, document_kind="snapshot")
    expected = deepcopy(document.body) if document is not None else None
    if expected is not None:
        expected.pop("result_id", None)
    section = snapshot.get("macro") or {}
    frozen = deepcopy(section["data"]) if isinstance(section.get("data"), dict) else None
    if expected is not None and snapshot.get("input_validation"):
        from apps.features.research.daily import build_daily_research_features
        from apps.analysis.snapshots.input_validation import prepare_analysis_inputs
        source_snapshot = deepcopy(snapshot)
        source_snapshot.pop("input_validation")
        source_snapshot["macro"]["data"] = expected
        source_snapshot["daily_research"] = build_daily_research_features(source_snapshot)
        expected = prepare_analysis_inputs(source_snapshot)["macro"]["data"]
    for facts in (frozen, expected):
        if facts is None:
            continue
        facts.pop("macro_feature_snapshot_id", None)
        # FedWatch has its own typed result; the macro source contract below
        # is the same projection used by persist_computed_macro.
        facts.pop("fedwatch", None)
        facts["source_refs"] = {
            symbol: {key: value for key, value in ref.items() if key in _SERVING_SOURCE_REF_FIELDS}
            for symbol, ref in facts["source_refs"].items()
        }
        for indicator in facts["indicators"].values():
            if "source_refs" in indicator:
                indicator["source_refs"] = [
                    {key: value for key, value in ref.items() if key in _SERVING_SOURCE_REF_FIELDS}
                    for ref in indicator["source_refs"]
                ]
    if section.get("status") != "available" or frozen != expected:
        raise ValueError("research macro frozen facts mismatch")
    # Check the run alias before accepting a research alias on the result.
    from database.models.macro_results import MacroResultAlias, MacroResult
    alias = session.scalar(select(MacroResultAlias).where(
        MacroResultAlias.alias_kind == "run", MacroResultAlias.alias_value == snapshot["run_id"],
    ))
    if alias is None or alias.result_id != result_id:
        raise ValueError("research macro result belongs to another run")
    for value in (snapshot["snapshot_id"], report_id):
        bind_macro_result_alias(session, result_id, kind="research", value=value)
    result = session.get(MacroResult, result_id)
    publication = persist_macro_publication(
        session, channel="research", asset=snapshot.get("asset", "XAUUSD"), **context,
        analysis_cutoff=result.analysis_cutoff, status="ready", result_id=result_id,
        feature_snapshot_id=(snapshot.get("input_snapshot_ids") or {}).get("macro_feature"),
        research_snapshot_id=snapshot["snapshot_id"], research_report_id=report_id,
    )
    from apps.worker.flow_persistence import persist_research_flow_results
    try:
        # Include the first market-attempt SELECT: PostgreSQL SQL errors
        # otherwise invalidate the caller's entire publication transaction.
        with session.begin_nested():
            persist_research_flow_results(
                session, parent_macro_result_id=result_id,
                research_snapshot_id=snapshot["snapshot_id"], run_id=context["run_id"],
                computed_at=datetime.now(UTC),
            )
    except Exception:
        logger.warning("Optional research flow persistence failed", exc_info=True)
    return publication
