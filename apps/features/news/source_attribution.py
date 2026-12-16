"""Publisher attribution for frozen news evidence and historical read projections."""

from __future__ import annotations

from typing import Any
from urllib.parse import urlsplit

MODEL_DISCOVERY_SOURCES = {"grok_bot", "llm_web_search"}
_DISCOVERY_HOST = "news.google.com"


def _web_host(url: Any) -> str | None:
    if not isinstance(url, str):
        return None
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return None
    if parts.scheme not in {"http", "https"} or not host or parts.username or parts.password:
        return None
    return host.lower().removeprefix("www.")


def evidence_url(value: Any) -> str | None:
    return value if _web_host(value) else None


def _article_host(url: Any) -> str | None:
    host = _web_host(url)
    if not host or host == _DISCOVERY_HOST:
        return None
    parts = urlsplit(url)
    return host if parts.path.strip("/") or parts.query else None


def original_article_url(value: Any) -> str | None:
    """Publisher homepages and discovery feeds are not original articles."""
    return value if _article_host(value) else None


def is_linked_republication(ref: dict, *, article_url: Any) -> bool:
    if ref.get("is_republication") is not True:
        return False
    original = ref.get("original_url")
    return bool(
        _article_host(original) and _article_host(article_url)
        and original.split("#", 1)[0] != article_url.split("#", 1)[0]
    )


def independent_source_host(ref: dict[str, Any]) -> str | None:
    """Identify a direct source that can participate in event verification."""
    if (
        not ref.get("source_type") or ref.get("reference_only")
        or ref.get("source") in MODEL_DISCOVERY_SOURCES
        or ref.get("is_republication") is True
    ):
        return None
    host = _article_host(ref.get("url"))
    original_host = _article_host(ref.get("original_url"))
    if original_host and original_host != host:
        return None
    return host


def independent_origin_count(refs: list[dict]) -> int | None:
    """Count identified origins, including original articles linked by reprints or leads."""
    origins = set()
    for ref in refs:
        if not isinstance(ref, dict) or ref.get("source") in MODEL_DISCOVERY_SOURCES:
            continue
        # A cited original can identify its publisher without being a vote.
        # independent_source_host still excludes all reference-only links.
        if origin := _article_host(ref.get("original_url")) or independent_source_host(ref):
            origins.add(origin)
    return len(origins) if origins else None


def verification_profile(refs: list[dict[str, Any]]) -> dict[str, Any]:
    """Evaluate refs belonging to one event, before merging display-only related events."""
    refs = [ref for ref in refs if not ref.get("reference_only")]
    evidence = [(host, ref) for ref in refs if (host := independent_source_host(ref))]
    sources = {host for host, _ in evidence}
    authoritative = {
        host for host, ref in evidence
        if ref.get("source_type") in {"wire", "wire_public_candidate"} or ref.get("authorized_wire")
    }
    status = "single_source"
    if not evidence:
        reprints = bool(refs) and all(ref.get("is_republication") is True for ref in refs)
        status, reason = "unverified", "republication_only" if reprints else "discovery_only"
    elif any(
        ref.get("source_type") == "official" or ref.get("verification_status") == "official_confirmed"
        for _, ref in evidence
    ):
        status, reason = "official_confirmed", "official_source_present"
    elif all(ref.get("source_type") == "local_media" for _, ref in evidence):
        status, reason = "unverified", "local_media_only"
    elif len(sources) >= 2 and authoritative:
        status, reason = "multi_source", "cross_domain_with_authoritative_candidate"
    elif len(sources) >= 3:
        status, reason = "multi_source", "three_independent_sources"
    elif len(sources) >= 2:
        reason = "cross_domain_but_low_trust_only"
    elif len(evidence) >= 2:
        reason = "same_domain_reposts"
    else:
        reason = "single_independent_source"
    return {
        "status": status,
        "reason": reason,
        "independent_source_count": len(sources) or None,
        "independent_domain_count": len(sources) or None,
        "authoritative_source_count": len(authoritative),
    }


def republication_count(refs: list[dict]) -> int | None:
    """Count explicitly identified republications; a discovery link is not a reprint."""
    reprints = {
        ref["url"] for ref in refs
        if is_linked_republication(ref, article_url=ref.get("url"))
    }
    if reprints:
        return len(reprints)
    if refs and all(ref.get("is_republication") is False for ref in refs):
        return 0
    return None
