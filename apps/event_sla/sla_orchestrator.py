from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import perf_counter
from typing import Any
from zoneinfo import ZoneInfo

from apps.event_sla.event_watcher import discover_events
from apps.event_sla.recompute_request import build_live_strategy_recompute_request
from apps.event_sla.schemas import EventSlaArtifacts, EventSnapshot
from apps.event_sla.sla_reporter import (
    EVENT_SLA_STEP_NAMES,
    build_analysis_report,
    build_notification_request,
    build_sla_trace,
    event_status,
    event_step_outcomes,
    event_step_statuses,
    evidence_level,
)
from apps.event_sla.strategy_builder import build_trading_strategy, render_strategy_markdown
from apps.event_sla.update_detector import (
    event_execution_lock,
    load_event_execution_ledger,
    read_json,
    rel,
    stable_event_hash,
    write_event_execution_ledger,
)
from apps.runtime.task_recorder import record_task


class EventSlaOrchestrator:
    def __init__(self, *, storage_root: Path | str = "storage"):
        self.storage_root = Path(storage_root)

    def run(
        self,
        *,
        trade_date: str | None = None,
        observed_at: datetime | None = None,
        source_types: tuple[str, ...] = ("jin10", "cme"),
        record_task_run: bool = True,
    ) -> dict[str, Any]:
        now = _ensure_utc(observed_at or datetime.now(timezone.utc))
        day = trade_date or now.date().isoformat()
        events = discover_events(storage_root=self.storage_root, trade_date=day, observed_at=now, source_types=source_types)
        with event_execution_lock(storage_root=self.storage_root, trade_date=day):
            return self._process_events(
                day=day,
                observed_at=now,
                events=events,
                record_task_run=record_task_run,
            )

    def _process_events(
        self,
        *,
        day: str,
        observed_at: datetime,
        events: list[EventSnapshot],
        record_task_run: bool,
    ) -> dict[str, Any]:
        ledger = load_event_execution_ledger(storage_root=self.storage_root, trade_date=day)
        ledger_events = ledger["events"]
        results: list[dict[str, Any]] = []
        created_count = 0
        reused_count = 0
        for event in events:
            previous_key, previous = _find_previous_event(ledger_events=ledger_events, event=event)
            first_seen_at = str((previous or {}).get("first_seen_at") or event.first_seen_at or event.detected_at)
            event = replace(event, first_seen_at=first_seen_at)
            observation_hash = _event_observation_hash(event)
            if _can_reuse_event(
                previous=previous,
                observation_hash=observation_hash,
                storage_root=self.storage_root,
            ):
                if previous_key is not None and previous_key != event.event_id:
                    previous = {
                        **previous,
                        "event_id": event.event_id,
                        "first_seen_at": first_seen_at,
                    }
                    ledger_events.pop(previous_key, None)
                    ledger_events[event.event_id] = previous
                    write_event_execution_ledger(
                        storage_root=self.storage_root,
                        trade_date=day,
                        payload={
                            "trade_date": day,
                            "updated_at": observed_at.isoformat(),
                            "events": ledger_events,
                        },
                    )
                results.append(_reused_event_result(event=event, previous=previous))
                reused_count += 1
                continue
            result = self._run_event(
                event=event,
                observation_hash=observation_hash,
                observed_at=observed_at,
                record_task_run=record_task_run,
            )
            results.append(result)
            created_count += 1
            history = _execution_history(previous)
            if previous_key is not None and previous_key != event.event_id:
                ledger_events.pop(previous_key, None)
            sla = result["sla"]
            ledger_events[event.event_id] = {
                "event_id": event.event_id,
                "event_hash": event.event_hash,
                "observation_hash": observation_hash,
                "source_key": event.source_key,
                "article_id": event.article_id,
                "published_at": event.published_at,
                "first_seen_at": first_seen_at,
                "detected_at": event.detected_at,
                "analysis_started_at": sla["analysis_started_at"],
                "status": result["status"],
                "artifacts": result["artifacts"],
                "task_run_id": result["task_run_id"],
                "completed_at": sla["completed_at"],
                "execution_count": len(history) + 1,
                "history": history,
            }
            write_event_execution_ledger(
                storage_root=self.storage_root,
                trade_date=day,
                payload={
                    "trade_date": day,
                    "updated_at": observed_at.isoformat(),
                    "events": ledger_events,
                },
            )
        return {
            "trade_date": day,
            "observed_at": observed_at.isoformat(),
            "created_count": created_count,
            "reused_count": reused_count,
            "events": results,
        }

    def _run_event(
        self,
        *,
        event: EventSnapshot,
        observation_hash: str,
        observed_at: datetime,
        record_task_run: bool,
    ) -> dict[str, Any]:
        processing_started = perf_counter()
        quality_gate = _read_quality_gate(storage_root=self.storage_root, trade_date=event.trade_date)
        status = event_status(event=event, quality_gate=quality_gate)
        level = evidence_level(event)
        strategy = build_trading_strategy(event=event, evidence_level=level)
        event_dir = self.storage_root / "event_sla" / event.trade_date / event.event_id / observation_hash[:12]
        event_dir.mkdir(parents=True, exist_ok=True)
        artifacts, sla = self._write_outputs(
            event=event,
            observation_hash=observation_hash,
            event_dir=event_dir,
            status=status,
            observed_at=observed_at,
            strategy=strategy,
            quality_gate=quality_gate,
            processing_started=processing_started,
        )
        task_run_id = None
        if record_task_run:
            task_run_id = _record_event_task(event=event, status=status, artifacts=artifacts)
        return {
            "event_id": event.event_id,
            "event_hash": event.event_hash,
            "observation_hash": observation_hash,
            "source_key": event.source_key,
            "status": status,
            "execution_mode": "executed",
            "evidence_level": level,
            "artifacts": artifacts.to_dict(),
            "task_run_id": task_run_id,
            "sla": sla,
        }

    def _write_outputs(
        self,
        *,
        event: EventSnapshot,
        observation_hash: str,
        event_dir: Path,
        status: str,
        observed_at: datetime,
        strategy: dict[str, Any],
        quality_gate: dict[str, Any] | None,
        processing_started: float,
    ) -> tuple[EventSlaArtifacts, dict[str, Any]]:
        event_snapshot_path = event_dir / "event_snapshot.json"
        analysis_report_path = event_dir / "analysis_report.md"
        trading_strategy_path = event_dir / "trading_strategy.md"
        trading_strategy_json_path = event_dir / "trading_strategy.json"
        notification_request_path = event_dir / "notification_request.json"
        live_strategy_recompute_request_path = event_dir / "live_strategy_recompute_request.json"
        sla_trace_path = event_dir / "sla_trace.json"

        artifacts = EventSlaArtifacts(
            event_snapshot_path=rel(event_snapshot_path, self.storage_root),
            analysis_report_path=rel(analysis_report_path, self.storage_root),
            trading_strategy_path=rel(trading_strategy_path, self.storage_root),
            trading_strategy_json_path=rel(trading_strategy_json_path, self.storage_root),
            notification_request_path=rel(notification_request_path, self.storage_root),
            live_strategy_recompute_request_path=rel(live_strategy_recompute_request_path, self.storage_root),
            sla_trace_path=rel(sla_trace_path, self.storage_root),
        )
        processing_duration_minutes = max(0.0, (perf_counter() - processing_started) / 60)
        completed_at = observed_at + timedelta(minutes=processing_duration_minutes)
        sla = _sla_metrics(event=event, analysis_started_at=observed_at, completed_at=completed_at)
        analysis_report = build_analysis_report(event=event, status=status, strategy=strategy, quality_gate=quality_gate)
        notification_request = build_notification_request(
            event=event,
            status=status,
            sla=sla,
            analysis_report_path=artifacts.analysis_report_path,
        )
        recompute_request = build_live_strategy_recompute_request(
            event=event,
            observation_hash=observation_hash,
            evidence_level=evidence_level(event),
            event_status=status,
            quality_gate=quality_gate,
            created_at=observed_at.isoformat(),
        )
        trace = build_sla_trace(
            event=event,
            status=status,
            sla=sla,
            artifacts=artifacts.to_dict(),
        )

        _write_json(event_snapshot_path, {**event.to_dict(), "observation_hash": observation_hash})
        analysis_report_path.write_text(analysis_report, encoding="utf-8")
        trading_strategy_path.write_text(render_strategy_markdown(strategy), encoding="utf-8")
        _write_json(trading_strategy_json_path, strategy)
        _write_json(notification_request_path, notification_request)
        _write_json(live_strategy_recompute_request_path, recompute_request)
        _write_json(sla_trace_path, trace)
        return artifacts, sla


def run_event_sla_pipeline(
    *,
    storage_root: Path | str = "storage",
    trade_date: str | None = None,
    observed_at: datetime | None = None,
    source_types: tuple[str, ...] = ("jin10", "cme"),
    record_task_run: bool = True,
) -> dict[str, Any]:
    return EventSlaOrchestrator(storage_root=storage_root).run(
        trade_date=trade_date,
        observed_at=observed_at,
        source_types=source_types,
        record_task_run=record_task_run,
    )


def _record_event_task(*, event: EventSnapshot, status: str, artifacts: EventSlaArtifacts) -> str | None:
    with record_task(task_type="event_sla_analysis", task_name="Event SLA Analysis", trade_date=event.trade_date) as recorder:
        step_statuses = event_step_statuses(event=event, status=status)
        step_outcomes = event_step_outcomes(event=event, status=status)
        for step_name in EVENT_SLA_STEP_NAMES:
            recorder.step(
                step_name,
                status=step_statuses[step_name],
                stage="event_sla",
                task_kind="event_sla_analysis",
                source_refs=[
                    {
                        "source": event.source_key,
                        "source_ref": f"event:{event.event_id}",
                        "data_date": event.trade_date,
                    }
                ],
                output_refs=_output_refs_for_step(
                    step_name,
                    event=event,
                    artifacts=artifacts,
                    event_status=status,
                    step_status=step_statuses[step_name],
                    execution_mode=step_outcomes[step_name]["execution_mode"],
                ),
            )
        return recorder.run_id()


def _output_refs_for_step(
    step_name: str,
    *,
    event: EventSnapshot,
    artifacts: EventSlaArtifacts,
    event_status: str,
    step_status: str,
    execution_mode: str,
) -> list[dict[str, Any]]:
    if step_name == "collect_raw":
        refs = event.raw_refs
    elif step_name == "parse_content":
        refs = event.parsed_refs
    else:
        mapping: dict[str, list[dict[str, str]]] = {
            "create_event_snapshot": [
                {"artifact_type": "structured_json", "path": artifacts.event_snapshot_path}
            ],
            "build_analysis_conclusion": [
                {"artifact_type": "analysis_md", "path": artifacts.analysis_report_path}
            ],
            "build_trading_strategy": [
                {"artifact_type": "analysis_md", "path": artifacts.trading_strategy_path},
                {"artifact_type": "structured_json", "path": artifacts.trading_strategy_json_path},
            ],
            "write_live_strategy_recompute_request": [
                {
                    "artifact_type": "live_strategy_recompute_request",
                    "path": artifacts.live_strategy_recompute_request_path,
                }
            ],
            "build_sla_report": [
                {"artifact_type": "structured_json", "path": artifacts.sla_trace_path}
            ],
            "write_notification_request": [
                {"artifact_type": "structured_json", "path": artifacts.notification_request_path}
            ],
        }
        refs = mapping.get(step_name, [])
    metadata = _artifact_usage_metadata(
        step_name=step_name,
        event=event,
        event_status=event_status,
        step_status=step_status,
        execution_mode=execution_mode,
    )
    return [{**item, **metadata} for item in refs]


def _artifact_usage_metadata(
    *,
    step_name: str,
    event: EventSnapshot,
    event_status: str,
    step_status: str,
    execution_mode: str,
) -> dict[str, Any]:
    if execution_mode == "reused_existing_artifact":
        return {
            "quality_status": "reused",
            "usable_for": ["source_evidence"],
            "blocked_for": [],
            "execution_mode": execution_mode,
        }
    if step_name == "build_trading_strategy":
        quality_status = "observation_only"
        usable_for = ["observation"]
        blocked_for = ["recompute_authority", "direct_execution"]
    elif step_name == "write_live_strategy_recompute_request":
        quality_status = "request_only"
        usable_for = ["recompute_resolution"]
        blocked_for = ["direct_execution", "strategy_freeze"]
    elif step_name == "build_analysis_conclusion" and event_status != "success":
        quality_status = "degraded" if event_status == "partial_success" else "blocked_output"
        usable_for = ["observation"]
        blocked_for = ["full_analysis"]
    elif step_name in {"build_sla_report", "record_sla_result"}:
        quality_status = "success"
        usable_for = ["audit"]
        blocked_for = []
    elif step_name == "write_notification_request":
        quality_status = "success"
        usable_for = ["notification"]
        blocked_for = []
    else:
        quality_status = "success"
        usable_for = ["observation"]
        blocked_for = []
    return {
        "quality_status": quality_status,
        "usable_for": usable_for,
        "blocked_for": blocked_for,
        "execution_mode": execution_mode,
    }


def _event_observation_hash(event: EventSnapshot) -> str:
    payload = {
        "event_hash": event.event_hash,
        "raw_refs": event.raw_refs,
        "parsed_refs": event.parsed_refs,
        "output_refs": event.output_refs,
        "content_access": event.content_access,
        "payload": event.payload,
    }
    return stable_event_hash(json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str))


def _can_reuse_event(*, previous: Any, observation_hash: str, storage_root: Path) -> bool:
    if not isinstance(previous, dict) or previous.get("observation_hash") != observation_hash:
        return False
    artifacts = previous.get("artifacts")
    if not isinstance(artifacts, dict) or not artifacts:
        return False
    return all(isinstance(path, str) and (storage_root / path).is_file() for path in artifacts.values())


def _reused_event_result(*, event: EventSnapshot, previous: dict[str, Any]) -> dict[str, Any]:
    return {
        "event_id": event.event_id,
        "event_hash": event.event_hash,
        "observation_hash": previous.get("observation_hash"),
        "source_key": event.source_key,
        "status": previous.get("status"),
        "execution_mode": "reused",
        "evidence_level": evidence_level(event),
        "artifacts": previous.get("artifacts"),
        "task_run_id": None,
        "source_task_run_id": previous.get("task_run_id"),
        "sla": {
            key: previous.get(key)
            for key in (
                "published_at",
                "first_seen_at",
                "detected_at",
                "analysis_started_at",
                "completed_at",
            )
        },
    }


def _execution_history(previous: Any) -> list[dict[str, Any]]:
    if not isinstance(previous, dict):
        return []
    history = previous.get("history") if isinstance(previous.get("history"), list) else []
    prior_execution = {
        key: previous.get(key)
        for key in (
            "event_hash",
            "observation_hash",
            "status",
            "artifacts",
            "task_run_id",
            "published_at",
            "first_seen_at",
            "detected_at",
            "analysis_started_at",
            "completed_at",
        )
    }
    return [*history, prior_execution]


def _read_quality_gate(*, storage_root: Path, trade_date: str) -> dict[str, Any] | None:
    path = storage_root / "monitoring" / trade_date / "downstream_readiness.json"
    payload = read_json(path)
    return payload or None


def _find_previous_event(
    *,
    ledger_events: dict[str, Any],
    event: EventSnapshot,
) -> tuple[str | None, dict[str, Any] | None]:
    direct = ledger_events.get(event.event_id)
    if isinstance(direct, dict):
        return event.event_id, direct
    legacy_prefixes = [f"{event.event_id}_"]
    if event.source_key == "cme_gold_options_bulletin":
        legacy_prefixes.append(f"{event.source_key}_{event.trade_date}_")
    for key, value in ledger_events.items():
        if isinstance(value, dict) and any(str(key).startswith(prefix) for prefix in legacy_prefixes):
            return str(key), value
    return None, None


def _sla_metrics(
    *,
    event: EventSnapshot,
    analysis_started_at: datetime,
    completed_at: datetime,
) -> dict[str, Any]:
    detected_at = _parse_datetime(event.detected_at) or analysis_started_at
    first_seen_at = _parse_datetime(event.first_seen_at) or detected_at
    published_at = _parse_datetime(event.published_at) or first_seen_at
    detection_lag = _minutes_between(published_at, detected_at)
    processing_duration = _minutes_between(analysis_started_at, completed_at)
    end_to_end = _minutes_between(published_at, completed_at)
    return {
        "published_at": published_at.isoformat(),
        "first_seen_at": first_seen_at.isoformat(),
        "detected_at": detected_at.isoformat(),
        "analysis_started_at": analysis_started_at.isoformat(),
        "completed_at": completed_at.isoformat(),
        "detection_lag_minutes": detection_lag,
        "processing_duration_minutes": processing_duration,
        "end_to_end_sla_minutes": end_to_end,
        "elapsed_minutes": end_to_end,
    }


def _parse_datetime(value: str | None) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _minutes_between(start: datetime, end: datetime) -> float:
    return max(0.0, (end - start).total_seconds() / 60)


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def official_intraday_events(rows, cutoff):
    """Select confirmed, timed releases from US agencies; date-only items have no trading clock."""
    import re

    from apps.analysis.strategy.intraday_v1.models import utc

    releases = re.compile(
        r"\b(CPI|PPI|NFP|FOMC|PCE|GDP|consumer price index|producer price index|"
        r"nonfarm payrolls?|employment situation|retail sales|gross domestic product|"
        r"personal income and outlays|federal open market committee)\b",
        re.I,
    )
    sources = {
        "bls_calendar",
        "bea_calendar",
        "fred_calendar",
        "fomc_calendar",
        "census_calendar",
        "bls",
        "bea",
        "census",
        "federal_reserve",
        "fred_release_calendar",
    }
    events = []
    for row in rows:
        source_keys = {row.get("source_key"), *(ref.get("source_key") for ref in row.get("source_refs", []))}
        at = row.get("event_time") or row.get("scheduled_at")
        if (
            not at
            or not sources.intersection(source_keys)
            or row.get("country", row.get("source_country", "US")) not in {"US", "USA", "United States"}
            or row.get("verification_status") != "official_confirmed"
            or row.get("event_status", "scheduled") != "scheduled"
            or row.get("time_precision", "datetime") != "datetime"
            or row.get("time_status", "available") != "available"
            or not releases.search((row.get("title", "") + " " + row.get("event_type", "")).replace("_", " "))
        ):
            continue
        if row.get("available_at") is None or utc(row["available_at"]) > cutoff:
            continue
        events.append(
            dict(
                event_time=utc(at),
                available_at=utc(row["available_at"]),
                title=row.get("title"),
                event_id=row.get("event_id"),
                source_key=sorted(sources.intersection(source_keys))[0],
                verification_status="official_confirmed",
            )
        )
    return sorted(events, key=lambda row: (row["event_time"], row["title"] or ""))


def _archived_release_times(path, source):
    """Recover only explicit release clocks from the immutable calendar source."""
    from apps.collectors.news.bls import _parse_ics_datetime, _parse_ics_events
    from apps.analysis.strategy.intraday_v1.models import utc

    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if payload["source_key"] != source:
        raise ValueError("calendar archive source mismatch")
    if source == "bls_calendar":
        pairs = [
            (item.get("SUMMARY"), _parse_ics_datetime(item["DTSTART"], item.get("DTSTART_TZID")))
            for item in _parse_ics_events(payload["ics"])
            if "T" in item.get("DTSTART", "") and (item.get("DTSTART_TZID") or item["DTSTART"].endswith("Z"))
        ]
    else:
        pairs = [
            (title, stamp)
            for title, release in payload["payload"].items()
            if title != "file_last_updated"  # BEA file metadata, never a release clock.
            for stamp in release.get("release_dates", [])
            if isinstance(stamp, str) and "T" in stamp
        ]
    times = {}
    for title, stamp in pairs:
        if not stamp:
            continue
        at = datetime.fromisoformat(stamp)
        if at.utcoffset() is not None:
            times.setdefault((title, utc(at).date().isoformat()), set()).add(utc(at))
    return times


def _with_release_clock(row, root, archives):
    if row.get("event_time") or row["event_status"] != "scheduled":
        return row
    clocks = set()
    for ref in row["source_refs"]:
        source = ref.get("source_key")
        if source not in {"bls_calendar", "bea_calendar"} or not ref.get("raw_path"):
            continue
        path = (root / ref["raw_path"]).resolve()
        if not path.is_relative_to(root):
            raise ValueError("calendar archive is outside configured storage")
        key = (path, source)
        if key not in archives:
            archives[key] = _archived_release_times(path, source)
        clocks.update(archives[key].get((row["title"], row["start_date"]), ()))
    if len(clocks) == 1:
        return {**row, "event_time": clocks.pop(), "time_precision": "datetime", "time_status": "available"}
    return row


def read_intraday_major_events(db, cutoff, *, storage_root=None):
    from apps.runtime.storage_paths import configured_storage_root
    from database.models.calendar_results import CalendarPublicationEvent as Pub, CalendarResult
    from database.queries.calendar_results import calendar_publications, get_latest_calendar_read_model

    publication = db.scalar(
        calendar_publications()
        .where(Pub.requested_at <= cutoff, Pub.business_date <= cutoff.astimezone(ZoneInfo("Asia/Shanghai")).date())
        .order_by(Pub.business_date.desc(), Pub.requested_at.desc(), Pub.event_seq.desc())
        .limit(1)
    )
    if publication is None or publication.status != "ready":
        return []
    result = db.get(CalendarResult, publication.result_id)
    if result is None or max(result.as_of, result.persisted_at) > cutoff:
        return []
    payload = get_latest_calendar_read_model(
        db, business_date=publication.business_date, request_id=publication.request_id
    )
    if payload.get("publication_event_seq") != publication.event_seq:
        return []
    available = max(publication.requested_at, result.as_of, result.persisted_at)
    root = (configured_storage_root() or Path(storage_root or "storage")).resolve()
    archives = {}
    events = [{**_with_release_clock(row, root, archives), "available_at": available} for row in payload["events"]]
    return official_intraday_events(events, cutoff)


def dispatch_intraday_event_batches(db, *, as_of, major_events=None, storage_root=None, **readers):
    """One event-phase batch per release instant, also when multiple indicators publish together."""
    from apps.analysis.strategy.intraday_v1.clock_and_day import evaluate_event_window
    from apps.analysis.strategy.intraday_v1.models import utc
    from apps.worker.pipelines.intraday_plan_pipeline import EventBarPending, run_intraday_plan_batch

    cutoff = utc(as_of)
    events = (
        read_intraday_major_events(db, cutoff, storage_root=storage_root)
        if major_events is None
        else official_intraday_events(major_events, cutoff)
    )
    window = evaluate_event_window(cutoff, events)
    if window.slot_code is None:
        return {"status": "not_due"}
    try:
        batch = run_intraday_plan_batch(db, as_of=cutoff, slot_code=window.slot_code, major_events=events, **readers)
    except EventBarPending:
        return {"status": "awaiting_event_bar", "event_at": window.event.event_at.isoformat()}
    return {"status": "ready", "batch_id": batch.batch_id, "slot_code": batch.slot_code}
