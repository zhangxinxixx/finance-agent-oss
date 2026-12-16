"""Materialize immutable CME observation versions inside the ingest transaction."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, datetime
from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy import inspect, select

from apps.data_layer.warehouse_etl import WarehouseError
from apps.features.options.black76 import sort_expiry_codes
from database.models.cme_observations import (
    CME_OBSERVATION_TABLES,
    CmeObservationDocument,
    CmeObservationOpenInterest,
    CmeObservationVersion,
)
from database.queries.cme_evidence import selection_fingerprint
from database.queries.warehouse_cme import build_cme_selected_lineage

SCHEMA_VERSION = "cme_options_observation.v1"
DOCUMENT_TEMPLATE_VERSION = "cme_options_observation.v1"
DOCUMENT_CONTENT_TYPE = "application/json"


def _iso(value):
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("aware observation timestamp required")
        return value.astimezone(UTC).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def _aware(value):
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=_iso).encode()).hexdigest()


def _json_text(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=_iso)


def _insert(session, model, values, conflict_columns):
    dialect = session.get_bind().dialect.name
    if dialect == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    elif dialect == "sqlite":
        from sqlalchemy.dialects.sqlite import insert
    else:
        raise WarehouseError("DWH_CME_OBSERVATION_DIALECT_UNSUPPORTED")
    session.execute(insert(model).values(**values).on_conflict_do_nothing(index_elements=conflict_columns))


def _check_schema(session):
    names = set(inspect(session.connection()).get_table_names())
    if any(table.name not in names for table in CME_OBSERVATION_TABLES):
        raise WarehouseError("DWH_CME_OBSERVATION_SCHEMA_MISSING")


def _groups(facts):
    grouped: dict[tuple[str, str], list[int | None]] = {}
    for fact in facts:
        grouped.setdefault((fact.expiry, fact.option_type), []).append(fact.open_interest)
    expiry_order = {expiry: index for index, expiry in enumerate(sort_expiry_codes({key[0] for key in grouped}))}
    return [
        dict(
            expiry=expiry,
            side=side,
            expiry_ordinal=expiry_order[expiry],
            contract_count=len(values),
            missing_open_interest_count=sum(value is None for value in values),
            open_interest=sum(values) if all(value is not None for value in values) else None,
        )
        for (expiry, side), values in sorted(grouped.items(), key=lambda item: (expiry_order[item[0][0]], item[0][1]))
    ]


def _selected_lineage(facts):
    """Use the public lineage helper over this already-frozen fact set."""
    rows = [SimpleNamespace(
        raw_file_id=fact.source_raw_id,
        raw_sha256=fact.raw_sha256,
        source_url=fact.source_url,
        raw_path=fact.raw_path,
        report_date=fact.report_date.isoformat(),
        trade_date=fact.trade_date.isoformat(),
        version_type=fact.version_type,
        retrieved_at=_aware(fact.retrieved_at),
        batch_id=fact.batch_id,
        warehouse_fact_id=fact.id,
        source_record_id=fact.source_record_id,
        version_sha256=fact.version_sha256,
    ) for fact in facts]
    return build_cme_selected_lineage(rows)


def _document_payload(*, version, items, facts):
    lineage = _selected_lineage(facts)
    expiries = list(dict.fromkeys(item.expiry for item in items))
    observed = [dict(
        expiry=item.expiry,
        side=item.side,
        contracts=item.contract_count,
        open_interest=item.open_interest,
    ) for item in sorted(items, key=lambda item: (item.expiry, item.side))]
    trace = [{
        "name": "CME 官方公告",
        "trade_date": version.trade_date.isoformat(),
        "snapshot_id": version.snapshot_id,
        "source_ref": ref.get("source_url")
        or f"database://dwh_fact_cme_option/{version.trade_date.isoformat()}",
        "file": ref.get("source_url"),
        "status": version.source_phase,
        "sha256": ref["sha256"],
        "latest_raw_time": ref["retrieved_at"],
        "source_kind": "dwd_typed_fact",
    } for ref in lineage["source_refs"]]
    return {
        "schema_version": SCHEMA_VERSION,
        "version": SCHEMA_VERSION,
        "trade_date": version.trade_date.isoformat(),
        "generated_at": _iso(version.retrieved_at),
        "available_at": _iso(version.available_at),
        "persisted_at": _iso(version.persisted_at),
        "snapshot_id": version.snapshot_id,
        "run_id": None,
        "observation_only": True,
        "observed_open_interest": observed,
        "data_source": {
            "product": version.product_code,
            "status": "PRELIM" if version.source_phase == "PRELIMINARY" else version.source_phase,
            "version_type": version.source_phase,
            "report_date": version.report_date.isoformat(),
            "expiries": expiries,
            "row_count": version.row_count,
            "source_url": next(iter(lineage["source_urls"]), None),
            "input_snapshot_ids": [version.snapshot_id],
        },
        "selected_source_refs": lineage["source_refs"],
        "source_trace": trace,
        "has_data": True,
        "analysis": None,
        "parameters": {},
        "intent": {
            "type": "", "confidence": None, "score": None,
            "evidence": ["当前公告对应的研究尚未生成。"],
        },
        "gex": {
            "netgex_aggregate": {"net_gex": None, "gamma_zero": {"price": None}},
            "by_expiry": {},
        },
        "wall_scores": [],
        "support_resistance": {"support": [], "resistance": []},
        "data_quality": {"warnings": [
            "当前展示最新公告的持仓数据；该公告对应的研究尚未生成。",
            "GEX、IV 与墙位评分尚未更新，暂不展示旧报告数值。",
        ]},
    }


def _materialize_document(session, *, version, items, facts):
    if version.projection_status != "available":
        return None
    if not items or not facts:
        raise WarehouseError("DWH_CME_OBSERVATION_INCOMPLETE")
    body_text = _json_text(_document_payload(version=version, items=items, facts=facts))
    values = dict(
        version_id=version.id,
        template_version=DOCUMENT_TEMPLATE_VERSION,
        content_type=DOCUMENT_CONTENT_TYPE,
        body_text=body_text,
        content_sha256=hashlib.sha256(body_text.encode("utf-8")).hexdigest(),
    )
    generated_at = datetime.now(UTC)
    _insert(session, CmeObservationDocument,
            dict(**values, generated_at=generated_at, persisted_at=datetime.now(UTC)),
            ["version_id", "template_version"])
    document = session.scalar(select(CmeObservationDocument).where(
        CmeObservationDocument.version_id == version.id,
        CmeObservationDocument.template_version == DOCUMENT_TEMPLATE_VERSION,
    ))
    time_order_valid = document is not None and (
        _aware(version.persisted_at)
        <= _aware(document.generated_at)
        <= _aware(document.persisted_at)
    )
    if (
        document is None
        or any(_iso(getattr(document, key)) != _iso(value) for key, value in values.items())
        or not time_order_valid
    ):
        raise WarehouseError("DWH_CME_OBSERVATION_DOCUMENT_IMMUTABLE_CONFLICT")
    return document


def materialize_cme_observation(
    session,
    *,
    guard,
    raw,
    receipt,
    evidence,
    binding,
    facts,
    projection_available: bool,
    reason: str | None,
):
    """Insert once; caller owns the transaction and source guard lock."""
    if not session.in_transaction():
        raise ValueError("caller must begin the transaction")
    _check_schema(session)
    if not guard.selected_fingerprint:
        raise WarehouseError("DWH_CME_OBSERVATION_SOURCE_CONFLICT")
    items = _groups(facts) if projection_available else []
    phase = evidence.phase if evidence is not None else facts[0].version_type if projection_available and facts else None
    if projection_available:
        phases = {fact.version_type for fact in facts}
        report_dates = {fact.report_date for fact in facts}
        raw_hashes = {fact.raw_sha256 for fact in facts}
        if (
            not items or raw is None or receipt is None
            or len(phases) != 1 or phase not in {"FINAL", "PRELIMINARY"}
            or len(report_dates) != 1 or len(raw_hashes) != 1
            or receipt.id != guard.selected_receipt_id
            or receipt.source_cursor != raw.id
            or receipt.status != "loaded" or int(receipt.rejected or 0) != 0
            or receipt.error_code is not None or receipt.quality_status != phase
            or next(iter(raw_hashes)) != raw.sha256
            or any(
                fact.source_raw_id != raw.id
                or fact.parse_status != phase
                or fact.quality_status != phase
                for fact in facts
            )
            or (evidence is not None and (
                evidence.source_raw_id != raw.id
                or evidence.phase != phase
                or evidence.report_date != next(iter(report_dates))
            ))
            or (binding is not None and (
                evidence is None
                or binding.source_generation != guard.source_generation
                or binding.evidence_id != evidence.id
                or binding.selected_receipt_id != receipt.id
            ))
        ):
            raise WarehouseError("DWH_CME_OBSERVATION_SOURCE_CONFLICT")
    report_date = evidence.report_date if evidence is not None else guard.selected_report_date
    retrieved_at = max(_aware(fact.retrieved_at) for fact in facts) if projection_available else None
    if projection_available and binding is not None:
        available_at = _aware(binding.input_known_at)
    elif projection_available:
        known_times = [_aware(receipt.as_of)]
        known_times.extend(_aware(fact.retrieved_at) for fact in facts)
        known_times.extend(_aware(fact.as_of) for fact in facts)
        available_at = max(value for value in known_times if value is not None)
    else:
        available_at = None
    raw_sha256 = raw.sha256 if projection_available else None
    snapshot_id = (
        f"cme-observation:{guard.product_code}:{guard.trade_date.isoformat()}:"
        f"{guard.source_generation}:{guard.selected_fingerprint}"
    )
    business = dict(
        schema_version=SCHEMA_VERSION,
        snapshot_id=snapshot_id,
        product_code=guard.product_code,
        trade_date=guard.trade_date,
        report_date=report_date,
        source_phase=phase,
        source_generation=guard.source_generation,
        source_fingerprint=guard.selected_fingerprint,
        selection_fingerprint=(
            binding.selection_fingerprint if binding is not None
            else selection_fingerprint(facts) if projection_available else None
        ),
        projection_status="available" if projection_available else "unavailable",
        # Publication may later move the mutable guard lifecycle to ready
        # without changing this source generation.  Freeze the producer state,
        # not that later lifecycle transition, so a replay remains idempotent.
        guard_status="blocked" if reason else "pending",
        reason=reason,
        selected_receipt_id=receipt.id if receipt is not None else None,
        binding_id=binding.id if binding is not None else None,
        evidence_id=evidence.id if evidence is not None else None,
        source_raw_id=raw.id if raw is not None else None,
        raw_sha256=raw.sha256 if raw is not None else raw_sha256,
        source_url=facts[0].source_url if projection_available else raw.source_url if raw is not None else None,
        retrieved_at=retrieved_at,
        available_at=available_at,
        row_count=len(facts) if projection_available else 0,
        group_count=len(items),
    )
    # Receipt/binding IDs identify executions, not semantic source content.
    # A retry may advance the guard's current receipt alias without rewriting
    # the first immutable version or changing its financial hash.
    semantic_business = {
        key: value for key, value in business.items()
        if key not in {"selected_receipt_id", "binding_id", "available_at"}
    }
    content_hash = _digest({"header": semantic_business, "items": items})
    version_id = str(uuid4())
    _insert(session, CmeObservationVersion, dict(
        id=version_id, persisted_at=datetime.now(UTC), content_hash=content_hash, **business,
    ), ["product_code", "trade_date", "source_generation", "source_fingerprint"])
    version = session.scalars(select(CmeObservationVersion).where(
        CmeObservationVersion.product_code == guard.product_code,
        CmeObservationVersion.trade_date == guard.trade_date,
        CmeObservationVersion.source_generation == guard.source_generation,
        CmeObservationVersion.source_fingerprint == guard.selected_fingerprint,
    )).one()
    for key, value in semantic_business.items():
        if _iso(getattr(version, key)) != _iso(value):
            raise WarehouseError("DWH_CME_OBSERVATION_IMMUTABLE_CONFLICT")
    if version.content_hash != content_hash:
        raise WarehouseError("DWH_CME_OBSERVATION_IMMUTABLE_CONFLICT")
    if version.id == version_id:
        for item in items:
            _insert(session, CmeObservationOpenInterest, dict(version_id=version.id, **item),
                    ["version_id", "expiry", "side"])
    stored = list(session.scalars(select(CmeObservationOpenInterest).where(
        CmeObservationOpenInterest.version_id == version.id).order_by(
            CmeObservationOpenInterest.expiry_ordinal, CmeObservationOpenInterest.side)))
    normalized = [dict(
        expiry=row.expiry, side=row.side, expiry_ordinal=row.expiry_ordinal,
        contract_count=row.contract_count, missing_open_interest_count=row.missing_open_interest_count,
        open_interest=row.open_interest,
    ) for row in stored]
    if normalized != items or len(stored) != version.group_count:
        raise WarehouseError("DWH_CME_OBSERVATION_INCOMPLETE")
    if sum(row.contract_count for row in stored) != version.row_count:
        raise WarehouseError("DWH_CME_OBSERVATION_INCOMPLETE")
    _materialize_document(session, version=version, items=stored, facts=facts)
    return version
