"""Run one independent source capture, preserving successful batches and failed attempts."""

import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from apps.collectors.market.coinglass_xau import METRIC_UNITS, fetch_xau_futures
from apps.collectors.market.gate_gold import fetch_gate_gold, fetch_gate_trades
from apps.collectors.market.gold_perp_sources import source_definition
from apps.features.market.coinglass_positioning import positioning_reading
from database.models.analysis import DataSourceStatus
from database.models.task import StepStatus, TaskRun, TaskStatus, TaskStep
from database.queries.gold_perp import SERIES, reference_is_partial, save_batch, save_gate_flow, save_reference


def _record_source_status(session, source, run, coverage):
    definition = source_definition(source)
    metadata = definition.pop("metadata")
    received = sum(series["received"] for series in coverage.values())
    newest = max((s for s in coverage.values() if s["received"]), key=lambda s: s["last_event_time"], default=None)
    partial = bool(run.error_summary or any(s.get("partial") for s in coverage.values()))
    if newest:
        metadata.update(as_of=newest["last_event_time"], source_url=newest["source_url"],
                        collector_raw_artifact_path=newest["raw_path"])
    # The status describes this capture. Older observations remain independently queryable.
    table = DataSourceStatus.__table__
    insert = pg_insert if session.get_bind().dialect.name == "postgresql" else sqlite_insert
    values = dict(**definition, configured=True, raw_ingested=bool(received), parsed=bool(received),
                  analysis_ready=bool(received) and not partial, row_count=received, last_run_id=str(run.id),
                  latest_raw_time=datetime.fromisoformat(newest["retrieved_at"]) if newest else None,
                  latest_parsed_time=run.ended_at if newest else None, latest_snapshot_id=run.snapshot_id,
                  status=("partial" if partial else "ok") if received else "unavailable",
                  error_message=run.error_summary, source_metadata=metadata, updated_at=run.ended_at)
    stmt = insert(table).values(**values)
    session.execute(stmt.on_conflict_do_update(
        index_elements=["source_key"],
        set_={key: stmt.excluded[key] for key in (
            "configured", "raw_ingested", "parsed", "analysis_ready", "row_count", "last_run_id",
            "latest_raw_time", "latest_parsed_time", "latest_snapshot_id", "status", "error_message", "source_metadata", "updated_at",
        )}, where=table.c.updated_at <= run.ended_at,
    ))


def _batches(source, storage_root, archive_date, duration_seconds, include_history):
    if source == "binance":
        from apps.collectors.market.binance_gold import iter_binance_gold

        yield from iter_binance_gold(storage_root=storage_root, archive_date=archive_date, include_history=include_history)
    elif source == "bybit":
        from apps.collectors.market.bybit_gold import iter_bybit_gold, iter_bybit_trade_archive

        if archive_date is None:
            yield from iter_bybit_gold(storage_root=storage_root, duration_seconds=duration_seconds)
        else:
            yield from iter_bybit_trade_archive(storage_root=storage_root, archive_date=archive_date)


def _gate_window(session, storage_root, run_id, errors):
    from apps.features.market.gate_gold_flow import build_gate_flow_24h
    from apps.features.market.gate_gold_footprint import build_gate_footprint

    with httpx.Client(timeout=15, headers={"X-Gate-Size-Decimal": "1"}) as client:
        window = fetch_gate_gold(storage_root=storage_root, client=client)
        end = window["end"]
        window.update(build_gate_flow_24h(window.pop("rows"), end=end))
        trades = None
        try:
            trades = fetch_gate_trades(storage_root=storage_root, end=end, client=client)
            window["footprint"] = build_gate_footprint(trades.pop("rows"), end=end)
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            errors.append(f"Gate trades: {type(exc).__name__}: {str(exc)[:300]}")
            window["footprint"] = {"status": "unavailable"}
    partial = (window["footprint"]["status"] in {"limited", "unavailable"}
               or any(None in point.values() for point in window["points"]))
    ref_id, inserted = save_gate_flow(session, window, run_id=run_id, partial=partial, trades_ref=trades)
    return {
        "received": window["observed"], "inserted": int(inserted), "snapshot_id": ref_id,
        "source_url": window["source_url"], "raw_path": window["raw_path"], "partial": partial,
        "last_event_time": window["observed_at"], "retrieved_at": window["retrieved_at"],
        "footprint_status": window["footprint"]["status"],
    }


def collect_gold_perp(session, *, source, storage_root: Path, archive_date=None, duration_seconds=3600,
                      include_history=True, dagster_run_id=None):
    if source not in {"binance", "bybit", "coinglass", "gate"}:
        raise ValueError("Unknown gold perpetual data source")
    mode = "archive" if archive_date else "live"
    if source in {"coinglass", "gate"}:
        if archive_date:
            raise ValueError("Manual snapshots do not support archive dates")
        mode = "reference" if source == "coinglass" else "window"
    kinds = [k for k, (venue, _, _) in SERIES.items() if venue == source]
    if source == "bybit" and archive_date:
        kinds = ["trade"]
    if source == "binance" and not archive_date and not include_history:
        kinds = ["kline", "oi"]
    info = {"source": source, "mode": mode, "archive_date": str(archive_date) if archive_date else None,
            "dagster_run_id": dagster_run_id}
    started = datetime.now(UTC)
    name = "Gate XAU_USDT 24 小时订单流" if source == "gate" else f"{source} XAU perpetual {mode}"
    run = TaskRun(name=name, task_type=f"gold_perp_{source}_{mode}",
                  status=TaskStatus.running, started_at=started)
    step = TaskStep(task_run=run, name="gold_perp_capture", stage="collect",
                    status=StepStatus.running, started_at=started, input_json=json.dumps(info))
    session.add_all([run, step])
    session.commit()
    run_id = str(run.id)
    coverage = {kind: {"received": 0, "inserted": 0} for kind in kinds}
    errors = []
    try:
        if source == "gate":
            coverage["window"] = _gate_window(session, storage_root, run_id, errors)
            run.snapshot_id = coverage["window"]["snapshot_id"]
        elif source == "coinglass":
            reference = fetch_xau_futures(storage_root=storage_root)
            reference["positioning"] = positioning_reading(reference["metrics"])
            ref_id, inserted = save_reference(session, {**reference, "units": METRIC_UNITS}, run_id=run_id)
            run.snapshot_id = ref_id
            coverage["reference"] = {"received": 1, "inserted": int(inserted), "snapshot_id": ref_id,
                                     "source_url": reference["source_url"],
                                     "partial": reference_is_partial(reference),
                                     "raw_path": reference["raw_path"], "last_event_time": reference["observed_at"],
                                     "retrieved_at": reference["retrieved_at"],
                                     "missing_metrics": [k for k, v in reference["metrics"].items() if v is None]}
        else:
            for batch in _batches(source, storage_root, archive_date, duration_seconds, include_history):
                kind = batch["kind"]
                series = coverage[kind]
                if batch.get("error"):
                    errors.append(f"{kind} {batch['source_url']}: {batch['error']}")
                    continue
                records = batch["rows"]
                if not records:
                    continue
                count = save_batch(session, batch, exchange=source, run_id=run_id, mode=mode)
                session.commit()
                series["received"] += len(records)
                series["inserted"] += count
                newest = max(record["event_time"] for record in records).isoformat()
                if newest >= series.get("last_event_time", ""):
                    series.update(last_event_time=newest, source_url=batch["source_url"], raw_path=batch["raw_path"],
                                  retrieved_at=batch["retrieved_at"].isoformat())
    except BaseException as exc:
        session.rollback()
        errors.append(f"{type(exc).__name__}: {str(exc)[:400]}")
        raise
    finally:
        received = sum(s["received"] for s in coverage.values())
        if errors:
            run.status = TaskStatus.partial_success if received else TaskStatus.failed
            step.status = StepStatus.failed
            run.error_summary = step.error = " | ".join(errors)
        else:
            run.status, step.status = TaskStatus.success, StepStatus.success
        run.ended_at = step.finished_at = datetime.now(UTC)
        if mode != "archive":
            _record_source_status(session, source, run, coverage)
        result = {**info, "task_run_id": run_id, "status": run.status.value, "coverage": coverage, "errors": errors}
        step.output_json = json.dumps(result, ensure_ascii=False)
        session.commit()
    return result
