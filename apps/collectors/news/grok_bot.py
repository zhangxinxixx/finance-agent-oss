"""Collect supplemental gold/macro candidates from one explicitly supplied JSON export."""

from __future__ import annotations

import json
import os
import re
from dataclasses import replace
from datetime import UTC, datetime
from hashlib import sha256
from ipaddress import ip_address
from pathlib import Path

from pydantic import HttpUrl

from apps.collectors.news.base import NewsCollectionResult, RawNewsItem
from apps.collectors.news.grok_chinese import GrokTranslationRequired, display_text
from apps.runtime.immutable_artifact import ImmutableArtifactItem, immutable_json_item, write_immutable_artifact_bundle

SOURCE_KEY = "grok_bot"
FEED_KEY = "alerts"
VALID_CONTENT_KINDS = ("event", "institutional_view")
DEFAULT_CONTENT_KIND = "event"


def _reject_non_json_number(token: str) -> None:
    raise ValueError(f"{token} is not a JSON number")


def _content_kind(value: object) -> str:
    if value is None:
        return DEFAULT_CONTENT_KIND
    if not isinstance(value, str):
        raise ValueError("content_kind must be 'event' or 'institutional_view'")
    kind = value.strip()
    if kind not in VALID_CONTENT_KINDS:
        raise ValueError("content_kind must be 'event' or 'institutional_view'")
    return kind


def _text(value: object, field: str, limit: int) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string")
    text = value.strip()
    if not 0 < len(text) <= limit or "\x00" in text:
        raise ValueError(f"{field} must contain 1–{limit} characters without NUL")
    text.encode("utf-8")  # Reject unpaired surrogates before archiving parsed JSON or loading SQL text.
    return text


def _article_domain(url: str) -> str:
    if not re.fullmatch(r"https?://(?![/#?])[^\\\s\x00-\x1f\x7f]+", url, re.IGNORECASE):
        raise ValueError("url must be an absolute HTTP(S) article URL")
    try:
        parsed = HttpUrl(url)
    except ValueError as exc:
        raise ValueError("url has an invalid host or port") from exc
    host = (parsed.host or "").strip("[]").rstrip(".")
    try:
        address = ip_address(host)
        public_host = address.is_global and not (address.is_multicast or address.is_reserved)
    except ValueError:
        labels = host.split(".")
        public_host = (len(labels) >= 2 and
                       all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in labels)
                       and not host.endswith((".localhost", ".local", ".localdomain", ".internal", ".home.arpa",
                                              ".invalid", ".test", ".example", ".onion")))
    if not public_host or len(host) > 255 or parsed.username is not None or parsed.password is not None:
        raise ValueError("url must have a public host without credentials")
    return host


def _parse_alert(row: object, *, fetched_at: str, raw_path: str, parsed_path: str) -> RawNewsItem:
    if not isinstance(row, dict):
        raise ValueError("expected an alert object")
    title = _text(row.get("title"), "title", 1024)
    url = _text(row.get("url"), "url", 2083)
    domain = _article_domain(url)
    publisher = _text(row.get("publisher"), "publisher", 255)
    stamp = _text(row.get("published_at"), "published_at", 64)
    try:
        published = datetime.fromisoformat(stamp.removesuffix(" UTC") + "+00:00" if stamp.endswith(" UTC") else stamp)
        if published.tzinfo is None:
            raise ValueError
        published_at = published.astimezone(UTC).isoformat()
    except (ValueError, OverflowError) as exc:
        raise ValueError("published_at must be an ISO 8601 timestamp with a timezone") from exc
    summary = row.get("summary")
    if isinstance(summary, str) and not summary.strip():
        summary = None
    if summary is not None:
        summary = _text(summary, "summary", 4096)
        if summary.casefold() == title.casefold():
            summary = None
    content_kind = _content_kind(row.get("content_kind"))
    publication_id = sha256(f"{url}\n{published_at}".encode()).hexdigest()
    return RawNewsItem(
        source_key=SOURCE_KEY,
        source_name="Grok 黄金宏观情报采集员",
        source_type="supplemental",
        feed_key=FEED_KEY,
        title=title,
        url=url,
        domain=domain,
        published_at=published_at,
        fetched_at=fetched_at,
        summary=summary,
        verification_status="single_source",
        duplicate_key=f"news:{SOURCE_KEY}:{publication_id}",
        raw_path=raw_path,
        parsed_path=parsed_path,
        raw_payload={"publisher": publisher, "candidate_scope": content_kind},
    )


def _chinese_alert(item: RawNewsItem, row: dict) -> RawNewsItem:
    title = _text(display_text(item.title, row.get("title_zh"), "title"), "title", 1024)
    publisher = _text(display_text(item.raw_payload["publisher"], row.get("publisher_zh"), "publisher"), "publisher", 255)
    summary = item.summary
    if summary is not None:
        summary = _text(display_text(summary, row.get("summary_zh"), "summary"), "summary", 4096)
    return replace(item, title=title, summary=summary, raw_payload={**item.raw_payload, "publisher": publisher})


def _unavailable(ref: dict, code: str, reason: str) -> NewsCollectionResult:
    warning = f"{SOURCE_KEY} {code}: {reason}"
    ref.update(status="unavailable", reason_code=code, reason=reason, warning=warning)
    return NewsCollectionResult(
        source_key=SOURCE_KEY,
        status="unavailable",
        items=[],
        source_refs=[ref],
        unavailable_feeds=[FEED_KEY],
        warnings=[warning],
    )


def _source_ref(retrieved_date: str) -> dict:
    return {
        "source": SOURCE_KEY,
        "source_key": SOURCE_KEY,
        "source_ref": f"{SOURCE_KEY}:{FEED_KEY}",
        "source_type": "supplemental",
        "source_tier": "supplemental",
        "verification_status": "single_source",
        "retrieved_date": retrieved_date,
    }


def collect_grok_bot_alerts(
    *, retrieved_date: str, storage_root: Path, file_path: Path | None = None,
) -> NewsCollectionResult:
    ref = _source_ref(retrieved_date)
    configured = file_path or os.environ.get("GROK_ALERTS_FILE", "").strip()
    if not configured:
        return _unavailable(ref, "not_configured", "GROK_ALERTS_FILE is unset")
    export = Path(configured)
    try:
        if not export.is_file():
            return _unavailable(ref, "file_missing", "GROK_ALERTS_FILE does not point to a regular file")
        content = export.read_bytes()
    except OSError as exc:
        return _unavailable(ref, "read_failed", f"GROK_ALERTS_FILE: {exc.strerror}")

    return collect_grok_delivery(content, retrieved_date=retrieved_date, storage_root=storage_root)


def collect_grok_delivery(content: bytes, *, retrieved_date: str, storage_root: Path) -> NewsCollectionResult:
    ref = _source_ref(retrieved_date)
    # Content-address both layers so a retry (including the following day) reuses the exact evidence.
    name = f"news/{SOURCE_KEY}/{sha256(content).hexdigest()}.json"
    raw_path = f"raw/{name}"
    parsed_path = f"parsed/news/{SOURCE_KEY}-producer-zh-v2/{Path(name).name}"
    raw = storage_root / raw_path
    parsed = storage_root / parsed_path
    write_immutable_artifact_bundle([ImmutableArtifactItem(raw, content, "text")], storage_root=storage_root)
    # The first raw receipt supplies collection time. Its parsed copy survives raw retention.
    legacy_zh = storage_root / f"parsed/news/{SOURCE_KEY}-producer-zh" / Path(name).name
    prior = next((p for p in (parsed, legacy_zh) if p.exists()), storage_root / "parsed" / name)
    if prior.exists():
        fetched_at = json.loads(prior.read_bytes())["fetched_at"]
    else:
        fetched_at = datetime.fromtimestamp(raw.stat().st_mtime, UTC).isoformat()
    ref.update(raw_path=raw_path, fetched_at=fetched_at)
    try:
        payload = json.loads(content.decode("utf-8"), parse_constant=_reject_non_json_number)
        if not isinstance(payload, dict) or not isinstance(payload.get("alerts"), list):
            raise ValueError("expected an object containing an alerts array")
    except (ValueError, RecursionError) as exc:
        return _unavailable(ref, "invalid_payload", str(exc))

    by_publication: dict[str, RawNewsItem] = {}
    warnings = []
    pending = {}
    duplicates = 0
    for index, row in enumerate(payload["alerts"]):
        try:
            original = _parse_alert(row, fetched_at=fetched_at, raw_path=raw_path, parsed_path=parsed_path)
            item = _chinese_alert(original, row)
        except GrokTranslationRequired as exc:
            pending[original.duplicate_key] = {"id": original.duplicate_key, "url": original.url,
                                               "published_at": original.published_at}
            warnings.append(f"{SOURCE_KEY} alerts[{index}]: {exc}")
            continue
        except ValueError as exc:
            warnings.append(f"{SOURCE_KEY} alerts[{index}]: {exc}")
            continue
        duplicates += item.duplicate_key in by_publication
        by_publication[item.duplicate_key] = item
    items = list(by_publication.values())
    pending_items = [publication for key, publication in pending.items() if key not in by_publication]
    if duplicates:
        ref["duplicate_items"] = duplicates
    if pending_items:
        ref["pending_items"] = pending_items
    parsed_payload = {
        "source_key": SOURCE_KEY,
        "raw_path": raw_path,
        "fetched_at": fetched_at,
        "items": [item.to_dict() for item in items],
        "warnings": warnings,
    }
    write_immutable_artifact_bundle([immutable_json_item(parsed, parsed_payload)], storage_root=storage_root)
    ref.update(parsed_path=parsed_path, accepted_item_count=len(items), rejected_item_count=len(warnings))
    if warnings:
        status = "partial" if items else "unavailable"
        ref.update(status=status, reason_code="grok_translation_required" if pending_items else "invalid_alert",
                   pending_translations=len(pending_items), warning=warnings[0])
    elif items:
        status = "success"
        ref["status"] = "available"
    else:
        status = "empty"
        ref.update(status="empty", reason_code="no_items")
    return NewsCollectionResult(
        source_key=SOURCE_KEY,
        status=status,
        items=items,
        source_refs=[ref],
        unavailable_feeds=[FEED_KEY] if status == "unavailable" else [],
        warnings=warnings,
    )
