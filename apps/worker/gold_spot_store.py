"""Filesystem evidence and a private minute-level store for a forward study."""

import gzip
import json
import os
import sqlite3
import time
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4


MARKETS = {
    "bitfinex_xaut_usd": ("spot", "XAUT/USD"),
    "coinbase_paxg_usd": ("spot", "PAXG-USD"),
    "kraken_paxg_usd": ("spot", "PAXG/USD"),
    "bybit_xauusdt": ("linear_perpetual", "XAUUSDT"),
    "binance_xauusdt": ("linear_perpetual", "XAUUSDT"),
}
REFERENCE = "OANDA:XAUUSD"
GC = "COMEX:GC1!"

REFERENCE_SCHEMA = """
CREATE TABLE IF NOT EXISTS reference_feed (
    ticker TEXT PRIMARY KEY, received REAL NOT NULL, delay_seconds INTEGER NOT NULL, raw_path TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reference_gap (
    ticker TEXT NOT NULL, first_close INTEGER NOT NULL, last_close INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending', oldest_available INTEGER, newest_available INTEGER, raw_path TEXT,
    PRIMARY KEY(ticker,first_close,last_close)
);
"""

SCHEMA = """
CREATE TABLE segment (
    id TEXT PRIMARY KEY, market TEXT NOT NULL, started REAL NOT NULL, stopped REAL, reason TEXT,
    endpoints TEXT, subscriptions TEXT
);
CREATE TABLE minute (
    segment TEXT NOT NULL REFERENCES segment(id), market TEXT NOT NULL, end INTEGER NOT NULL,
    complete INTEGER NOT NULL, frames INTEGER NOT NULL, raw_path TEXT, facts_path TEXT, metrics TEXT,
    PRIMARY KEY(segment,end)
);
CREATE UNIQUE INDEX complete_minute ON minute(market,end) WHERE complete=1;
CREATE TABLE reference_bar (
    ticker TEXT NOT NULL, end INTEGER NOT NULL, close REAL NOT NULL, received REAL NOT NULL,
    delay_seconds INTEGER NOT NULL, contract TEXT, raw_path TEXT NOT NULL, PRIMARY KEY(ticker,end)
);
CREATE TABLE sample (
    market TEXT NOT NULL, received REAL NOT NULL, event_time REAL, raw_path TEXT NOT NULL,
    data TEXT NOT NULL, PRIMARY KEY(market,received)
);
CREATE TABLE attempt (source TEXT PRIMARY KEY, at REAL NOT NULL, status TEXT NOT NULL, detail TEXT NOT NULL);
CREATE TABLE binance_archive (
    day TEXT NOT NULL, kind TEXT NOT NULL, raw_path TEXT NOT NULL, count INTEGER NOT NULL,
    received REAL NOT NULL, PRIMARY KEY(day,kind)
);
CREATE TABLE binance_minute (
    end INTEGER PRIMARY KEY, volume TEXT NOT NULL, buy_volume TEXT NOT NULL, received REAL NOT NULL
);
"""


def utc(value):
    return datetime.fromtimestamp(value, UTC).isoformat()


def atomic_json(path, data):
    tmp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    with tmp.open("x", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, allow_nan=False, indent=2)
        handle.write("\n")
    tmp.replace(path)


def initialize(root: Path, evidence: Path, days: int, cde_product: str):
    if days < 1 or not root.is_absolute() or not evidence.is_absolute():
        raise ValueError("Provide absolute study/evidence directories and a positive number of days")
    if root.exists() or evidence.exists():
        raise FileExistsError("Choose unused study and evidence directories")
    if root == evidence or root in evidence.parents or evidence in root.parents:
        raise ValueError("The database and evidence directories must be separate")
    root.mkdir(parents=True, mode=0o700)
    evidence.mkdir(parents=True)
    start = int(time.time() // 60 + 1) * 60
    manifest = {
        "schema_version": 1,
        "study_id": uuid4().hex,
        "start": start,
        "end": start + days * 86400,
        "evidence": str(evidence),
        "markets": MARKETS,
        "reference": REFERENCE,
        "gc_reference": GC,
        "cde_product": cde_product,
        "intx_product": "PAXG-PERP-INTX",
        "execution_allowed": False,
    }
    (evidence / ".study-id").write_text(manifest["study_id"] + "\n")
    with closing(sqlite3.connect(root / "study.sqlite")) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA + REFERENCE_SCHEMA)
    atomic_json(root / "study.json", manifest)
    return manifest


def read_manifest(root):
    return json.loads((root / "study.json").read_text(encoding="utf-8"))


def connect(root, *, readonly=False):
    path = (root / "study.sqlite").resolve()
    db = sqlite3.connect(path.as_uri() + ("?mode=ro" if readonly else "?mode=rw"), uri=True, timeout=30)
    db.execute("PRAGMA foreign_keys=ON")
    db.row_factory = sqlite3.Row
    return db


def note(db, source, status, detail):
    with db:
        db.execute(
            "INSERT INTO attempt VALUES (?,?,?,?) ON CONFLICT(source) DO UPDATE SET "
            "at=excluded.at,status=excluded.status,detail=excluded.detail",
            (source, time.time(), status, detail),
        )


def compressed(root, relative, chunks):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise FileExistsError(path)
    temporary = path.with_suffix(".part")
    with temporary.open("xb") as raw:
        with gzip.GzipFile(fileobj=raw, mode="wb", compresslevel=3, mtime=0) as stream:
            for chunk in chunks:
                stream.write(chunk)
        raw.flush()
        os.fsync(raw.fileno())
    temporary.rename(path)
    return relative.as_posix()


def lines(rows):
    for row in rows:
        yield (json.dumps(row, separators=(",", ":"), ensure_ascii=False, allow_nan=False, default=str) + "\n").encode()


class Journal:
    def __init__(self, evidence, market, segment, opened):
        self.evidence, self.market, self.segment = evidence, market, segment
        self.opened = opened
        self.frames = []
        self.facts = []

    def finish(self, db, *, complete, metrics):
        day = datetime.fromtimestamp(self.opened, UTC).date().isoformat()
        key = Path(self.market) / day / f"{self.opened}-{self.segment}.ndjson.gz"
        raw_path = compressed(self.evidence, Path("raw") / key, lines(self.frames)) if self.frames else None
        facts_path = compressed(self.evidence, Path("facts") / key, lines(self.facts)) if self.facts else None
        body = json.dumps(metrics, allow_nan=False) if complete else None
        with db:
            db.execute(
                "INSERT INTO minute VALUES (?,?,?,?,?,?,?,?)",
                (
                    self.segment,
                    self.market,
                    self.opened + 60,
                    complete,
                    len(self.frames),
                    raw_path,
                    facts_path,
                    body,
                ),
            )


def status(root):
    manifest = read_manifest(root)
    with closing(connect(root, readonly=True)) as db:
        counts = [
            dict(r)
            for r in db.execute(
                "SELECT market,count(*) AS chunks,sum(complete) AS complete_minutes,sum(frames) AS frames,"
                "min(CASE WHEN complete THEN end END) AS first_complete_end,max(CASE WHEN complete THEN end END) AS last_complete_end "
                "FROM minute GROUP BY market ORDER BY market"
            )
        ]
        attempts = [dict(r) for r in db.execute("SELECT * FROM attempt ORDER BY source")]
        refs = [
            dict(r)
            for r in db.execute(
                "SELECT ticker,count(*) AS bars,max(end) AS last_close FROM reference_bar GROUP BY ticker"
            )
        ]
        recent = [dict(r) for r in db.execute("SELECT * FROM segment ORDER BY started DESC LIMIT 12")]
    return {
        "start_utc": utc(manifest["start"]),
        "end_utc": utc(manifest["end"]),
        "as_of_utc": utc(time.time()),
        "markets": counts,
        "sources": attempts,
        "references": refs,
        "recent_segments": recent,
    }
