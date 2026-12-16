"""Write-once CME result repository. No filesystem fallback or business compute."""

from __future__ import annotations

import dataclasses
import hashlib
import importlib
import json
from collections import defaultdict
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation, localcontext
from enum import Enum
from uuid import uuid4

from sqlalchemy import case, func, insert, inspect, select, text
from sqlalchemy.orm import Session

from database.models.cme_results import (
    CME_RESULT_SCHEMAS,
    CmeResultVersion,
    CmeResultInput,
    CmeResultCheckRef,
    CmeResultValidation,
    CmeExposureInput, CmeStructure, CmeDecision, CmeExpiry, CmeContract, CmeStrike, CmeWall, CmeDecisionExpiry,
)

from database.models.cme_result_shapes import (
    STRUCTURE_LAYOUT, DECISION_LAYOUT, EXPIRY_LAYOUT, EXPOSURE_LAYOUT,
    NORMALIZED_LAYOUT, STRIKE_LAYOUT, WALL_LAYOUT, EXPIRY_FIELDS,
    EXPIRY_SOURCE_PATH, WALL_FIELDS, STRUCTURE_COLLECTIONS, column_name,
    DECISION_EXPIRY_PATHS, DECISION_EXPIRY_LAYOUT,
)


class CmeResultConflict(ValueError):
    """The same immutable identity already has different business content."""


class CmeResultShapeError(ValueError):
    """Unknown fields must be modeled, never silently discarded."""


NEAREST_TWO_STRUCTURE_ALGORITHM = "cme_options_analysis.nearest_two.v1"
NEAREST_TWO_DECISION_ALGORITHM = "cme_options_decision.nearest_two.v1"
NEAREST_TWO_PROJECTION_POLICY = "nearest_eligible_two_expiries.v1"


def canonical_expiry_scope(expiries):
    scope = tuple(expiries)
    if (
        not 1 <= len(scope) <= 2
        or any(not isinstance(code, str) or not code or code != code.strip().upper() for code in scope)
        or len(set(scope)) != len(scope)
    ):
        raise CmeResultShapeError("nearest-two scope requires one or two distinct normalized expiries")
    return scope


def nearest_binding_expiry_scope(session, binding, *, trade_date):
    from apps.features.options.selection import select_nearest_two_expiries
    from database.models.cme_evidence import CmeSelectedEvidenceFact
    from database.models.warehouse_sources import CmeOptionFact

    rows = (
        session.execute(
            select(
                CmeOptionFact.expiry,
                func.sum(case((CmeOptionFact.open_interest > 0, CmeOptionFact.open_interest), else_=0)).label(
                    "open_interest"
                ),
                func.count().label("row_count"),
            )
            .join(CmeSelectedEvidenceFact, CmeSelectedEvidenceFact.warehouse_fact_id == CmeOptionFact.id)
            .where(CmeSelectedEvidenceFact.binding_id == binding.id)
            .group_by(CmeOptionFact.expiry)
        )
        .mappings()
        .all()
    )
    return canonical_expiry_scope(select_nearest_two_expiries(rows, trade_date=str(trade_date)).selected_expiries)


def result_expiry_scope(session, result):
    """Legacy versions retain full-binding semantics; decisions inherit typed scope."""
    if result.result_kind == "cme_options_decision":
        if result.algorithm_version != NEAREST_TWO_DECISION_ALGORITHM:
            return None
        structure = get_result(session, result.structure_result_id, "cme_options_structure")
        if structure.algorithm_version != NEAREST_TWO_STRUCTURE_ALGORITHM:
            raise CmeResultShapeError("nearest-two decision requires a nearest-two structure")
    elif result.algorithm_version == NEAREST_TWO_STRUCTURE_ALGORITHM:
        structure = result
    else:
        return None
    values = session.scalars(
        select(CmeExpiry.expiry_label)
        .where(CmeExpiry.result_id == structure.id, CmeExpiry.selected_ordinal.is_not(None))
        .order_by(CmeExpiry.selected_ordinal)
    ).all()
    return canonical_expiry_scope(values)


SCALES = {"price": 8, "ratio": 12, "gamma": 18, "exposure": 12, "numeric_or_label": 12}


def finite_decimal(value, kind="ratio"):
    if value is None:
        return None
    if isinstance(value, bool):
        raise CmeResultShapeError("Boolean is not a financial number")
    try:
        number = Decimal(str(value))
        if not number.is_finite():
            raise CmeResultShapeError("non-finite CME financial value")
        scale = SCALES[kind]
        precision = 38 if kind in {"gamma", "exposure"} else 24
        with localcontext() as context:
            context.prec = 80
            number = number.quantize(Decimal(1).scaleb(-scale), rounding=ROUND_HALF_EVEN)
        if abs(number) >= Decimal(10) ** (precision - scale):
            raise CmeResultShapeError("CME value exceeds persisted Numeric precision")
        return number.copy_abs() if number == 0 else number
    except (InvalidOperation, ValueError) as error:
        raise CmeResultShapeError("invalid CME financial value") from error


def utc(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise CmeResultShapeError("aware UTC-compatible time required")
    return value.astimezone(UTC)


def canonical_hash(value):
    def default(item):
        if isinstance(item, Decimal):
            return format(item, "f")
        if isinstance(item, (date, datetime)):
            return item.isoformat()
        raise TypeError(type(item).__name__)

    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=default).encode()
    ).hexdigest()


def _scalar(value, kind, *, legacy_integral_canonical=False):
    if isinstance(value, Enum):
        value = value.value
    if value is None:
        return None
    if kind == "timestamp":
        return utc(value)
    if kind == "date":
        if isinstance(value, date) and not isinstance(value, datetime):
            return value
        return date.fromisoformat(value)
    if kind in SCALES:
        if kind == "numeric_or_label" and isinstance(value, str):
            try:
                return finite_decimal(value, kind)
            except CmeResultShapeError:
                return value
        number = finite_decimal(value, kind)
        if legacy_integral_canonical and number == number.to_integral_value():
            return int(number)
        return number
    if kind == "int":
        if isinstance(value, bool):
            raise CmeResultShapeError("Boolean is not a CME count")
        try:
            number = Decimal(str(value))
        except (InvalidOperation, ValueError) as error:
            raise CmeResultShapeError("invalid CME count") from error
        if not number.is_finite() or number != number.to_integral_value() or not -(2**63) <= number < 2**63:
            raise CmeResultShapeError("non-integral or out-of-range CME count")
        return int(number)
    if kind == "bool":
        if not isinstance(value, bool):
            raise CmeResultShapeError("expected Boolean")
        return value
    if kind == "text":
        if not isinstance(value, str):
            raise CmeResultShapeError(f"expected text, got {type(value).__name__}")
        return value
    raise CmeResultShapeError(kind)


def _body(spec):
    return spec["item"] if spec["kind"] in {"list", "map"} else spec


def normalize_node(name, value):
    """Finite schema validation and persisted-scale canonicalization before IO."""
    spec = CME_RESULT_SCHEMAS[name]
    if spec["kind"] in {"list", "map"}:
        if spec["kind"] == "map":
            if not isinstance(value, dict):
                raise CmeResultShapeError(name + " requires a map")
            if spec.get("key_column") == "expiry_label" and any(
                not isinstance(key, str) or not key or len(key) > 256 for key in value
            ):
                raise CmeResultShapeError(name + " requires nonempty expiry text keys of at most 256 characters")
            pairs = sorted(value.items(), key=lambda pair: str(pair[0]))
        else:
            if spec.get("accept_scalar") and isinstance(value, str):
                return value
            if not isinstance(value, (list, tuple)):
                raise CmeResultShapeError(name + " requires a list")
            pairs = list(enumerate(value))
        normalized = [(key, _normalize_body(name, _body(spec), item)) for key, item in pairs]
        return (
            {str(key): item for key, item in normalized} if spec["kind"] == "map" else [item for _, item in normalized]
        )
    return _normalize_body(name, spec, value)


def _normalize_body(name, body, value):
    if "node" in body:
        return normalize_node(body["node"], value)
    if body["kind"] != "object":
        return _scalar(value, body["kind"])
    if dataclasses.is_dataclass(value):
        value = {field.name: getattr(value, field.name) for field in dataclasses.fields(value)}
    if not isinstance(value, dict):
        raise CmeResultShapeError(name + " requires an object")
    if name == "structure":
        value = {
            key: item
            for key, item in value.items()
            if not key.startswith("live_p0") and key not in {"generated_at", "input_snapshot_ids", "feature_revision"}
        }
    unknown = set(value) - set(body["fields"])
    if unknown:
        raise CmeResultShapeError(name + " unmodeled fields: " + ",".join(sorted(unknown)))
    out = {}
    for field, item in value.items():
        child = body["fields"][field]
        out[field] = (
            None
            if item is None
            else normalize_node(child["node"], item)
            if "node" in child
            else _scalar(item, child["kind"], legacy_integral_canonical=child.get("legacy_integral_canonical", False))
        )
    return out


def _set_scalar(attrs, column, kind, value):
    if kind == "numeric_or_label":
        attrs[column + "_numeric"] = None if isinstance(value, str) else value
        attrs[column + "_label"] = value if isinstance(value, str) else None
    else:
        attrs[column] = value


def _json_value(value):
    # JSON carries only residual values. Decode by the finite DTO schema, so
    # Numeric precision and dates do not depend on a JSON float implementation.
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_value(item) for item in value]
    return value


def _path_get(value, path):
    for key in path:
        if not isinstance(value, dict) or key not in value:
            return False, None
        value = value[key]
    return True, value


def _path_set(value, path, item):
    for key in path[:-1]:
        value = value.setdefault(key, {})
    value[path[-1]] = item


def _pack(value, layout, attrs, remap=lambda path: path):
    from copy import deepcopy

    residual = deepcopy(value)
    present = []
    for path, spec in layout.items():
        found, item = _path_get(residual, path)
        if not found:
            continue
        parent = residual
        for key in path[:-1]:
            parent = parent[key]
        del parent[path[-1]]
        column = column_name(remap(path))
        _set_scalar(attrs, column, spec["kind"], item)
        present.append(list(path))
    return {"version": 1, "present": present, "residual": _json_value(residual)}


def _unpack(row, document, layout, remap=lambda path: path):
    from copy import deepcopy

    if not isinstance(document, dict) or document.get("version") != 1:
        raise CmeResultShapeError("unsupported CME domain document version")
    if not isinstance(document.get("residual"), dict) or not isinstance(document.get("present"), list):
        raise CmeResultShapeError("invalid CME domain document")
    value = deepcopy(document["residual"])
    seen = set()
    for fields in document["present"]:
        if not isinstance(fields, list) or any(not isinstance(field, str) for field in fields):
            raise CmeResultShapeError("invalid CME field presence")
        path = tuple(fields)
        if path not in layout or path in seen:
            raise CmeResultShapeError("duplicate/unmodeled CME field storage")
        seen.add(path)
    # Presence preserves absent versus explicit null; it cannot authorize a
    # second JSON value or hide a non-null financial column.
    for path, spec in layout.items():
        column = column_name(remap(path))
        if _path_get(value, path)[0]:
            raise CmeResultShapeError("duplicate/unmodeled CME field storage")
        if spec["kind"] == "numeric_or_label":
            numeric, label = getattr(row, column + "_numeric", None), getattr(row, column + "_label", None)
            if numeric is not None and label is not None:
                raise CmeResultShapeError("conflicting CME numeric/label storage")
            nonnull = numeric is not None or label is not None
        else:
            nonnull = getattr(row, column, None) is not None
        if nonnull and path not in seen:
            raise CmeResultShapeError("CME financial column missing presence")
    for path in seen:
        _path_set(value, path, _get_scalar(row, column_name(remap(path)), layout[path]["kind"]))
    return value


def _normalized_column(path):
    return path if path[0] in {"trade_date", "expiry", "strike", "option_type"} else ("normalized", *path)


def insert_node(session, name, result_id, value, parent_id=None):
    """Persist seven business entities, with one owner for each payload field.

    Root documents contain only residual fields and empty collection markers;
    collection values live in their business tables. Normalized contracts and
    Black-76 exposures share coordinates while retaining independent ordering.
    """
    from copy import deepcopy

    if parent_id is not None or name not in {"structure", "decision"}:
        raise CmeResultShapeError("CME writes require a complete business root")
    root_id = str(uuid4())
    root_value = deepcopy(value)
    batches = defaultdict(list)
    entity_batches = defaultdict(list)

    def attrs():
        return {"id": str(uuid4()), "result_id": result_id, "parent_id": root_id}

    if name == "structure":
        expiries = {}

        def expiry_row(code):
            if code not in expiries:
                expiries[code] = dict(attrs(), expiry_label=code, selected_ordinal=None)
            return expiries[code]

        selected = value.get("expiries")
        if selected is not None:
            if len(set(selected)) != len(selected):
                raise CmeResultShapeError("duplicate selected expiry")
            for ordinal, code in enumerate(selected):
                expiry_row(code)["selected_ordinal"] = ordinal
        expiry_bodies = defaultdict(dict)
        for field in EXPIRY_FIELDS:
            for code, item in (value.get(field) or {}).items():
                expiry_row(code)
                expiry_bodies[code][field] = item
        found, sources = _path_get(value, EXPIRY_SOURCE_PATH)
        if found and sources is not None:
            for code, source in sources.items():
                expiry_row(code)
                expiry_bodies[code]["date_source"] = source
            _path_set(root_value, EXPIRY_SOURCE_PATH, {})
        for code, row in expiries.items():
            row["document"] = _pack(expiry_bodies[code], EXPIRY_LAYOUT, row)
            entity_batches[CmeExpiry].append(row)

        contracts = []
        by_key = defaultdict(list)
        for field, layout, ordinal_column, remap in (
            ("normalized_rows", NORMALIZED_LAYOUT, "normalized_ordinal", _normalized_column),
            ("exposures", EXPOSURE_LAYOUT, "exposure_ordinal", lambda path: path),
        ):
            for ordinal, item in enumerate(value.get(field) or []):
                key = tuple(item.get(part) for part in ("trade_date", "expiry", "strike", "option_type"))
                candidates = by_key[key] if all(part is not None for part in key) else []
                row = next((row for row in candidates if row[ordinal_column] is None), None)
                if row is None:
                    row = dict(attrs(), normalized_ordinal=None, exposure_ordinal=None, document={"version": 1})
                    contracts.append(row)
                    by_key[key].append(row)
                row[ordinal_column] = ordinal
                row["document"][field] = _pack(item, layout, row, remap)
                if field == "exposures":
                    batches["structure__exposures"].append(row)
        entity_batches[CmeContract] = contracts
        for ordinal, item in enumerate(value.get("strike_metrics") or []):
            row = dict(attrs(), ordinal=ordinal)
            row["document"] = _pack(item, STRIKE_LAYOUT, row)
            entity_batches[CmeStrike].append(row)
        for field in WALL_FIELDS:
            for ordinal, item in enumerate(value.get(field) or []):
                row = dict(attrs(), family=field, ordinal=ordinal)
                body = item if "scored" in field else {"wall": item}
                row["document"] = _pack(body, WALL_LAYOUT, row)
                entity_batches[CmeWall].append(row)
        for field in STRUCTURE_COLLECTIONS:
            if field in root_value and root_value[field] is not None:
                root_value[field] = {} if field in EXPIRY_FIELDS else []
    else:
        by_expiry = defaultdict(dict)
        for path in DECISION_EXPIRY_PATHS:
            found, entries = _path_get(value, path)
            if found and entries is not None:
                for code, item in entries.items():
                    _path_set(by_expiry[code], path, item)
                _path_set(root_value, path, {})
        for code, body in by_expiry.items():
            row = dict(attrs(), expiry_label=code)
            row["document"] = _pack(body, DECISION_EXPIRY_LAYOUT, row)
            entity_batches[CmeDecisionExpiry].append(row)
    model, layout = (CmeStructure, STRUCTURE_LAYOUT) if name == "structure" else (CmeDecision, DECISION_LAYOUT)
    root = {"id": root_id, "result_id": result_id}
    root["document"] = _pack(root_value, layout, root)
    session.execute(model.__table__.insert(), root)
    for model, rows in entity_batches.items():
        if rows:
            # Core INSERT uses the first parameter set as its column list.
            # Supply all nullable columns to preserve heterogeneous presence.
            columns = set().union(*(row.keys() for row in rows))
            session.execute(model.__table__.insert(), [{key: row.get(key) for key in columns} for row in rows])
    return batches


def _get_scalar(row, column, kind):
    if kind == "numeric_or_label":
        label = getattr(row, column + "_label")
        return label if label is not None else getattr(row, column + "_numeric")
    return getattr(row, column)


def load_node(session, name, result_id, cache=None):
    """Project persisted entities; no financial calculation or filesystem IO."""
    if name not in {"structure", "decision"}:
        raise CmeResultShapeError("CME reads require a complete business root")
    model, layout = (CmeStructure, STRUCTURE_LAYOUT) if name == "structure" else (CmeDecision, DECISION_LAYOUT)
    rows = session.scalars(select(model).where(model.result_id == result_id)).all()
    if len(rows) != 1:
        raise CmeResultShapeError("missing/duplicate typed root " + name)
    value = _unpack(rows[0], rows[0].document, layout)
    if name == "structure":
        markers = [((field,), {} if CME_RESULT_SCHEMAS["structure"]["fields"][field]["kind"] == "map" else [])
                   for field in STRUCTURE_COLLECTIONS]
        markers.append((EXPIRY_SOURCE_PATH, {}))
    else:
        markers = [(path, {}) for path in DECISION_EXPIRY_PATHS]
    for path, empty in markers:
        present, marker = _path_get(value, path)
        if present and marker is not None and (type(marker) is not type(empty) or marker != empty):
            raise CmeResultShapeError("domain collection duplicated in CME JSON")
    if name == "structure":
        for row in session.scalars(select(CmeExpiry).where(CmeExpiry.result_id == result_id)
                                  .order_by(CmeExpiry.selected_ordinal, CmeExpiry.expiry_label)):
            if row.selected_ordinal is not None:
                if not isinstance(value.get("expiries"), list):
                    raise CmeResultShapeError("stray selected expiry")
                value["expiries"].append(row.expiry_label)
            for field, item in _unpack(row, row.document, EXPIRY_LAYOUT).items():
                path = EXPIRY_SOURCE_PATH if field == "date_source" else (field,)
                found, target = _path_get(value, path)
                if not found or not isinstance(target, dict):
                    raise CmeResultShapeError("stray expiry domain entry")
                target[row.expiry_label] = item
        contracts = session.scalars(select(CmeContract).where(CmeContract.result_id == result_id)).all()
        for field, layout, ordinal_column, remap in (
            ("normalized_rows", NORMALIZED_LAYOUT, "normalized_ordinal", _normalized_column),
            ("exposures", EXPOSURE_LAYOUT, "exposure_ordinal", lambda path: path),
        ):
            members = sorted((row for row in contracts if getattr(row, ordinal_column) is not None),
                             key=lambda row: getattr(row, ordinal_column))
            for row in members:
                if not isinstance(value.get(field), list):
                    raise CmeResultShapeError("stray contract domain entry")
                value[field].append(_unpack(row, row.document[field], layout, remap))
        for row in session.scalars(select(CmeStrike).where(CmeStrike.result_id == result_id).order_by(CmeStrike.ordinal)):
            if not isinstance(value.get("strike_metrics"), list):
                raise CmeResultShapeError("stray strike domain entry")
            value["strike_metrics"].append(_unpack(row, row.document, STRIKE_LAYOUT))
        for row in session.scalars(select(CmeWall).where(CmeWall.result_id == result_id).order_by(CmeWall.family, CmeWall.ordinal)):
            if not isinstance(value.get(row.family), list):
                raise CmeResultShapeError("stray wall domain entry")
            body = _unpack(row, row.document, WALL_LAYOUT)
            value[row.family].append(body if "scored" in row.family else body["wall"])
    else:
        for row in session.scalars(select(CmeDecisionExpiry).where(CmeDecisionExpiry.result_id == result_id)):
            body = _unpack(row, row.document, DECISION_EXPIRY_LAYOUT)
            for path in DECISION_EXPIRY_PATHS:
                present, item = _path_get(body, path)
                if present:
                    found, target = _path_get(value, path)
                    if not found or not isinstance(target, dict):
                        raise CmeResultShapeError("stray decision expiry domain entry")
                    target[row.expiry_label] = item
    return normalize_node(name, value)


def restore_node(name, value):
    """Rebuild declared production dataclasses, not serialized audit payloads."""
    spec = CME_RESULT_SCHEMAS[name]
    body = _body(spec)

    def restore(item):
        if "node" in body:
            return restore_node(body["node"], item)
        if body["kind"] != "object":
            if isinstance(item, Decimal):
                return float(item)
            if isinstance(item, (date, datetime)):
                return item.isoformat()
            return item
        fields = {}
        for field, val in item.items():
            child = body["fields"][field]
            fields[field] = (
                None
                if val is None
                else restore_node(child["node"], val)
                if "node" in child
                else float(val)
                if isinstance(val, Decimal)
                else val.isoformat()
                if isinstance(val, (date, datetime))
                else val
            )
        if body.get("class"):
            module, cls = body["class"].rsplit(".", 1)
            klass = getattr(importlib.import_module(module), cls)
            # Enum fields are needed by the existing Markdown/visual exporters.
            import typing

            hints = typing.get_type_hints(klass)
            for field, val in fields.items():
                target = hints.get(field)
                if isinstance(target, type) and issubclass(target, Enum) and val is not None:
                    fields[field] = target(val)
            if name == "structure":
                fields.update(
                    live_p0=None,
                    live_p0_source="not_provided",
                    live_p0_timestamp=None,
                    live_p0_warnings=[],
                    generated_at="",
                    input_snapshot_ids={},
                    feature_revision="cme_options_analysis.v2:db",
                )
            return klass(**fields)
        return fields

    if spec["kind"] == "map":
        return {
            (int(key) if name.endswith("__oi_change_by_strike") else key): restore(item) for key, item in value.items()
        }
    if spec["kind"] == "list":
        return value if spec.get("accept_scalar") and isinstance(value, str) else [restore(item) for item in value]
    return restore(value)


def _stable_content(value):
    # Compatibility aliases and execution evidence are retained in first-write
    # typed rows but never change the immutable business content digest.
    volatile = {
        "generated_at",
        "computed_at",
        "persisted_at",
        "run_id",
        "snapshot_id",
        "feature_revision",
        "selected_feature_revision",
        "input_snapshot_ids",
        "freshness_seconds",
        "age_seconds",
        "raw_path",
        "path",
        "file",
        "artifact_refs",
        "raw_file_ids",
        "raw_file_id",
        "warehouse_fact_ids",
        "warehouse_batch_ids",
        "source_raw_id",
    }
    if isinstance(value, dict):
        return {key: _stable_content(item) for key, item in value.items() if key not in volatile}
    if isinstance(value, list):
        return [_stable_content(item) for item in value]
    return value


_INPUT_OWNER_SCOPE = (
    "result_kind", "structure_result_id", "previous_structure_result_id",
    "input_set_hash", "history_input_set_hash", "schema_version", "algorithm_version",
    "namespace", "asset", "domain", "product_code", "business_date", "trade_date",
    "source_phase", "mode", "price_input_version", "input_known_at", "created_transaction_id",
)
_INPUT_FIELDS = tuple(column for column in CmeResultInput.__table__.c if column.name not in {"id", "result_id"})


def decision_input_ownership_available(session):
    """Check the transaction's database, including deployments still on 0039."""
    return any(
        column["name"] == "input_owner_result_id"
        for column in inspect(session.connection()).get_columns(CmeResultVersion.__tablename__)
    )


def _find_input_owner(session, header, inputs):
    # Only fully bound decisions can share. The window is the actual ordered
    # input set; different lookbacks may resolve to exactly the same window.
    if (
        header["result_kind"] != "cme_options_decision"
        or not header["history_input_set_hash"]
        or not any(row["role"] == "current" for row in inputs)
        or any(
            row["role"] not in {"current", "history"}
            or row["binding_status"] != "matched"
            or any(row[name] is None for name in (
                "binding_id", "source_generation", "selection_fingerprint", "guard_fingerprint",
            ))
            for row in inputs
        )
    ):
        return None
    candidates = session.scalars(
        select(CmeResultVersion.id).where(
            CmeResultVersion.input_owner_result_id.is_(None),
            *(getattr(CmeResultVersion, name) == header[name] for name in _INPUT_OWNER_SCOPE),
        ).order_by(CmeResultVersion.id)
    ).all()
    if candidates:
        requested = sorted(inputs, key=lambda row: (row["role"], row["ordinal"]))
        expected = [tuple(row[column.name] for column in _INPUT_FIELDS) for row in requested]
        for result_id in candidates:
            stored = session.execute(
                select(*_INPUT_FIELDS).where(CmeResultInput.result_id == result_id)
                .order_by(CmeResultInput.role, CmeResultInput.ordinal)
            ).all()
            if stored == expected:
                return result_id
    return None


def load_result_inputs(session, results):
    """Resolve explicit decision owners and return rows by logical result ID."""
    result_ids = [result.id for result in results]
    owners = {}
    if decision_input_ownership_available(session):
        owners = dict(session.execute(
            select(CmeResultVersion.id, CmeResultVersion.input_owner_result_id).where(
                CmeResultVersion.id.in_(result_ids), CmeResultVersion.input_owner_result_id.is_not(None)
            )
        ).all())
    physical_ids = set(result_ids) | set(owners.values())
    groups = defaultdict(list)
    for row in session.scalars(
        select(CmeResultInput).where(CmeResultInput.result_id.in_(physical_ids))
        .order_by(CmeResultInput.result_id, CmeResultInput.role, CmeResultInput.ordinal)
    ):
        groups[row.result_id].append(row)
    if owners:
        owner_versions = {
            result.id: (result, parent)
            for result, parent in session.execute(
                select(CmeResultVersion, CmeResultVersion.input_owner_result_id)
                .where(CmeResultVersion.id.in_(set(owners.values())))
            )
        }
        for result in results:
            owner_id = owners.get(result.id)
            if owner_id is None:
                continue
            owner, parent = owner_versions.get(owner_id, (None, None))
            if (
                owner is None or owner_id == result.id or parent is not None
                or result.result_kind != "cme_options_decision"
                or result.created_transaction_id is None
                or not result.history_input_set_hash
                or any(getattr(owner, name) != getattr(result, name) for name in _INPUT_OWNER_SCOPE)
                or groups[result.id]
                or not any(row.role == "current" for row in groups[owner_id])
            ):
                raise CmeResultShapeError("invalid CME decision input owner")
            groups[result.id] = groups[owner_id]
    return {result_id: groups[result_id] for result_id in result_ids}


def persist_result(session: Session, *, header: dict, payload, inputs=(), checks=(), validations=(),
                   share_decision_inputs=False, rebuild_decision_for_ties=None):
    """All writes join the caller's transaction; no commit or failure swallowing."""
    if header.get("input_owner_result_id") is not None:
        raise CmeResultShapeError("decision input owner must be derived from the requested inputs")
    node = "structure" if header["result_kind"] == "cme_options_structure" else "decision"
    normalized = normalize_node(node, payload)

    def content_hash(normalized_payload):
        return canonical_hash({
            "payload": _stable_content(normalized_payload),
            "quality": header["quality_status"],
            "status": header["status"],
            "validations": validations,
        })

    content = content_hash(normalized)
    header = dict(header, content_hash=content)
    if session.bind.dialect.name == "postgresql":
        key = int.from_bytes(bytes.fromhex(header["identity_hash"])[:8], byteorder="big", signed=True)
        session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})
    existing = session.scalar(select(CmeResultVersion).where(CmeResultVersion.identity_hash == header["identity_hash"]))
    if existing:
        if node == "decision" and existing.content_hash != content and rebuild_decision_for_ties is not None:
            prior = load_node(session, "decision", existing.id)
            reranked = normalize_node("decision", rebuild_decision_for_ties(prior))
            # Keep the current payload authoritative outside the three ranks.
            replay = normalized | {
                "oi_change_rankings": normalized["oi_change_rankings"] | {
                    key: reranked["oi_change_rankings"][key] for key in ("largest_increases", "largest_decreases")
                },
                "wall_changes": normalized["wall_changes"] | {"items": reranked["wall_changes"]["items"]},
            }
            content = content_hash(replay)
        if existing.content_hash != content:
            raise CmeResultConflict("same CME identity with different content")
        return existing
    if session.bind.dialect.name == "postgresql":
        header["created_transaction_id"] = session.scalar(text("SELECT txid_current()"))
        if share_decision_inputs:
            input_owner = _find_input_owner(session, header, inputs)
            if input_owner is not None:
                header["input_owner_result_id"] = input_owner
                inputs = ()
    record = CmeResultVersion(id=str(uuid4()), **header)
    session.add(record)
    session.flush()
    # These edges have no ORM consumers before flush. Keep every per-result
    # ordinal and fact identity, without registering thousands of pending objects.
    refs = [dict(result_id=record.id, **row) for row in inputs]
    if refs:
        session.execute(insert(CmeResultInput), refs, execution_options={"render_nulls": True})
    check_refs = [dict(result_id=record.id, total_check_id=check_id) for check_id in checks]
    if check_refs:
        session.execute(CmeResultCheckRef.__table__.insert(), check_refs)
    for finding in validations:
        session.add(CmeResultValidation(result_id=record.id, **finding))
    session.flush()
    batches = insert_node(session, node, record.id, normalized)
    if node == "structure":
        from database.models.warehouse_sources import CmeOptionFact

        sources = defaultdict(list)
        # A projection retains exact exposure provenance without loading each
        # warehouse object separately (including with a cold identity map).
        for input_id, fact_id, trade_date, expiry, strike, option_type in session.execute(
            select(
                CmeResultInput.id,
                CmeOptionFact.id,
                CmeOptionFact.trade_date,
                CmeOptionFact.expiry,
                CmeOptionFact.strike,
                CmeOptionFact.option_type,
            )
            .outerjoin(CmeOptionFact, CmeOptionFact.id == CmeResultInput.warehouse_fact_id)
            .where(CmeResultInput.result_id == record.id, CmeResultInput.role == "current")
        ):
            if fact_id is None:
                raise CmeResultShapeError("exposure input references missing DWD fact")
            side = {"C": "CALL", "P": "PUT"}.get(option_type, option_type)
            sources[(trade_date.isoformat(), expiry, strike, side)].append(input_id)
        links = []
        for exposure in batches.get("structure__exposures", []):
            key = (
                exposure["f_trade_date"].isoformat()
                if isinstance(exposure["f_trade_date"], date)
                else exposure["f_trade_date"],
                exposure["f_expiry"],
                exposure["f_strike"],
                exposure["f_option_type"],
            )
            matched = sources.get(key, [])
            if sources and not matched:
                raise CmeResultShapeError("exposure has no matching typed DWD input")
            for input_id in matched:
                links.append(dict(result_id=record.id, exposure_id=exposure["id"], input_id=input_id))
        if links:
            session.execute(CmeExposureInput.__table__.insert(), links)
    return record


def get_result(session, result_id, kind=None):
    row = session.get(CmeResultVersion, result_id)
    if row is None or (kind and row.result_kind != kind):
        raise LookupError("CME result not found")
    return row
