"""Attach reviewed external evidence without making URLs supplied in a note executable."""

from datetime import date, datetime
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from apps.runtime.immutable_artifact import ImmutableArtifactItem, write_immutable_artifact_bundle


def verified_notes(path: Path | None, week_end: date, cutoff: datetime, storage: Path, *, write=False):
    if path is None:
        return []
    notes = json.loads(path.read_bytes())
    if notes["week_end"] != str(week_end) or not isinstance(notes["items"], list):
        raise ValueError("evidence belongs to a different week")
    facts, raw_files = [], {}
    seen = set()
    for item in notes["items"]:
        keys = {"key", "kind", "label", "date", "fact", "url", "sha256", "retrieved_at"}
        if set(item) != keys or any(not isinstance(s, str) or not s.strip() for s in item.values()):
            raise ValueError("missing evidence fields")
        digest = item["sha256"]
        if not re.fullmatch("[a-f0-9]{64}", digest) or item["key"] in seen:
            raise ValueError("invalid or duplicate evidence identity")
        seen.add(item["key"])
        url = urlsplit(item["url"])
        fetched = datetime.fromisoformat(item["retrieved_at"])
        if (
            item["kind"] not in {"official", "news", "institution", "comparison"}
            or url.scheme != "https"
            or not url.hostname
            or url.username
            or url.password
            or re.search(r"[\s()<>]", item["url"])
            or any("\n" in x or "\r" in x for x in item.values())
        ):
            raise ValueError("invalid evidence type or source")
        if not fetched.tzinfo or fetched > cutoff or date.fromisoformat(item["date"]) > fetched.date():
            raise ValueError("evidence outside the research cutoff")
        source = path.parent / digest
        if source.is_symlink() or sha256(raw := source.read_bytes()).hexdigest() != digest:
            raise ValueError("evidence file digest mismatch")
        relative = Path("raw/research_weekly") / str(week_end) / digest
        raw_files[digest] = ImmutableArtifactItem(storage / relative, raw, "binary")
        facts.append({**item, "raw_path": str(relative)})
    if write:
        write_immutable_artifact_bundle(list(raw_files.values()), storage_root=storage)
    return facts
