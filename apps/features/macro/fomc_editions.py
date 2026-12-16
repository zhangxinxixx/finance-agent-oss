"""Read immutable FOMC research editions by their knowledge cutoff."""
import json
from datetime import datetime
from pathlib import Path


def latest_fomc_brief(root: Path, cutoff: datetime, *, meeting_date=None, premeeting=False):
    base = root / "features" / "fomc_briefs"
    if not base.is_dir():
        return None
    directories = [base / str(meeting_date)] if meeting_date else sorted(base.iterdir(), reverse=True)
    for directory in directories:
        editions = []
        for path in directory.glob("*.json"):
            doc = json.loads(path.read_text(encoding="utf-8"))
            at = datetime.fromisoformat(doc["as_of"])
            if at <= cutoff and (not premeeting or doc["phase"] == "premeeting"):
                editions.append((at, doc))
        if editions:
            return max(editions, key=lambda row: row[0])[1]
    return None
