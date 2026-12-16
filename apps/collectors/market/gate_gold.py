"""Bounded Gate XAU_USDT reads for an explicit, on-demand capture."""

from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

import httpx

from apps.runtime.immutable_artifact import ImmutableArtifactItem, write_immutable_artifact_bundle

SOURCE = "gate_xau_usdt_24h"
CONTRACT = "XAU_USDT"
BASE = "https://api.gateio.ws/api/v4/futures/usdt"


def _page(storage_root: Path, api: str, params: dict, client: httpx.Client | None) -> dict:
    if client is None:
        with httpx.Client(timeout=15) as caller:
            return _page(storage_root, api, params, caller)
    response = client.get(f"{BASE}/{api}", params={"contract": CONTRACT, **params})
    response.raise_for_status()
    retrieved = datetime.now(UTC)
    rows = response.json(parse_float=Decimal)
    if not isinstance(rows, list) or len(rows) > params["limit"] or any(
        not isinstance(row, dict) or ("contract" in row and row["contract"] != CONTRACT) for row in rows
    ):
        raise ValueError(f"Unexpected Gate XAU_USDT {api} response")
    path = Path("raw") / SOURCE / str(retrieved.date()) / api / (sha256(response.content).hexdigest() + ".json")
    write_immutable_artifact_bundle(
        [ImmutableArtifactItem(storage_root / path, response.content, "text")], storage_root=storage_root,
    )
    return {
        "source": SOURCE, "source_url": str(response.request.url), "raw_path": path.as_posix(),
        "retrieved_at": retrieved.isoformat(), "rows": rows,
    }


def fetch_gate_gold(*, storage_root: Path, client: httpx.Client | None = None) -> dict:
    # Freeze the cutoff before requesting: 96 closed quarters + baseline + open quarter.
    end = int(datetime.now(UTC).timestamp()) // 900 * 900
    return {
        **_page(storage_root, "contract_stats", {"interval": "15m", "limit": 98}, client),
        "exchange": "Gate", "instrument": CONTRACT, "unit": "contracts", "price_unit": "USDT/XAU",
        "observed_at": datetime.fromtimestamp(end, UTC).isoformat(), "end": end,
    }


def fetch_gate_trades(*, storage_root: Path, end: int, client: httpx.Client | None = None) -> dict:
    return _page(storage_root, "trades", {"from": end - 3600, "to": end, "limit": 1000}, client)
