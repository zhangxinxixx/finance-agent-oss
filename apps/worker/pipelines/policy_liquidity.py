"""Explicit policy research run. Warehouse access is read-only, reports are versioned locally."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from apps.collectors.research.policy_liquidity import capture, replay
from apps.features.research.policy_events import policy_events
from apps.features.research.policy_liquidity import monitor
from apps.llm.audit import canonical_sha256
from apps.parsers.research.policy_liquidity import ET
from apps.parsers.research.policy_sources import decode
from apps.runtime.immutable_artifact import immutable_json_item, immutable_text_item, write_immutable_artifact_bundle
from apps.worker.market_risk_evidence import _warehouse_series
from apps.worker.policy_liquidity_evidence import KIND, folder, latest, read_version, version_for, weekly_context
from database.models.report import ReportItem
from database.models.warehouse import LoadBatch
from database.models.warehouse_sources import NewsItemFact


def warehouse(db, day, cutoff):
    packet = dict(series={}, sources={}, gaps=[], news_lead=None, macro_daily=None)
    _warehouse_series(
        db,
        day,
        cutoff,
        packet,
        groups=(
            ("fred", "IORB WRESBAL WTREGEN RRPONTSYD BAMLH0A0HYM2", False),
            ("treasury_rates", "DGS10 DFII10", False),
        ),
    )
    news = db.scalar(
        select(NewsItemFact)
        .join(LoadBatch, NewsItemFact.batch_id == LoadBatch.id)
        .where(
            NewsItemFact.title.ilike("%reserve management purchases%"),
            NewsItemFact.published_at.between(cutoff - timedelta(days=35), cutoff),
            NewsItemFact.fetched_at <= cutoff,
            LoadBatch.load_time <= cutoff,
            LoadBatch.status == "loaded",
        )
        .order_by(NewsItemFact.fetched_at, NewsItemFact.id)
        .limit(1)
    )
    if news:
        packet["news_lead"] = dict(
            id=news.id,
            batch_id=news.batch_id,
            version_sha256=news.version_sha256,
            source=news.source_key,
            url=news.url,
            title=news.title,
            published_at=news.published_at.isoformat(),
            fetched_at=news.fetched_at.isoformat(),
            status=news.verification_status,
        )
    report = db.scalar(
        select(ReportItem)
        .where(
            ReportItem.report_type == "gold_macro_daily",
            ReportItem.created_at <= cutoff,
            ReportItem.trade_date <= day,
        )
        .order_by(ReportItem.trade_date.desc(), ReportItem.created_at.desc(), ReportItem.report_id)
        .limit(1)
    )
    if report:
        meta = report.report_metadata
        packet["macro_daily"] = dict(
            report_id=report.report_id,
            cutoff=meta.get("analysis_cutoff"),
            input_id=(meta.get("input_snapshot_ids") or {}).get(KIND),
        )
    return packet


def build(root, inputs, cutoff, previous_version=None):
    day = cutoff.astimezone(ET).date()
    data, gaps = replay(root, inputs["manifest"], cutoff)
    sources = decode(data, inputs["manifest"], gaps)
    gaps.extend(inputs["warehouse"]["gaps"])
    report = monitor(sources, inputs["warehouse"]["series"], day, gaps)
    previous = read_version(root, previous_version) if previous_version else None
    if previous and datetime.fromisoformat(previous["as_of"]) >= cutoff:
        raise ValueError("prior policy snapshot must predate observations")
    events, heads = policy_events(report, sources, inputs, previous)
    return dict(
        schema=f"{KIND}.v1",
        as_of=cutoff.isoformat(),
        inputs=inputs,
        previous=previous_version,
        observations=sources,
        report=report,
        events=events,
        event_heads=heads,
    )


def _summary(record, version, action, root):
    report = record["report"]
    return dict(
        action=action,
        version=version,
        as_of=record["as_of"],
        status=report["status"],
        direction=report["direction"],
        sources=len(record["inputs"]["manifest"]["receipts"]),
        events=len(record["events"]),
        changes=sum(e["change_kind"] in {"new", "revision"} for e in record["events"]),
        gaps=report["gaps"],
        path=str(folder(root, version) / "analysis.md"),
        execution_ready=False,
        publish_allowed=False,
    )


def verify(root, version):
    from apps.renderer.markdown.policy_liquidity import render

    record = read_version(root, version)
    replayed = build(root, record["inputs"], datetime.fromisoformat(record["as_of"]), record["previous"])
    markdown = (folder(root, version) / "analysis.md").read_text()
    if replayed != record or render(weekly_context(record, version)) != markdown:
        raise ValueError("policy report does not reproduce from its inputs")
    return _summary(record, version, "verified", root)


def run(db, root, *, action, manifest=None, version=None):
    if action == "verify":
        version = version or latest(root, datetime.now(UTC))[0]
        if not version:
            raise ValueError("no policy snapshot to verify")
        return verify(root, version)
    if action not in {"preview", "refresh"}:
        raise ValueError("unsupported policy action")
    day = datetime.now(ET).date()
    if manifest is None:
        if action == "preview":
            from apps.collectors.research.policy_liquidity import official_urls

            return dict(
                action="preview",
                date=str(day),
                sources=official_urls(day),
                output=str(root / "features" / KIND),
                discovered_from_qra=["borrowing", "refund", "auctionplan", "buyplan", "prior_borrowing"],
            )
        manifest = capture(root, day)
    cutoff = datetime.now(UTC)
    inputs = dict(manifest=manifest, warehouse=warehouse(db, day, cutoff))
    prior, previous = latest(root, cutoff)
    if previous and canonical_sha256(inputs) == canonical_sha256(previous["inputs"]):
        return {**verify(root, prior), "action": "already_recorded"}
    record = build(root, inputs, cutoff, prior)
    uid = version_for(record)
    location = folder(root, uid)
    if action == "refresh":
        from apps.renderer.markdown.policy_liquidity import render

        markdown = render(weekly_context(record, uid))
        write_immutable_artifact_bundle(
            [
                immutable_json_item(location / "snapshot.json", record),
                immutable_text_item(location / "analysis.md", markdown),
            ],
            storage_root=root,
        )
    return _summary(record, uid, action, root)
