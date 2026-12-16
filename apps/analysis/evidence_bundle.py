"""Deterministic, read-only frozen evidence bundle exporter and verifier.

Splits validated research payloads or packet inputs into topic-scoped files plus
an ``INDEX.md`` and SHA-256 ``manifest.json`` so CLI agent sessions can read only
what the day's thesis requires without exceeding context budgets or accessing
live/future files outside the frozen cutoff.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import stat
from typing import Any, Mapping
from zoneinfo import ZoneInfo

from apps.analysis.provenance_compact import compact_source_ref

BUNDLE_SCHEMA_VERSION = "frozen_evidence_bundle.v1"

_META_KEYS = (
    "schema_version",
    "workflow_schema_version",
    "snapshot_id",
    "trade_date",
    "cutoff",
    "report_kind",
    "composite_report",
    "hard_fields",
    "evidence_catalog",
    "source_catalog",
    "url_catalog",
    "research_quality_standard",
    "analysis_policy",
    "input_contract",
    "allowed_output_fields",
    "input_scope",
    "projection_notes",
    "prior_review_findings",
    "domain_analyses",
    "analytical_counter_evidence",
    "research_versions",
)

_PRICE_WORKFLOW_KEYS = (
    "price_anchor",
    "execution_zones",
    "execution",
    "delta_vs_previous",
    "previous_pa_zones",
)

_FUNDS_WORKFLOW_KEYS = (
    "official_etf",
    "flow_diagnostics",
)

_HANDLED_TOP_KEYS = {
    *_META_KEYS,
    "gold_workflow",
    "macro_causal",
    "price_action",
    "technical_daily",
    "tradingview_cross_asset",
    "auxiliary_5m_observation",
    "gold_factor_study",
    "cme_options",
    "funds_evidence",
    "cot_reports",
    "supplemental_source_features",
    "energy_channels",
    "mainstream_news",
    "news_focus_table",
    "news_focus",
    "adaptive_research",
    "daily_research_assessment",
    "prior_report_contexts",
    "report_profile",
}


def _canonical_json_bytes(value: Any) -> bytes:
    text = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n"
    return text.encode("utf-8")


def _payload_sha256(value: Any) -> str:
    text = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(text.encode("utf-8")).hexdigest()


def _pick(mapping: Mapping[str, Any] | None, keys: tuple[str, ...] | set[str]) -> dict[str, Any]:
    if not isinstance(mapping, Mapping):
        return {}
    return {k: deepcopy(mapping[k]) for k in keys if k in mapping}


def _extract_prior_metadata(prior_contexts: Mapping[str, Any] | None) -> tuple[dict[str, Any], dict[str, str]]:
    if not isinstance(prior_contexts, Mapping):
        return {}, {}
    meta = {k: deepcopy(v) for k, v in prior_contexts.items() if k != "contexts"}
    contexts_meta: dict[str, Any] = {}
    bodies: dict[str, str] = {}
    raw_contexts = prior_contexts.get("contexts")
    if isinstance(raw_contexts, Mapping):
        for cadence, item in raw_contexts.items():
            if not isinstance(item, Mapping):
                continue
            contexts_meta[str(cadence)] = {k: deepcopy(v) for k, v in item.items() if k != "body"}
            body = item.get("body")
            if (
                item.get("status") == "verified"
                and item.get("model_input_status") == "included_full_body"
                and isinstance(body, str)
                and body.strip()
            ):
                bodies[str(cadence)] = body
    meta["contexts"] = contexts_meta
    return meta, bodies


def _write_bundle_files(
    bundle_dir: Path,
    *,
    file_specs: list[tuple[str, bytes, str]],
    manifest_meta: dict[str, Any],
    readonly: bool,
) -> dict[str, Any]:
    root = bundle_dir.resolve()
    root.mkdir(parents=True, exist_ok=True)
    # Remove write protection on an existing identical target only if needed?
    # Fail closed if an existing non-empty bundle already lives at root.
    if any(root.iterdir()):
        raise FileExistsError(f"evidence bundle directory is not empty: {root}")

    records: list[dict[str, Any]] = []
    written_paths: list[Path] = []
    for rel_path, content, topic in file_specs:
        target = (root / rel_path).resolve()
        if not target.is_relative_to(root):
            raise ValueError(f"evidence_bundle_path_escape: {rel_path}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        written_paths.append(target)
        records.append({
            "path": rel_path,
            "sha256": sha256(content).hexdigest(),
            "bytes": len(content),
            "topic": topic,
        })

    manifest = {
        "schema_version": BUNDLE_SCHEMA_VERSION,
        **manifest_meta,
        "bundle_sha256": _payload_sha256(records),
        "files": records,
    }
    manifest_bytes = _canonical_json_bytes(manifest)
    manifest_path = root / "manifest.json"
    manifest_path.write_bytes(manifest_bytes)
    written_paths.append(manifest_path)

    if readonly:
        for path in written_paths:
            os.chmod(path, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)

    return {
        "bundle_dir": root,
        "manifest_path": manifest_path,
        "index_path": root / "INDEX.md",
        "manifest_sha256": sha256(manifest_bytes).hexdigest(),
        "bundle_sha256": manifest["bundle_sha256"],
        "payload_sha256": manifest.get("payload_sha256"),
        "files": records,
    }


def _build_research_index_markdown(
    payload: Mapping[str, Any],
    *,
    payload_digest: str,
    file_entries: list[tuple[str, bytes, str]],
    prior_meta: Mapping[str, Any],
    prior_bodies: Mapping[str, str],
) -> str:
    snapshot_id = payload.get("snapshot_id") or "unknown"
    trade_date = payload.get("trade_date") or "unknown"
    cutoff = payload.get("cutoff") or "unknown"
    if payload.get("composite_report"):
        mode = "composite_report (黄金宏观与期权综合研判)"
    elif payload.get("report_kind") == "gold_macro_daily":
        mode = "gold_macro_daily (黄金宏观日报)"
    else:
        mode = "research_synthesis (黄金研究合成)"

    flow = payload.get("gold_workflow") if isinstance(payload.get("gold_workflow"), Mapping) else {}
    anchor = flow.get("price_anchor") if isinstance(flow.get("price_anchor"), Mapping) else {}
    spot_desc = "不可用"
    if anchor.get("price") is not None and anchor.get("status") in {"available", "fresh", "verified"}:
        spot_desc = f"{anchor.get('price')} ({anchor.get('price_time') or 'time_unknown'})"
    elif anchor.get("daily_close") is not None:
        spot_desc = f"日线代理 {anchor.get('daily_close')} ({anchor.get('daily_close_date') or 'date_unknown'}；非实时报价)"

    cme = payload.get("cme_options") if isinstance(payload.get("cme_options"), Mapping) else {}
    cme_status = cme.get("status") or "unavailable"

    profile = payload.get("report_profile") if isinstance(payload.get("report_profile"), Mapping) else {}
    modules = profile.get("modules") if isinstance(profile.get("modules"), Mapping) else {}
    avail_modules = [k for k, v in modules.items() if isinstance(v, Mapping) and v.get("availability") == "available"]
    partial_modules = [k for k, v in modules.items() if isinstance(v, Mapping) and v.get("availability") == "partial"]
    unavail_modules = [k for k, v in modules.items() if isinstance(v, Mapping) and v.get("availability") == "unavailable"]

    contexts = prior_meta.get("contexts") if isinstance(prior_meta.get("contexts"), Mapping) else {}
    prior_lines = []
    for cadence in ("daily", "weekly"):
        ctx = contexts.get(cadence) if isinstance(contexts.get(cadence), Mapping) else {}
        if cadence in prior_bodies:
            prior_lines.append(
                f"- `{cadence}`: **verified (included_full_body)** -> 读取 `06_prior_reports/latest_{cadence}.md` "
                f"(report_id={ctx.get('report_id')}, trade_date={ctx.get('trade_date')}, cutoff={ctx.get('actual_cutoff')})"
            )
        else:
            reason = ctx.get("reason_code") or "unavailable"
            prior_lines.append(f"- `{cadence}`: **不可用** (`{reason}`；未生成正文文件，严禁声称已读)")

    lines = [
        "# 冻结研究证据包索引（INDEX）",
        "",
        f"- **snapshot_id**: `{snapshot_id}`",
        f"- **trade_date**: `{trade_date}`",
        f"- **analysis_cutoff**: `{cutoff}`",
        f"- **mode**: `{mode}`",
        f"- **payload_sha256**: `{payload_digest}`",
        f"- **参考现货锚**: {spot_desc}",
        f"- **CME 期权状态**: `{cme_status}`",
        "",
        "## 前序报告状态（读前必核）",
        "",
        *prior_lines,
        "",
        "## 模块可用性概览",
        "",
        f"- **available ({len(avail_modules)})**: {', '.join(avail_modules) if avail_modules else '无'}",
        f"- **partial ({len(partial_modules)})**: {', '.join(partial_modules) if partial_modules else '无'}",
        f"- **unavailable ({len(unavail_modules)})**: {', '.join(unavail_modules) if unavail_modules else '无'}",
        "",
        "## 冻结证据文件清单",
        "",
        "| 文件路径 | 字节数 | 说明 | SHA-256 (前12位) |",
        "|---|---:|---|---|",
    ]
    for rel_path, content, topic in file_entries:
        digest = sha256(content).hexdigest()[:12]
        lines.append(f"| `{rel_path}` | {len(content)} | {topic} | `{digest}` |")
    lines.extend([
        "",
        "## 读取指引",
        "",
        "1. 仅读取本目录内的冻结文件，禁止访问目录外路径或联网抓取。",
        "2. 必读：`00_meta_and_catalog.json`（含 `evidence_catalog` / `source_catalog` / `url_catalog`）、`01_clean_research_brief.md`（去重清洗后的轻度加工简报）与 `06_prior_reports/`（若存在对应 `latest_*.md`）。",
        "3. 再按当天主要矛盾，按需读取 `01_passport_and_rates.json`、`02_price_action_and_cross_asset.json`、`03_cme_options.json`、`04_funds_and_energy.json`、`05_news_and_adaptive_research.json` 与 `07_report_profile_modules.json`。",
        "4. 未提供的文件或字段不可补造，缺失模块在结论与对应段落中明确写出受限范围。",
        "",
    ])
    return "\n".join(lines)


def _decode_transport_table(table: Any) -> list[dict[str, Any]]:
    """Expand packed columns/value_runs tables into plain row dicts for brief rendering."""
    if isinstance(table, list):
        return [dict(r) for r in table if isinstance(r, Mapping)]
    if not isinstance(table, Mapping):
        return []
    columns = table.get("columns")
    if not isinstance(columns, list) or not columns:
        return []
    shared = table.get("shared_fields") if isinstance(table.get("shared_fields"), Mapping) else {}
    missing_map = table.get("missing_by_row") if isinstance(table.get("missing_by_row"), Mapping) else {}
    rows_raw = table.get("rows")
    if not isinstance(rows_raw, list) and isinstance(table.get("column_values"), list):
        col_vecs: list[list[Any]] = []
        for vec in table["column_values"]:
            if isinstance(vec, Mapping) and isinstance(vec.get("value_runs"), list):
                expanded: list[Any] = []
                for pair in vec["value_runs"]:
                    if isinstance(pair, (list, tuple)) and len(pair) == 2:
                        val, cnt = pair
                        expanded.extend([deepcopy(val)] * max(0, int(cnt)))
                col_vecs.append(expanded)
            elif isinstance(vec, list):
                col_vecs.append(list(vec))
            else:
                col_vecs.append([])
        row_count = min((len(v) for v in col_vecs), default=0)
        rows_raw = [[col_vecs[c_idx][r_idx] for c_idx in range(len(columns))] for r_idx in range(row_count)]
    if not isinstance(rows_raw, list):
        return []
    out: list[dict[str, Any]] = []
    for r_idx, row in enumerate(rows_raw):
        if not isinstance(row, (list, tuple)):
            continue
        missing_idxs = set(missing_map.get(str(r_idx)) or [])
        item = {col: row[c_idx] for c_idx, col in enumerate(columns) if c_idx not in missing_idxs and c_idx < len(row)}
        for s_key, s_val in shared.items():
            item.setdefault(s_key, s_val)
        out.append(item)
    return out


def _source_name_for_ids(source_ids: Any, source_catalog: Mapping[str, Any]) -> str:
    if isinstance(source_ids, list) and source_ids:
        names: list[str] = []
        for sid in source_ids[:2]:
            entry = source_catalog.get(str(sid))
            if isinstance(entry, Mapping):
                name = str(entry.get("source") or entry.get("provider") or sid)
                if name not in names:
                    names.append(name)
        if names:
            return " / ".join(names)
    return "—"


_BJT = ZoneInfo("Asia/Shanghai")


def _fmt_bjt(ts: Any) -> str:
    if not isinstance(ts, str) or not ts.strip():
        return str(ts or "—")
    try:
        parsed = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            return ts
        return parsed.astimezone(_BJT).strftime("%Y-%m-%d %H:%M 北京")
    except ValueError:
        return ts


def _format_cmp_delta(cmp_row: Mapping[str, Any] | None, fallback_val: Any, obs_date: str) -> str:
    if isinstance(cmp_row, Mapping) and cmp_row.get("comparison_allowed"):
        chg = cmp_row.get("supplied_change")
        if isinstance(chg, (int, float)) and not isinstance(chg, bool):
            unit = str(cmp_row.get("change_unit") or "").strip()
            start = str(cmp_row.get("start_date") or "").strip()
            win = f" ({start}→{obs_date})" if start and obs_date != "—" else ""
            return f"{chg:+.4g}{unit}{win}"
    if isinstance(fallback_val, (int, float)) and not isinstance(fallback_val, bool):
        return f"{fallback_val:+.4g}"
    return "—"


def _build_clean_research_brief_markdown(payload: Mapping[str, Any]) -> str:
    """Render a compact, deduplicated, lightly processed Markdown research brief."""
    profile = payload.get("report_profile") if isinstance(payload.get("report_profile"), Mapping) else {}
    flow = payload.get("gold_workflow") if isinstance(payload.get("gold_workflow"), Mapping) else {}
    source_catalog = payload.get("source_catalog") if isinstance(payload.get("source_catalog"), Mapping) else {}
    macro_causal = payload.get("macro_causal") if isinstance(payload.get("macro_causal"), Mapping) else {}

    daily_cmp = {
        str(r.get("symbol")): r
        for r in _decode_transport_table(profile.get("daily_comparisons"))
        if r.get("symbol")
    }
    weekly_cmp = {
        str(r.get("symbol")): r
        for r in _decode_transport_table(profile.get("weekly_comparisons"))
        if r.get("symbol")
    }

    lines = [
        "# 清洗后研究简报（轻度加工）",
        "",
        f"- **snapshot_id**: `{payload.get('snapshot_id') or 'unknown'}`",
        f"- **trade_date**: `{payload.get('trade_date') or 'unknown'}`",
        f"- **cutoff**: `{_fmt_bjt(payload.get('cutoff'))}` (`{payload.get('cutoff') or 'unknown'}`)",
        "",
        "## 1. 核心宏观与利率清洗表",
        "",
        "| 指标 | 观测日 | 最新值 | 1日变化 | 1周变化 | 状态 | 数据源 |",
        "|---|---|---:|---:|---:|---|---|",
    ]
    passport_rows = _decode_transport_table(profile.get("passport"))
    gaps: list[str] = []
    seen_symbols: set[str] = set()
    for row in passport_rows:
        sym = str(row.get("symbol") or "").strip()
        if not sym or sym in seen_symbols:
            continue
        seen_symbols.add(sym)
        status = str(row.get("status") or "unknown")
        val = row.get("value")
        if status in {"unavailable", "failed", "missing"} or val is None:
            gaps.append(f"{sym} ({status}, obs={row.get('observation_date') or 'none'})")
            continue
        unit = str(row.get("unit") or "").strip()
        val_txt = f"{val} {unit}".strip()
        obs = str(row.get("observation_date") or "—")
        d_txt = _format_cmp_delta(daily_cmp.get(sym), row.get("change"), obs)
        w_txt = _format_cmp_delta(weekly_cmp.get(sym), row.get("weekly_change"), obs)
        src_txt = _source_name_for_ids(row.get("source_ids"), source_catalog)
        lines.append(f"| `{sym}` | {obs} | {val_txt} | {d_txt} | {w_txt} | {status} | {src_txt} |")

    if gaps:
        lines.extend(["", f"- **缺失/不可用指标清单 ({len(gaps)}项)**: " + "、".join(gaps[:18])])

    lines.extend(["", "## 2. XAUUSD 现货锚与多周期结构", ""])
    anchor = flow.get("price_anchor") if isinstance(flow.get("price_anchor"), Mapping) else {}
    if anchor:
        pt_raw = anchor.get("price_time")
        lines.append(
            f"- **现货/日线锚**: price={anchor.get('price')} ({_fmt_bjt(pt_raw)} / {pt_raw}), "
            f"daily_close={anchor.get('daily_close')} ({anchor.get('daily_close_date')}), status={anchor.get('status')}"
        )
    pa = payload.get("price_action") if isinstance(payload.get("price_action"), Mapping) else {}
    pa_tfs = pa.get("timeframes") if isinstance(pa.get("timeframes"), Mapping) else {}
    pivot_rows_md: list[str] = []
    for tf in ("4h", "1h", "15m"):
        tf_data = pa_tfs.get(tf)
        if isinstance(tf_data, Mapping):
            trend = tf_data.get("structure_trend") or tf_data.get("trend") or tf_data.get("direction") or "N/A"
            lines.append(
                f"- **{tf} 结构**: trend={trend}, "
                f"events={tf_data.get('event_count')}, pivots={tf_data.get('pivot_count')}, "
                f"latest_bar={_fmt_bjt(tf_data.get('latest_bar_time'))}, status={tf_data.get('status')}"
            )
            pivots = _decode_transport_table(tf_data.get("recent_pivots_table"))
            for p in pivots[-6:]:
                p_utc = p.get("pivot_time") or p.get("pivot_observed_at")
                c_utc = p.get("confirmed_at") or p.get("pivot_confirmed_at")
                side_lbl = f"{p.get('side', '')}/{p.get('label', '')}".strip("/")
                pivot_rows_md.append(
                    f"| `{tf}` | {side_lbl} | {p.get('price')} | {_fmt_bjt(p_utc)} | {_fmt_bjt(c_utc)} | `{p_utc}` |"
                )
    if pivot_rows_md:
        lines.extend([
            "",
            "| 周期 | 方向/标签 | 价格 | 摆动时间（北京时间） | 确认时间（北京时间） | UTC原时标 |",
            "|---|---|---:|---|---|---|",
            *pivot_rows_md,
        ])

    lines.extend(["", "## 3. CME 黄金期权轻度加工摘要（<=2到期月，2000+区间）", ""])
    cme = payload.get("cme_options") if isinstance(payload.get("cme_options"), Mapping) else {}
    cme_src = cme.get("source") if isinstance(cme.get("source"), Mapping) else {}
    cme_ver = cme_src.get("status") or cme_src.get("version_type") or cme_src.get("version")
    exp_win = cme.get("expiry_window") if isinstance(cme.get("expiry_window"), Mapping) else {}
    agg_flip = cme.get("aggregate_proxy_gamma_flip") if isinstance(cme.get("aggregate_proxy_gamma_flip"), Mapping) else {}
    lines.append(
        f"- **原件状态**: trade_date={cme.get('trade_date')}, version={cme_ver}, "
        f"expiries={list(exp_win.get('selected_expiries') or [])[:2]}, "
        f"Aggregate Proxy Gamma Flip={agg_flip.get('price')}"
    )
    by_expiry = cme.get("by_expiry") if isinstance(cme.get("by_expiry"), Mapping) else {}
    for exp_name in list(by_expiry.keys())[:2]:
        edata = by_expiry[exp_name]
        if isinstance(edata, Mapping):
            gex_signed = edata.get("oi_signed_gex_proxy") if isinstance(edata.get("oi_signed_gex_proxy"), Mapping) else {}
            skew = edata.get("iv_skew") if isinstance(edata.get("iv_skew"), Mapping) else {}
            flip_p = (edata.get("proxy_gamma_flip") or {}).get("price") if isinstance(edata.get("proxy_gamma_flip"), Mapping) else None
            lines.append(
                f"  - **{exp_name}**: F={edata.get('f_value')}, struct={edata.get('structure')}, "
                f"GammaFlip={flip_p}, NetGEX_Proxy={gex_signed.get('net')}, "
                f"ATM_IV={skew.get('atm_iv')}, Skew25D={skew.get('skew_25d')}"
            )

    lines.extend(["", "## 4. 清洗后主流新闻要点与资金/宏观发动机状态", ""])
    mn = payload.get("mainstream_news") if isinstance(payload.get("mainstream_news"), Mapping) else {}
    news_rows = _decode_transport_table(mn.get("documents_table") or mn.get("documents"))
    if news_rows:
        for nrow in news_rows:
            status = nrow.get("status")
            pub = nrow.get("origin_publisher") or nrow.get("publisher") or "unknown"
            title = nrow.get("title") or ""
            if status == "excluded_off_topic":
                lines.append(f"- [已过滤噪音] {pub} ({nrow.get('reason')})")
            else:
                lines.append(f"- **{title or '无标题'}** — {pub} | pub={nrow.get('published_at')} | status={status} | {nrow.get('freshness', {}).get('status') if isinstance(nrow.get('freshness'), Mapping) else ''}")
    else:
        lines.append("- 无有效主流新闻文本。")

    engines = macro_causal.get("engines") if isinstance(macro_causal.get("engines"), Mapping) else {}
    if engines:
        lines.append(f"- **Macro Causal Engines**: {', '.join(engines.keys())}")
    lines.append("")
    return "\n".join(lines)


def export_research_evidence_bundle(
    payload: Mapping[str, Any],
    *,
    bundle_dir: Path,
    readonly: bool = True,
) -> dict[str, Any]:
    """Export a validated synthesis/research payload into a read-only file bundle."""
    payload_copy = deepcopy(dict(payload))
    payload_digest = _payload_sha256(payload_copy)

    flow = payload_copy.get("gold_workflow") if isinstance(payload_copy.get("gold_workflow"), Mapping) else {}
    profile = payload_copy.get("report_profile") if isinstance(payload_copy.get("report_profile"), Mapping) else {}
    modules = profile.get("modules") if isinstance(profile.get("modules"), Mapping) else {}

    meta_doc = _pick(payload_copy, _META_KEYS)
    if "source_catalog" in meta_doc:
        meta_doc["source_catalog"] = compact_source_ref(meta_doc["source_catalog"])
    if modules:
        meta_doc["modules_availability"] = {
            str(k): (v.get("availability") if isinstance(v, Mapping) else None)
            for k, v in modules.items()
        }
    for key in ("comparison_references", "projection_note"):
        if key in profile:
            meta_doc[key] = deepcopy(profile[key])

    rates_workflow = {
        k: deepcopy(v)
        for k, v in flow.items()
        if k not in _PRICE_WORKFLOW_KEYS and k not in _FUNDS_WORKFLOW_KEYS
    }
    rates_doc: dict[str, Any] = {}
    for key in ("passport", "daily_comparisons", "weekly_comparisons", "comparison_references"):
        if key in profile:
            rates_doc[key] = deepcopy(profile[key])
    if "macro_causal" in payload_copy:
        rates_doc["macro_causal"] = deepcopy(payload_copy["macro_causal"])
    if rates_workflow:
        rates_doc["gold_workflow"] = rates_workflow

    price_workflow = _pick(flow, _PRICE_WORKFLOW_KEYS)
    price_doc = _pick(
        payload_copy,
        ("price_action", "technical_daily", "tradingview_cross_asset", "auxiliary_5m_observation", "gold_factor_study"),
    )
    if price_workflow:
        price_doc["gold_workflow_price"] = price_workflow

    cme_doc = compact_source_ref(_pick(payload_copy, ("cme_options",)))
    if "options" in modules:
        cme_doc["report_profile_options"] = compact_source_ref(deepcopy(modules["options"]))

    funds_workflow = _pick(flow, _FUNDS_WORKFLOW_KEYS)
    funds_doc = _pick(
        payload_copy,
        ("funds_evidence", "cot_reports", "supplemental_source_features", "energy_channels"),
    )
    if funds_workflow:
        funds_doc["gold_workflow_funds"] = funds_workflow
    for mod_key in ("flows", "oil"):
        if mod_key in modules:
            funds_doc[f"report_profile_{mod_key}"] = deepcopy(modules[mod_key])

    news_doc = _pick(
        payload_copy,
        ("mainstream_news", "news_focus_table", "news_focus", "adaptive_research", "daily_research_assessment"),
    )

    prior_meta, prior_bodies = _extract_prior_metadata(payload_copy.get("prior_report_contexts"))

    extra_top = {
        k: deepcopy(v)
        for k, v in payload_copy.items()
        if k not in _HANDLED_TOP_KEYS
    }
    modules_doc: dict[str, Any] = {}
    if modules:
        modules_doc["modules"] = deepcopy(modules)
    remaining_profile = {
        k: deepcopy(v)
        for k, v in profile.items()
        if k not in {"passport", "daily_comparisons", "weekly_comparisons", "comparison_references", "projection_note", "modules"}
    }
    if remaining_profile:
        modules_doc["report_profile_extra"] = remaining_profile
    if extra_top:
        modules_doc["additional_payload_fields"] = extra_top

    clean_brief = _build_clean_research_brief_markdown(payload_copy)
    candidate_specs: list[tuple[str, bytes, str]] = [
        ("00_meta_and_catalog.json", _canonical_json_bytes(meta_doc), "元数据、目录、来源与质量契约"),
        ("01_clean_research_brief.md", clean_brief.encode("utf-8"), "去重清洗后的轻度加工研究简报（优先阅读）"),
        ("01_passport_and_rates.json", _canonical_json_bytes(rates_doc), "数据护照、日/周比较、宏观因果与状态门控"),
        ("02_price_action_and_cross_asset.json", _canonical_json_bytes(price_doc), "XAUUSD价格行为、技术日线、跨资产窗口"),
        ("03_cme_options.json", _canonical_json_bytes(cme_doc), "CME黄金期货期权链、GEX、墙位与对账"),
        ("04_funds_and_energy.json", _canonical_json_bytes(funds_doc), "ETF、COT、能源通道与补充源"),
        ("05_news_and_adaptive_research.json", _canonical_json_bytes(news_doc), "主流新闻正文、研究重点与补充研究"),
        ("06_prior_reports/metadata.json", _canonical_json_bytes(prior_meta), "前序日报/周报资格元数据"),
    ]
    for cadence in ("daily", "weekly"):
        if cadence in prior_bodies:
            candidate_specs.append((
                f"06_prior_reports/latest_{cadence}.md",
                prior_bodies[cadence].encode("utf-8"),
                f"已核验前序{ '日报' if cadence == 'daily' else '周报' }完整正文",
            ))
    if modules_doc:
        candidate_specs.append((
            "07_report_profile_modules.json",
            _canonical_json_bytes(modules_doc),
            "report_profile 20主题模块完整证据明细",
        ))

    index_md = _build_research_index_markdown(
        payload_copy,
        payload_digest=payload_digest,
        file_entries=candidate_specs,
        prior_meta=prior_meta,
        prior_bodies=prior_bodies,
    )
    all_specs = [*candidate_specs, ("INDEX.md", index_md.encode("utf-8"), "冻结证据包导航索引")]
    result = _write_bundle_files(
        bundle_dir,
        file_specs=all_specs,
        manifest_meta={
            "bundle_kind": "research_synthesis",
            "snapshot_id": payload_copy.get("snapshot_id"),
            "trade_date": payload_copy.get("trade_date"),
            "cutoff": payload_copy.get("cutoff"),
            "payload_sha256": payload_digest,
        },
        readonly=readonly,
    )
    result["index_markdown"] = index_md
    return result


def export_packet_evidence_bundle(
    packet: Mapping[str, Any],
    *,
    bundle_dir: Path,
    title: str,
    sections: Mapping[str, tuple[str, Any]],
    bundle_kind: str = "packet",
    readonly: bool = True,
) -> dict[str, Any]:
    """Export an arbitrary packet (such as CME main analysis or review draft) into a read-only bundle."""
    packet_copy = deepcopy(dict(packet))
    payload_digest = _payload_sha256(packet_copy)
    file_specs: list[tuple[str, bytes, str]] = []
    for rel_path, (topic, section_data) in sections.items():
        if rel_path.endswith(".md") and isinstance(section_data, str):
            content = section_data.encode("utf-8")
        else:
            content = _canonical_json_bytes(section_data)
        file_specs.append((rel_path, content, topic))

    index_lines = [
        f"# {title}",
        "",
        f"- **bundle_kind**: `{bundle_kind}`",
        f"- **payload_sha256**: `{payload_digest}`",
        "",
        "## 文件清单",
        "",
        "| 文件路径 | 字节数 | 说明 | SHA-256 (前12位) |",
        "|---|---:|---|---|",
    ]
    for rel_path, content, topic in file_specs:
        index_lines.append(f"| `{rel_path}` | {len(content)} | {topic} | `{sha256(content).hexdigest()[:12]}` |")
    index_lines.extend([
        "",
        "仅读取本目录内冻结文件；按需核对后再完成输出。",
        "",
    ])
    index_md = "\n".join(index_lines)
    all_specs = [*file_specs, ("INDEX.md", index_md.encode("utf-8"), "冻结证据包导航索引")]
    result = _write_bundle_files(
        bundle_dir,
        file_specs=all_specs,
        manifest_meta={
            "bundle_kind": bundle_kind,
            "snapshot_id": packet_copy.get("snapshot_id"),
            "trade_date": packet_copy.get("trade_date"),
            "payload_sha256": payload_digest,
        },
        readonly=readonly,
    )
    result["index_markdown"] = index_md
    return result


def verify_evidence_bundle(bundle_dir: Path) -> dict[str, Any]:
    """Verify manifest integrity, containment, and SHA-256 checksums for every bundle file."""
    root = bundle_dir.resolve()
    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        raise ValueError(f"evidence_bundle_integrity_failed: missing manifest in {root}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"evidence_bundle_integrity_failed: invalid manifest: {exc}") from exc

    if manifest.get("schema_version") != BUNDLE_SCHEMA_VERSION:
        raise ValueError("evidence_bundle_integrity_failed: unsupported manifest schema_version")
    files = manifest.get("files")
    if not isinstance(files, list) or not files:
        raise ValueError("evidence_bundle_integrity_failed: manifest files missing")
    if _payload_sha256(files) != manifest.get("bundle_sha256"):
        raise ValueError("evidence_bundle_integrity_failed: bundle_sha256 mismatch")

    expected_paths: set[Path] = {manifest_path}
    for entry in files:
        if not isinstance(entry, Mapping):
            raise ValueError("evidence_bundle_integrity_failed: malformed file record")
        rel = entry.get("path")
        if not isinstance(rel, str) or not rel or rel == "manifest.json":
            raise ValueError("evidence_bundle_integrity_failed: invalid relative path")
        raw_target = root / rel
        if raw_target.is_symlink():
            raise ValueError(f"evidence_bundle_integrity_failed: symlink forbidden: {rel}")
        target = raw_target.resolve()
        if not target.is_relative_to(root) or not target.is_file():
            raise ValueError(f"evidence_bundle_integrity_failed: missing or escaped file: {rel}")
        content = target.read_bytes()
        if len(content) != entry.get("bytes") or sha256(content).hexdigest() != entry.get("sha256"):
            raise ValueError(f"evidence_bundle_integrity_failed: checksum mismatch for {rel}")
        expected_paths.add(target)

    for item in root.rglob("*"):
        if item.is_symlink():
            raise ValueError(f"evidence_bundle_integrity_failed: unexpected symlink: {item}")
        if item.is_file() and item.resolve() not in expected_paths:
            raise ValueError(f"evidence_bundle_integrity_failed: unexpected file added: {item.relative_to(root)}")

    return manifest


__all__ = [
    "BUNDLE_SCHEMA_VERSION",
    "export_packet_evidence_bundle",
    "export_research_evidence_bundle",
    "verify_evidence_bundle",
]
