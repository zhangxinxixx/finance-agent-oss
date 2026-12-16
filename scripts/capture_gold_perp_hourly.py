"""Capture one day of XAU/USDT hourly data from four public venues. Preview by default."""

import argparse
import hashlib
import json
import os
import sys
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

import httpx

BJ = timezone(timedelta(hours=8))
HOUR = 3600


def sources(end):
    start = end - 24 * HOUR
    gt = "https://api.gateio.ws/api/v4/futures/usdt"
    ok = "https://www.okx.com/api/v5"
    bg = "https://api.bitget.com/api/v2/mix/market"
    return {
        "info": f"{gt}/contracts/XAU_USDT",
        "gate": f"{gt}/contract_stats?contract=XAU_USDT&interval=1h&limit=26",
        "gt24": f"{gt}/candlesticks?contract=XAU_USDT&interval=1h&from={start}&to={end - 1}",
        "ok24": f"{ok}/market/candles?instId=XAU-USDT-SWAP&bar=1H&after={end * 1000}&limit=24",
        "okoi": f"{ok}/rubik/stat/contracts/open-interest-history?instId=XAU-USDT-SWAP&period=1H&end={end * 1000}&limit=25",
        "okflow": f"{ok}/rubik/stat/taker-volume-contract?instId=XAU-USDT-SWAP&period=1H&unit=0&end={end * 1000}&limit=24",
        "bg24": f"{bg}/candles?symbol=XAUUSDT&productType=USDT-FUTURES&granularity=1H&limit=24&endTime={end * 1000 - 1}",
        "bgtaker": f"{bg}/taker-buy-sell?symbol=XAUUSDT&period=1h&limit=24",
        "mx24": f"https://contract.mexc.com/api/v1/contract/kline/XAU_USDT?interval=Min60&start={start}&end={end - 1}",
    }


def check(name, obj, end):
    if name == "info":
        if obj["name"] != "XAU_USDT" or obj["type"] != "direct" or not obj["quanto_multiplier"]:
            raise ValueError("invalid Gate contract")
        return {"contract": obj["name"], "multiplier": obj["quanto_multiplier"]}
    if isinstance(obj, dict):
        if str(obj["code"]) not in ("0", "00000"):
            raise ValueError("exchange response code " + str(obj["code"])[:12])
        obj = obj["data"]
    if name == "mx24":
        times = obj["time"]
        if any(len(obj[k]) != len(times) for k in ("open", "high", "low", "close", "amount")):
            raise ValueError("inconsistent candle arrays")
    elif name in ("gate", "gt24"):
        times = [row["time" if name == "gate" else "t"] for row in obj]
    else:
        if name == "ok24" and any(row[-1] != "1" for row in obj):
            raise ValueError("incomplete OKX candle")
        ms = [int(x["ts"] if name == "bgtaker" else x[0]) for x in obj]
        if any(t % 1000 for t in ms):
            raise ValueError("unaligned milliseconds")
        times = [t // 1000 for t in ms]
    if any(t % HOUR for t in times) or len(times) != len(set(times)):
        raise ValueError("unaligned or duplicate timestamps")
    expected = set(range(end - 24 * HOUR, end, HOUR))
    if name in ("gate", "okoi"):
        expected.add(end - 25 * HOUR)
    missing = sorted(expected.difference(times))
    if missing:
        raise ValueError("missing UTC seconds " + str(missing))
    if name == "gate" and end not in times:
        raise ValueError("Gate has not yet produced the next hourly observation, latest closed hour unconfirmed")
    return {"hours_present": 24, "raw_rows": len(times), "baseline": len(expected) == 25}


def save(path, data):
    with path.open("x", encoding="utf8") as stream:
        json.dump(data, stream, indent=2, ensure_ascii=False)


def verify_volume(folder, candle_key, name, body, end):
    # The previous hour's statistics can lag the candle even after its timestamp appears.
    candles = json.loads((folder / (candle_key + ".json")).read_bytes())["data"]
    volumes = {int(row[0]) // 1000: Decimal(row[6 if name == "okflow" else 5]) for row in candles}
    for row in body["data"]:
        if name == "okflow":
            stamp, sell, buy = row
        else:
            stamp, sell, buy = row["ts"], row["sellVolume"], row["buyVolume"]
        t = int(stamp) // 1000
        if end - 24 * HOUR <= t < end and (Decimal(buy) + Decimal(sell)).quantize(Decimal("0.0001")) != volumes[t]:
            raise ValueError("hourly taker volume and candle volume disagree at " + str(t))


def once(folder, end, client):
    records = {}
    for name, url in sources(end).items():
        meta = {"url": url}
        try:
            with client.stream("GET", url) as response:
                meta["http_status"] = response.status_code
                response.raise_for_status()
                body = bytearray()
                for piece in response.iter_bytes(8192):
                    if len(body) + len(piece) > 32768:
                        raise ValueError("response exceeds 32 KiB")
                    body.extend(piece)
            meta.update(
                received_at=datetime.now(UTC).isoformat(), sha256=hashlib.sha256(body).hexdigest(), size=len(body)
            )
            with (folder / (name + ".json")).open("xb") as out:
                out.write(body)
            obj = json.loads(body)
            meta.update(check(name, obj, end))
            if name in ("okflow", "bgtaker"):
                candle = "ok24" if name == "okflow" else "bg24"
                if records[candle]["status"] != "ok":
                    raise ValueError("hourly volume check unavailable because " + candle + " failed")
                verify_volume(folder, candle, name, obj, end)
            meta["status"] = "ok"
        except httpx.HTTPError as error:
            meta.update(status="failed", reason=type(error).__name__)
        except (KeyError, IndexError, ValueError, TypeError, InvalidOperation) as error:
            meta.update(status="failed", reason=str(error)[:220])
        records[name] = meta
        save(folder / (name + ".ref"), meta)
    return records


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--capture", action="store_true", help="one public GET per source, inside this research directory only"
    )
    parser.add_argument("--root", required=True, type=Path, help="private research output directory")
    args = parser.parse_args(argv)
    now = datetime.now(UTC)
    end = int(now.timestamp()) // HOUR * HOUR
    stop = datetime.fromtimestamp(end, BJ)
    root = args.root.expanduser()
    if root.exists() and not root.is_dir():
        parser.error("--root must be a directory")
    folder = root / stop.strftime("%Y%m%d-%H00-BJT")
    if not args.capture:
        print(
            json.dumps(
                {"mode": "preview", "output": str(folder), "end_bjt": stop.isoformat(), "sources": sources(end)},
                indent=2,
            )
        )
        return
    try:
        folder.mkdir(mode=0o700, parents=True)
    except FileExistsError:
        print("already exists, no HTTP requests or overwrites:", folder)
        raise SystemExit(2)
    with httpx.Client(timeout=10, follow_redirects=False) as client:
        records = once(folder, end, client)
    fails = [key for key, x in records.items() if x["status"] != "ok"]
    receipt = {
        "start_bjt": (stop - timedelta(hours=24)).isoformat(),
        "end_exclusive_bjt": stop.isoformat(),
        "started_at": now.isoformat(),
        "finished_at": datetime.now(UTC).isoformat(),
        "status": "complete" if not fails else "failed" if len(fails) == len(records) else "partial",
        "passed": len(records) - len(fails),
        "failed": fails,
        "bytes": sum(v.get("size", 0) for v in records.values()),
    }
    target = folder / "receipt.json"
    save(target, dict(receipt, sources=records))
    print(json.dumps(dict(receipt, receipt=str(target), sha256=hashlib.sha256(target.read_bytes()).hexdigest())))
    return int(bool(fails))


if __name__ == "__main__":
    os.umask(0o077)
    sys.exit(main())
