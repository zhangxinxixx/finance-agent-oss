"""Read Grok collection receipts and committed news warehouse facts."""

import json
from datetime import UTC, datetime
from heapq import nlargest
from typing import NamedTuple

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from apps.collectors.news.grok_bot import (
    DEFAULT_CONTENT_KIND,
    VALID_CONTENT_KINDS,
    _article_domain,
    _text,
)
from apps.collectors.news.grok_chinese import GrokTranslationRequired, display_text
from database.models.task import TaskStep
from database.models.warehouse import LoadBatch, SourceDimension
from database.models.warehouse_news import NewsItemContext
from database.models.warehouse_sources import NewsItemFact


def _loaded_grok_facts(*columns):
    fact = NewsItemFact
    return select(*columns).select_from(fact).join(LoadBatch, LoadBatch.id == fact.batch_id).where(
        fact.source_key == "grok_bot",
        LoadBatch.dataset == "news-items",
        LoadBatch.producer_run_id == fact.producer_run_id,
        LoadBatch.status == "loaded",
        LoadBatch.rejected == 0,
        LoadBatch.error_code.is_(None),
    )


def _displayable_chinese(value: str | None) -> bool:
    if not value or not value.strip():
        return False
    try:
        display_text(value, None, "text")
    except GrokTranslationRequired:
        return False
    return True


def list_grok_alerts(db: Session, *, limit: int, content_kind: str | None = None) -> list[dict]:
    if content_kind is not None and content_kind not in VALID_CONTENT_KINDS:
        raise ValueError("invalid content_kind")
    fact = NewsItemFact
    # At equal source times, a retranslation of an older delivery cannot supersede a later delivery.
    first_delivery_id = func.min(fact.id).over(partition_by=(fact.duplicate_key, fact.raw_path, fact.fetched_at))
    loaded = (
        _loaded_grok_facts(
            fact.id.label("fact_id"), fact.duplicate_key, fact.fetched_at,
            case((fact.raw_path.is_(None), fact.id), else_=first_delivery_id).label("delivery_order"),
        )
        .subquery()
    )
    ranked = select(
        loaded.c.fact_id,
        func.row_number().over(
            partition_by=loaded.c.duplicate_key,
            order_by=(loaded.c.fetched_at.desc(), loaded.c.delivery_order.desc(), loaded.c.fact_id.desc()),
        ).label("revision"),
    ).subquery()
    statement = (
        select(
            fact.duplicate_key.label("id"),
            fact.title,
            fact.url,
            NewsItemContext.publisher,
            fact.published_at,
            fact.summary,
            NewsItemContext.candidate_scope,
        )
        .join(ranked, ranked.c.fact_id == fact.id)
        .join(NewsItemContext, NewsItemContext.news_fact_id == fact.id)
        .where(ranked.c.revision == 1, fact.published_at.is_not(None))
    )
    if content_kind == "event":
        statement = statement.where(
            or_(NewsItemContext.candidate_scope == "event", NewsItemContext.candidate_scope.is_(None))
        )
    elif content_kind == "institutional_view":
        statement = statement.where(NewsItemContext.candidate_scope == "institutional_view")
    statement = (
        statement
        .order_by(fact.published_at.desc(), fact.duplicate_key)
        .execution_options(autoflush=False, yield_per=limit)
    )
    alerts = []
    # Stream one result set so invalid links neither consume the requested
    # slots nor bring back an older revision of the same lead.
    with db.execute(statement) as rows:
        for row in rows.mappings():
            try:
                _article_domain(row["url"])
            except ValueError:
                continue
            alert = dict(row)
            scope = alert.pop("candidate_scope", None)
            alert["content_kind"] = scope if scope in VALID_CONTENT_KINDS else DEFAULT_CONTENT_KIND
            if not _displayable_chinese(alert["summary"]):
                del alert["summary"]
            alerts.append(alert)
            if len(alerts) == limit:
                break
    return alerts


class _PendingDelivery(NamedTuple):
    fetched_at: datetime
    published_at: datetime
    url: str


def _receipt_time(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
        return stamp.astimezone(UTC) if stamp.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def _pending_source_refs(db: Session):
    # Both columns are JSON text. Filter candidate steps in one pass before decoding.
    marker = '"pending_items"'
    direct = TaskStep.source_refs
    summary = case((TaskStep.name == "news_collect", TaskStep.output_json)).label("summary")
    statement = select(direct, summary).where(
        TaskStep.name.in_(("grok_bot", "news_collect")),
        direct.contains(marker, autoescape=True) | summary.contains(marker, autoescape=True),
    ).execution_options(autoflush=False, yield_per=100)
    with db.execute(statement) as rows:
        for row in rows.mappings():
            for column, payload in row.items():
                if not payload or marker not in payload:
                    continue
                try:
                    data = json.loads(payload)
                except (ValueError, RecursionError):
                    continue
                if column == "summary":
                    data = data.get("source_refs") if isinstance(data, dict) else None
                if isinstance(data, list):
                    yield from (ref for ref in data if isinstance(ref, dict) and ref.get("source_key") == "grok_bot")


def _latest_pending_deliveries(db: Session) -> dict[str, _PendingDelivery]:
    latest = {}
    for ref in _pending_source_refs(db):
        fetched_at = _receipt_time(ref.get("fetched_at"))
        items = ref.get("pending_items")
        if fetched_at is None or not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            published_at = _receipt_time(item.get("published_at"))
            if published_at is None:
                continue
            try:
                key = _text(item.get("id"), "id", 255)
                url = _text(item.get("url"), "url", 2083)
                _article_domain(url)
            except ValueError:
                continue
            delivery = _PendingDelivery(fetched_at, published_at, url)
            if key not in latest or delivery > latest[key]:
                latest[key] = delivery
    return latest


def list_pending_grok_translations(db: Session, *, limit: int) -> list[dict]:
    pending = _latest_pending_deliveries(db)
    ids = list(pending)
    fact = NewsItemFact
    # Use the indexed source and fetch time to read only potentially resolving revisions.
    grok_id = select(SourceDimension.id).where(SourceDimension.source_key == "grok_bot").scalar_subquery()
    facts = (
        _loaded_grok_facts(fact.duplicate_key, fact.fetched_at, fact.title, fact.summary, NewsItemContext.publisher)
        .join(NewsItemContext, NewsItemContext.news_fact_id == fact.id)
        .where(fact.source_id == grok_id, fact.published_at.is_not(None))
        .execution_options(autoflush=False, yield_per=100)
    )
    for offset in range(0, len(ids), 500):
        group = ids[offset:offset + 500]
        earliest = min(pending[key].fetched_at for key in group)
        with db.execute(facts.where(fact.duplicate_key.in_(group), fact.fetched_at >= earliest)) as rows:
            for key, fetched_at, title, summary, publisher in rows:
                delivery = pending.get(key)
                if delivery and fetched_at >= delivery.fetched_at and (
                    _displayable_chinese(title) and _displayable_chinese(publisher)
                    and (not summary or _displayable_chinese(summary))
                ):
                    del pending[key]
    newest = nlargest(limit, pending, key=lambda key: (pending[key].published_at, key))
    return [{"id": key, "url": pending[key].url, "published_at": pending[key].published_at} for key in newest]
