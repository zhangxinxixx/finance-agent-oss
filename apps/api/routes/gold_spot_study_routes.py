"""Read already-published research artifacts from the configured private study."""

import json
import os
import sqlite3
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from apps.api.services.gold_orderflow_reading import study_reading

router = APIRouter(prefix="/api/market/gold-orderflow-study", tags=["Gold order-flow study"])


@router.get("/{view}")
def study_view(view: Literal["status", "report", "reading"]):
    root = os.environ.get("FINANCE_AGENT_GOLD_SPOT_STUDY_ROOT")
    if not root:
        return {"status": "unavailable", "reason": "study_not_configured"}
    try:
        if view == "reading":
            return study_reading(Path(root))
        with (Path(root) / f"{view}.json").open(encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError:
        return {"status": "unavailable", "reason": "study_artifact_missing"}
    except (ValueError, OSError, sqlite3.DatabaseError) as exc:
        raise HTTPException(503, "Study artifact unreadable") from exc
