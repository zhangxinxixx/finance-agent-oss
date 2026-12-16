"""Preview the local startup refresh. Only --apply runs the due collectors."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from sqlalchemy.engine import make_url

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--storage-root", required=True, type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    from apps.runtime.storage_paths import configured_storage_root

    root = args.storage_root
    if not root.is_absolute() or not root.is_dir() or root.resolve() != configured_storage_root():
        parser.error("expected the configured absolute storage directory")
    db = make_url(os.environ["DATABASE_URL"])
    if (db.get_backend_name() != "postgresql" or db.host != "127.0.0.1" or db.port != 55432
            or not db.database or {"host", "hostaddr", "port", "service", "dbname"}.intersection(db.query)):
        parser.error("unexpected runtime database target")

    # Process-local overrides only. runtime.env can enable editorial LLMs for normal jobs.
    os.environ.update(no_proxy="127.0.0.1,localhost,::1", NEWS_WEB_SEARCH_FALLBACK_ENABLED="0",
                      FINANCE_AGENT_NEWS_EDITOR_ENABLED="0", FINANCE_AGENT_DISABLE_JIN10="1",
                      GROK_ALERTS_FILE="")
    from apps.scheduler.startup_refresh import startup_refresh

    result = startup_refresh(root.resolve(), apply=args.apply)
    print(json.dumps(result, ensure_ascii=False))
    return 1 if result["status"] in {"failed", "partial"} else 0


if __name__ == "__main__":
    raise SystemExit(main())
