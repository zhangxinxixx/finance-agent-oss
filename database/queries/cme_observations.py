"""SELECT-only access to committed typed CME observation projections.

This repository never scans CME facts, calculates aggregates, reads files, or
creates a missing projection.  The API consumer switch belongs to batch 3A2.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy import inspect, select, union

from database.models.cme_evidence import CmeSourceSelectionGuard
from database.models.cme_observations import (
    CME_OBSERVATION_TYPED_TABLES,
    CmeObservationDocument,
    CmeObservationOpenInterest,
    CmeObservationVersion,
)

DOCUMENT_TEMPLATE_VERSION = "cme_options_observation.v1"
DOCUMENT_CONTENT_TYPE = "application/json"


class CmeObservationReadError(ValueError):
    """Stable fail-closed state; contains no SQL, filesystem, or credential detail."""

    def __init__(self, reason: str):
        self.reason = reason
        super().__init__(reason)


@dataclass(frozen=True)
class CmeObservedOpenInterest:
    expiry: str
    side: str
    contracts: int
    open_interest: int | None
    missing_open_interest_count: int


@dataclass(frozen=True)
class CmeObservationSnapshot:
    schema_version: str
    snapshot_id: str
    product_code: str
    trade_date: date
    report_date: date
    source_phase: str
    source_generation: int
    source_fingerprint: str
    selection_fingerprint: str
    guard_status: str
    reason: str | None
    source_raw_id: str
    raw_sha256: str
    source_url: str | None
    selected_receipt_id: int
    retrieved_at: datetime
    available_at: datetime
    persisted_at: datetime
    row_count: int
    observed_open_interest: tuple[CmeObservedOpenInterest, ...]


@dataclass(frozen=True)
class CmeObservationDocumentSnapshot:
    version_id: str
    template_version: str
    content_type: str
    content_hash: str
    generated_at: datetime
    persisted_at: datetime
    content: dict


_SCHEMA_READY = False
_DOCUMENT_SCHEMA_READY = False
_SCHEMA_READY_ENGINES = __import__("weakref").WeakSet()
_DOCUMENT_SCHEMA_READY_ENGINES = __import__("weakref").WeakSet()


def _schema_ready(session) -> bool:
    global _SCHEMA_READY
    connection = session.connection()
    engine = getattr(connection, "engine", None)
    if engine is not None:
        if not _SCHEMA_READY:
            _SCHEMA_READY_ENGINES.clear()
        elif engine in _SCHEMA_READY_ENGINES:
            return True
    elif _SCHEMA_READY:
        return True
    names = set(inspect(connection).get_table_names())
    required = {table.name for table in CME_OBSERVATION_TYPED_TABLES}
    required.add(CmeSourceSelectionGuard.__tablename__)
    ready = required <= names
    if ready:
        _SCHEMA_READY = True
        if engine is not None:
            _SCHEMA_READY_ENGINES.add(engine)
    return ready


def _document_schema_ready(session) -> bool:
    global _DOCUMENT_SCHEMA_READY
    connection = session.connection()
    engine = getattr(connection, "engine", None)
    if engine is not None:
        if not _DOCUMENT_SCHEMA_READY:
            _DOCUMENT_SCHEMA_READY_ENGINES.clear()
        elif engine in _DOCUMENT_SCHEMA_READY_ENGINES:
            return True
    elif _DOCUMENT_SCHEMA_READY:
        return True
    ready = CmeObservationDocument.__tablename__ in set(
        inspect(connection).get_table_names()
    )
    if ready:
        _DOCUMENT_SCHEMA_READY = True
        if engine is not None:
            _DOCUMENT_SCHEMA_READY_ENGINES.add(engine)
    return ready


def _utc_timestamp(value) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise CmeObservationReadError("document_identity_mismatch")
    return value.astimezone(UTC)


def _iso(value) -> str:
    return _utc_timestamp(value).isoformat()


def _invalid_json_constant(_value):
    raise ValueError("non-finite JSON constant")


def _day(value) -> date:
    if isinstance(value, str):
        try:
            value = date.fromisoformat(value)
        except ValueError:
            raise ValueError("ISO trade_date required") from None
    if not isinstance(value, date) or isinstance(value, datetime):
        raise ValueError("ISO trade_date required")
    return value


def list_cme_observation_dates(session, *, product_code="OG", limit=20) -> list[str]:
    """List explicit historical materializations plus current guard candidates."""
    if not isinstance(product_code, str) or not product_code.strip():
        raise ValueError("product_code required")
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 100:
        raise ValueError("limit must be 1..100")
    with session.no_autoflush:
        if not _schema_ready(session):
            raise CmeObservationReadError("schema_not_ready")
        candidates = union(
            select(CmeSourceSelectionGuard.trade_date.label("trade_date")).where(
                CmeSourceSelectionGuard.product_code == product_code),
            select(CmeObservationVersion.trade_date.label("trade_date")).where(
                CmeObservationVersion.product_code == product_code),
        ).subquery()
        days = session.scalars(select(candidates.c.trade_date).distinct().order_by(
            candidates.c.trade_date.desc()).limit(limit)).all()
        return [day.isoformat() for day in days]


def read_cme_observation(session, *, trade_date=None, product_code="OG") -> CmeObservationSnapshot:
    """Read the exact projection bound to the current source guard.

    Latest selection is by guard date, not by the newest available projection;
    therefore an unmaterialized or blocked new candidate cannot revive an older
    good observation.
    """
    if not isinstance(product_code, str) or not product_code.strip():
        raise ValueError("product_code required")
    requested = _day(trade_date) if trade_date is not None else None
    with session.no_autoflush:
        if not _schema_ready(session):
            raise CmeObservationReadError("schema_not_ready")
        guard_query = select(CmeSourceSelectionGuard).where(
            CmeSourceSelectionGuard.product_code == product_code)
        if requested is None:
            guard_query = guard_query.order_by(CmeSourceSelectionGuard.trade_date.desc()).limit(1)
        else:
            guard_query = guard_query.where(CmeSourceSelectionGuard.trade_date == requested)
        guard = session.scalar(guard_query.execution_options(populate_existing=True))
        if guard is None:
            raise CmeObservationReadError("observation_missing")
        if guard.selected_fingerprint is None:
            raise CmeObservationReadError("source_not_ready")
        version = session.scalar(select(CmeObservationVersion).where(
            CmeObservationVersion.product_code == guard.product_code,
            CmeObservationVersion.trade_date == guard.trade_date,
            CmeObservationVersion.source_generation == guard.source_generation,
            CmeObservationVersion.source_fingerprint == guard.selected_fingerprint,
        ).execution_options(populate_existing=True))
        if version is None:
            raise CmeObservationReadError("projection_not_ready")
        if (
            version.source_generation != guard.source_generation
            or version.source_fingerprint != guard.selected_fingerprint
            or version.report_date != guard.selected_report_date
        ):
            raise CmeObservationReadError("source_conflict")
        if version.projection_status != "available":
            raise CmeObservationReadError("source_not_ready")
        items = list(session.scalars(select(CmeObservationOpenInterest).where(
            CmeObservationOpenInterest.version_id == version.id).order_by(
                CmeObservationOpenInterest.expiry_ordinal,
                CmeObservationOpenInterest.side,
        ).execution_options(populate_existing=True)))
        if (
            len(items) != version.group_count
            or sum(item.contract_count for item in items) != version.row_count
            or not items
        ):
            raise CmeObservationReadError("projection_incomplete")
        required = (
            version.report_date, version.source_phase, version.selection_fingerprint,
            version.source_raw_id, version.raw_sha256, version.selected_receipt_id,
            version.retrieved_at, version.available_at,
        )
        if any(value is None for value in required):
            raise CmeObservationReadError("projection_incomplete")
        return CmeObservationSnapshot(
            schema_version=version.schema_version,
            snapshot_id=version.snapshot_id,
            product_code=version.product_code,
            trade_date=version.trade_date,
            report_date=version.report_date,
            source_phase=version.source_phase,
            source_generation=version.source_generation,
            source_fingerprint=version.source_fingerprint,
            selection_fingerprint=version.selection_fingerprint,
            guard_status=version.guard_status,
            reason=version.reason,
            source_raw_id=version.source_raw_id,
            raw_sha256=version.raw_sha256,
            source_url=version.source_url,
            selected_receipt_id=version.selected_receipt_id,
            retrieved_at=version.retrieved_at,
            available_at=version.available_at,
            persisted_at=version.persisted_at,
            row_count=version.row_count,
            observed_open_interest=tuple(CmeObservedOpenInterest(
                expiry=item.expiry,
                side=item.side,
                contracts=item.contract_count,
                open_interest=item.open_interest,
                missing_open_interest_count=item.missing_open_interest_count,
            ) for item in items),
        )


def _document_identity_matches(content, *, snapshot, version) -> bool:
    observed = [dict(
        expiry=item.expiry,
        side=item.side,
        contracts=item.contracts,
        open_interest=item.open_interest,
    ) for item in sorted(snapshot.observed_open_interest, key=lambda item: (item.expiry, item.side))]
    expiries = list(dict.fromkeys(item.expiry for item in snapshot.observed_open_interest))
    status = "PRELIM" if snapshot.source_phase == "PRELIMINARY" else snapshot.source_phase
    source = content.get("data_source")
    refs = content.get("selected_source_refs")
    traces = content.get("source_trace")
    if not isinstance(source, dict) or not isinstance(refs, list) or not refs:
        return False
    if not isinstance(traces, list) or len(traces) != len(refs):
        return False
    if set(content) != {
        "schema_version", "version", "trade_date", "generated_at", "available_at",
        "persisted_at", "snapshot_id", "run_id", "observation_only",
        "observed_open_interest", "data_source", "selected_source_refs", "source_trace",
        "has_data", "analysis", "parameters", "intent", "gex", "wall_scores",
        "support_resistance", "data_quality",
    }:
        return False
    expected_root = {
        "schema_version": snapshot.schema_version,
        "version": snapshot.schema_version,
        "trade_date": snapshot.trade_date.isoformat(),
        "generated_at": _iso(snapshot.retrieved_at),
        "available_at": _iso(snapshot.available_at),
        "persisted_at": _iso(snapshot.persisted_at),
        "snapshot_id": snapshot.snapshot_id,
        "run_id": None,
        "observation_only": True,
        "observed_open_interest": observed,
        "has_data": True,
    }
    if any(content.get(key) != value for key, value in expected_root.items()):
        return False
    expected_static = {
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
    if any(content.get(key) != value for key, value in expected_static.items()):
        return False
    expected_source = {
        "product": snapshot.product_code,
        "status": status,
        "version_type": snapshot.source_phase,
        "report_date": snapshot.report_date.isoformat(),
        "expiries": expiries,
        "row_count": snapshot.row_count,
        "source_url": snapshot.source_url,
        "input_snapshot_ids": [snapshot.snapshot_id],
    }
    if any(source.get(key) != value for key, value in expected_source.items()):
        return False
    if set(source) != set(expected_source):
        return False
    all_fact_ids = []
    all_record_ids = []
    for ref, trace in zip(refs, traces, strict=True):
        if not isinstance(ref, dict) or not isinstance(trace, dict):
            return False
        if any(ref.get(key) != value for key, value in {
            "source": "cme_daily_bulletin",
            "source_kind": "dwd_typed_fact",
            "raw_file_id": snapshot.source_raw_id,
            "source_url": snapshot.source_url,
            "sha256": snapshot.raw_sha256,
            "report_date": snapshot.report_date.isoformat(),
            "trade_date": snapshot.trade_date.isoformat(),
            "version_type": snapshot.source_phase,
            "retrieved_at": _iso(snapshot.retrieved_at),
        }.items()):
            return False
        if set(ref) != {
            "source", "source_kind", "raw_file_id", "raw_path", "source_url", "sha256",
            "report_date", "trade_date", "version_type", "retrieved_at",
            "warehouse_batch_id", "warehouse_batch_ids", "warehouse_fact_ids",
            "source_record_ids", "version_sha256s",
        }:
            return False
        batch_ids = ref.get("warehouse_batch_ids")
        fact_ids = ref.get("warehouse_fact_ids")
        record_ids = ref.get("source_record_ids")
        version_hashes = ref.get("version_sha256s")
        if (
            not isinstance(batch_ids, list) or not batch_ids
            or batch_ids != sorted(set(batch_ids))
            or ref.get("warehouse_batch_id") != batch_ids[-1]
            or not isinstance(fact_ids, list) or not fact_ids or fact_ids != sorted(fact_ids)
            or not isinstance(record_ids, list) or not record_ids or record_ids != sorted(record_ids)
            or not isinstance(version_hashes, list) or not version_hashes
            or version_hashes != sorted(set(version_hashes))
        ):
            return False
        all_fact_ids.extend(fact_ids)
        all_record_ids.extend(record_ids)
        expected_trace = {
            "name": "CME 官方公告",
            "trade_date": snapshot.trade_date.isoformat(),
            "snapshot_id": snapshot.snapshot_id,
            "source_ref": snapshot.source_url
            or f"database://dwh_fact_cme_option/{snapshot.trade_date.isoformat()}",
            "file": snapshot.source_url,
            "status": snapshot.source_phase,
            "sha256": snapshot.raw_sha256,
            "latest_raw_time": ref["retrieved_at"],
            "source_kind": "dwd_typed_fact",
        }
        if any(trace.get(key) != value for key, value in expected_trace.items()):
            return False
        if set(trace) != set(expected_trace):
            return False
    return (
        len(all_fact_ids) == snapshot.row_count
        and len(all_fact_ids) == len(set(all_fact_ids))
        and len(all_record_ids) == snapshot.row_count
        and len(all_record_ids) == len(set(all_record_ids))
        and version.id is not None
        and version.snapshot_id == snapshot.snapshot_id
        and version.source_generation == snapshot.source_generation
        and version.source_fingerprint == snapshot.source_fingerprint
    )


def read_cme_observation_document(
    session,
    *,
    trade_date=None,
    product_code="OG",
    template_version=DOCUMENT_TEMPLATE_VERSION,
) -> CmeObservationDocumentSnapshot:
    """Read and validate one saved HTTP document; never render or repair it."""
    if template_version != DOCUMENT_TEMPLATE_VERSION:
        raise ValueError("unsupported observation document template")
    with session.no_autoflush:
        snapshot = read_cme_observation(
            session, trade_date=trade_date, product_code=product_code
        )
        if not _document_schema_ready(session):
            raise CmeObservationReadError("schema_not_ready")
        version = session.scalar(select(CmeObservationVersion).where(
            CmeObservationVersion.snapshot_id == snapshot.snapshot_id,
        ).execution_options(populate_existing=True))
        if version is None:
            raise CmeObservationReadError("source_conflict")
        document = session.scalar(select(CmeObservationDocument).where(
            CmeObservationDocument.version_id == version.id,
            CmeObservationDocument.template_version == template_version,
        ).execution_options(populate_existing=True))
        if document is None:
            raise CmeObservationReadError("projection_not_ready")
        if document.content_type != DOCUMENT_CONTENT_TYPE:
            raise CmeObservationReadError("document_invalid")
        actual_hash = hashlib.sha256(document.body_text.encode("utf-8")).hexdigest()
        if actual_hash != document.content_sha256:
            raise CmeObservationReadError("document_hash_mismatch")
        try:
            content = json.loads(document.body_text, parse_constant=_invalid_json_constant)
        except (ValueError, TypeError, RecursionError):
            raise CmeObservationReadError("document_invalid") from None
        if not isinstance(content, dict):
            raise CmeObservationReadError("document_invalid")
        try:
            if not (
                _utc_timestamp(version.persisted_at)
                <= _utc_timestamp(document.generated_at)
                <= _utc_timestamp(document.persisted_at)
            ):
                raise CmeObservationReadError("document_identity_mismatch")
        except CmeObservationReadError:
            raise CmeObservationReadError("document_identity_mismatch") from None
        try:
            matches = _document_identity_matches(content, snapshot=snapshot, version=version)
        except (KeyError, TypeError, ValueError):
            matches = False
        if not matches:
            raise CmeObservationReadError("document_identity_mismatch")
        return CmeObservationDocumentSnapshot(
            version_id=version.id,
            template_version=document.template_version,
            content_type=document.content_type,
            content_hash=document.content_sha256,
            generated_at=document.generated_at,
            persisted_at=document.persisted_at,
            content=content,
        )
