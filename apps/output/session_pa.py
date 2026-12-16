"""Immutable intraday strategy snapshots linked to a verified daily study."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path

from apps.output.final_report import _safe_artifact_dir
from apps.runtime.immutable_artifact import immutable_json_item, immutable_text_item, write_immutable_artifact_bundle

FRAMES = {"4h": "4 小时", "1h": "1 小时", "15m": "15 分钟", "5m": "5 分钟"}


def _directory(root, item):
    return _safe_artifact_dir(storage_root=root, artifact_type="gold_session_pa", asset=item.asset,
                              trade_date=item.trade_date.isoformat(), run_id=item.run_id)


def _money(value):
    return f"{float(value):,.2f}"


def render_strategy(report_id, view):
    """Archive the strategy alone. The daily narrative stays in its original bundle."""
    context = "历史复盘，以下预案已过期" if view["historical"] else "条件预案，按所列收盘时点复核"
    if view["quiet_hours"] and not view["historical"]:
        context = "静默时段，仅复核走势"
    lines = [
        f"# 黄金日内短线｜交易日 {view['trade_date']}",
        f"**{context}。** 截至北京时间 {view['as_of'][:19].replace('T', ' ')}，现货黄金 XAU/USD，美元/盎司。",
        f"关联综合研判 `{report_id}`",
        view["summary"],
    ]
    if view.get("change"):
        lines.append(view["change"])
    lines.append("## 多周期 PA")
    rows = ["| 周期 | 最后收盘 | 收盘价 | 价格结构 |", "|---|---|---:|---|"]
    for key, name in FRAMES.items():
        frame = view["frames"][key]
        last = frame["candles"][-1] if frame["candles"] else None
        at = last["t"][5:16].replace("T", " ") if last else "—"
        price = _money(last["c"]) if last else "—"
        note = frame["judgment"].replace("|", "／").replace("\n", " ")
        rows.append(f"| {name} | {at} | {price} | {note} |")
    lines.append("\n".join(rows))
    for plan in view["plans"]:
        lines.extend([
            f"## {plan['title']}",
            plan["condition"],
            "| 条件入场区 | 结构止损 | TP1 | TP2 |\n|---|---|---|---|\n"
            f"| {_money(plan['entry_low'])}–{_money(plan['entry_high'])} | {_money(plan['stop'])} "
            f"| {_money(plan['tp1'])}（{_money(plan['rr1'])}R） | {_money(plan['tp2'])}（{_money(plan['rr2'])}R） |",
            f"结构止损以 {_money(plan['stop_anchor'])} 为界留出缓冲。按入场区最不利价格计算，"
            f"每盎司风险 {_money(plan['stop_distance_usd'])} 美元。{plan['target_basis']}",
            f"**退出安排**　{plan['management']}",
            f"**预案失效**　{plan['invalidation']}",
        ])
    if view["plans"]:
        lines.append("R 按入场区较不利的一端到止损位的距离计算。表内为理论空间，未计点差和滑点。"
                     "两条预案互斥，5 分钟线只辅助观察。" if len(view["plans"]) == 2 else
                     "R 按入场区较不利的一端到止损位的距离计算。表内为理论空间，未计点差和滑点。")
    lines.append("图表取自 Twelve Data 已收盘现货 K 线。期权用于判断波动环境，图中价位只使用现货结构。")
    return "\n\n".join(lines) + "\n"


def read_pa(root, item, primary, base):
    """Load one exact revision, without querying any live market or invoking the model."""
    link = (primary.artifact_metadata or {}).get("session_pa")
    if link is None:
        return None
    if not isinstance(link, dict):
        raise ValueError("invalid PA revision")
    directory = _directory(root, item)
    def read(key, suffix):
        digest = link[key]
        if not isinstance(digest, str) or len(digest) != 64 or not all(c in "0123456789abcdef" for c in digest):
            raise ValueError("invalid PA digest")
        path = directory / (digest + suffix)
        if path.is_symlink():
            raise ValueError("invalid PA path")
        raw = path.read_bytes()
        if sha256(raw).hexdigest() != digest:
            raise ValueError("PA revision hash mismatch")
        return raw

    data = json.loads(read("data", ".json"))
    if (data["schema"] != "session_pa.v1" or data["report_id"] != item.report_id or data["source_sha256"] != primary.sha256
            or data["base_sha256"] != sha256(base.encode()).hexdigest()
            or data["markdown_sha256"] != link["markdown"]
            or data["historical"] != bool(item.report_metadata.get("historical_replay"))
            or data["execution_ready"] is not False or any(p["trade_permission"] is not False for p in data["plans"])):
        raise ValueError("PA revision belongs to different source")
    return data, read("markdown", ".md").decode("utf-8")


def reader_pa(root, item, primary, revision):
    base = revision or Path(primary.file_path).read_text(encoding="utf-8")
    data, markdown = read_pa(root, item, primary, base)
    public = {key: data[key] for key in (
        "schema", "report_id", "frames", "plans", "status", "summary", "change", "historical",
        "chart_at", "strategy_at", "direction_at", "market_close", "as_of", "quiet_hours", "source", "execution_ready",
    )}
    public["revision"] = primary.artifact_metadata["session_pa"]["data"]
    return public, markdown


def write_pa(root, item, primary, base, view):
    directory = _directory(root, item)
    markdown = render_strategy(item.report_id, view)
    md_hash = sha256(markdown.encode()).hexdigest()
    record = {**view, "report_id": item.report_id, "source_sha256": primary.sha256,
              "base_sha256": sha256(base.encode()).hexdigest(), "markdown_sha256": md_hash,
              "execution_ready": False}
    data = immutable_json_item(directory / "revision.json", record)
    digest = sha256(data.content).hexdigest()
    write_immutable_artifact_bundle([
        immutable_json_item(directory / f"{digest}.json", record),
        immutable_text_item(directory / f"{md_hash}.md", markdown),
    ], storage_root=root)
    primary.artifact_metadata = {**(primary.artifact_metadata or {}),
                                 "session_pa": {"data": digest, "markdown": md_hash}}
    primary.metadata_text = None
    return {"revision": digest, "markdown": str(directory / f"{md_hash}.md")}
