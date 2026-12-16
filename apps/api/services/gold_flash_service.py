"""Read the freshest published news edition and age out individual articles."""
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from apps.api.services._storage import report_storage_root


def get_gold_flash(*, root: Path | None = None, now: datetime | None = None) -> dict:
    now = now or datetime.now(UTC)
    base = (root or report_storage_root()) / "features/news"
    empty = {"status": "unavailable", "run_id": None, "as_of": None, "editor_status": None, "sources": [], "items": []}
    if not base.is_dir():
        return empty
    cutoff = now - timedelta(days=1)
    newest = None
    newest_time = None
    last_completed = None
    completed_time = None
    for directory in sorted(base.iterdir(), reverse=True):
        if not directory.is_dir() or directory.name > now.date().isoformat():
            continue
        # A run may start on one UTC date and publish after midnight.
        if newest and directory.name < cutoff.date().isoformat():
            break
        for path in directory.glob("*/gold_flash.json"):
            snapshot = json.loads(path.read_text(encoding="utf-8"))
            snapshot.pop("headline_translations", None)  # Only the event reader needs this batch's titles.
            stamp = datetime.fromisoformat(snapshot["as_of"])
            if stamp <= now and (newest_time is None or stamp > newest_time):
                newest, newest_time = snapshot, stamp
            if (cutoff <= stamp <= now and snapshot["editor_status"] != "unavailable"
                    and (completed_time is None or stamp > completed_time)):
                last_completed, completed_time = snapshot, stamp
        if newest and newest_time < cutoff:
            break
    if newest is None:
        return empty
    if newest_time < cutoff:
        return {**newest, "status": "stale", "items": []}
    items = [item for item in newest["items"] if cutoff <= datetime.fromisoformat(item["published_at"]) <= now]
    status = "available" if items else "empty"
    if newest["editor_status"] == "unavailable":
        status = "partial"
        if not items and last_completed is not None:
            usable = [item for item in last_completed["items"]
                      if cutoff <= datetime.fromisoformat(item["published_at"]) <= now]
            if usable:
                return {**last_completed, "items": usable, "status": status,
                        "last_attempt": {"run_id": newest["run_id"], "as_of": newest["as_of"],
                                         "editor_status": newest["editor_status"]}}
    return {**newest, "items": items, "status": status}
