import { availableBy, editionEvidence } from "./editionEvidence";
import { isCMETradeDate } from "./cmeOptions";
import { record } from "./researchWorkbench";
import type { ReportDetailResponse } from "../types/reports";

const numeric = (value: unknown) => typeof value === "number" && Number.isFinite(value) ? value : null;
const string = (value: unknown) => typeof value === "string" && value.trim() ? value : null;
const rows = (value: unknown) => Array.isArray(value) ? value.map(record) : [];
const fields: Record<string, string> = {
  open_interest: "持仓量", oi_change: "公告 ΔOI", regular_volume: "常规成交", pnt_volume: "PNT",
};

const gexFactors = [
  ["F", "期货价格"], ["T", "剩余期限"], ["r", "贴现率"], ["iv", "隐含波动率"], ["open_interest", "持仓量"],
] as const;

function frozenSkew(value: unknown) {
  const row = record(value);
  return {
    atm: numeric(row.atm_iv), call25: numeric(row.CALL_25d_iv), put25: numeric(row.PUT_25d_iv),
    call10: numeric(row.CALL_10d_iv), put10: numeric(row.PUT_10d_iv),
    skew25: numeric(row.skew_25d_put_minus_call), skew10: numeric(row.skew_10d_put_minus_call),
  };
}

// This baseline is frozen inside the report. The daily workbench may use a
// different phase, strike range and discount convention for the same date.
function frozenComparison(analysis: Record<string, unknown>, expiries: string[], full: Record<string, unknown> | undefined) {
  const prior = record(record(analysis.edition_context).previous_bulletin);
  const phase = analysis.stage;
  const previousDate = prior.trade_date, currentDate = analysis.trade_date;
  const hashes = record(prior.source_sha256);
  const sources = record(analysis.sources);
  const previousNet = numeric(prior.prior_full_net_gex), currentNet = numeric(prior.current_full_net_gex);
  const frozenNet = numeric(full?.net_gex);
  const hasHash = (v: unknown) => typeof v === "string" && /^[a-f0-9]{64}$/i.test(v);
  if (prior.status !== "available" || (phase !== "FINAL" && phase !== "PRELIMINARY") || prior.phase !== phase ||
      !isCMETradeDate(previousDate) || !isCMETradeDate(currentDate) || previousDate >= currentDate ||
      !/^\d+$/.test(String(prior.bulletin)) || Number(prior.bulletin) + 1 !== Number(analysis.bulletin) ||
      previousNet === null || currentNet === null || frozenNet === null || currentNet.toFixed(2) !== frozenNet.toFixed(2) ||
      !["PG62", "PG64"].every(key => hasHash(hashes[key]) && hasHash(record(sources[key]).sha256))) return null;

  const oldContracts = record(prior.contracts), contracts = record(analysis.contracts);
  if (!expiries.length || new Set(expiries).size !== expiries.length ||
      Object.keys(oldContracts).length !== expiries.length || Object.keys(contracts).length !== expiries.length) return null;
  const months = [];
  for (const expiry of expiries) {
    const current = record(contracts[expiry]), previous = record(oldContracts[expiry]);
    const underlying = string(current.underlying);
    if (!underlying || previous.underlying !== underlying || !current.expiry || previous.expiry !== current.expiry) return null;
    months.push({ expiry, underlying, previous: frozenSkew(record(prior.skew)[expiry]), current: frozenSkew(record(analysis.skew)[expiry]) });
  }

  const attribution = record(prior.attribution);
  const amounts = record(attribution.effects_usd_per_1pct);
  const order = attribution.order;
  const ordered = attribution.status === "available" && Array.isArray(order) && order.length === gexFactors.length &&
    gexFactors.every(([key], i) => order[i] === key);
  const commonLegs = numeric(attribution.common_legs), newLegs = numeric(attribution.new_only_legs);
  const removedLegs = numeric(attribution.prior_only_legs);
  const paired = commonLegs !== null && commonLegs > 0 && newLegs !== null && newLegs >= 0 &&
    removedLegs !== null && removedLegs >= 0 && [commonLegs, newLegs, removedLegs].every(Number.isSafeInteger) &&
    commonLegs + newLegs === prior.current_rows && prior.current_rows === full?.rows &&
    commonLegs + removedLegs === prior.prior_rows;
  const effects = gexFactors.flatMap(([key, label]) => {
    const value = numeric(amounts[key]);
    return value === null ? [] : [{ label, value }];
  });
  return {
    currentDate, previousDate, phase, months, previousNet, currentNet, commonLegs, newLegs, removedLegs,
    effects: ordered && paired && effects.length === gexFactors.length ? effects : [],
  };
}

export type CMEFrozenComparisonData = NonNullable<ReturnType<typeof frozenComparison>>;

/** Bind the selected report first, then read its stored OG bulletin without a date lookup. */
export function cmeReportEvidence(detail: ReportDetailResponse, reportId: string) {
  if (detail.report_id !== reportId || detail.research_identity?.binding?.status === "mismatched" ||
      (["report_id", "run_id", "snapshot_id", "trade_date"] as const).some(key =>
        detail.research_identity?.[key] != null && detail.research_identity[key] !== detail[key])) {
    throw new Error("CME 报告身份与所选版本不一致。");
  }
  if (detail.data_status === "unavailable" || ["rejected", "blocked"].includes(detail.review_status ?? "")) {
    throw new Error("该报告的证据不可用，请查看原文的复核记录。");
  }
  const bundle = record(detail.structured_payload);
  let snapshot = bundle;
  const macro = detail.family === "gold_macro_daily_markdown";
  if (macro) {
    const asOf = detail.research_identity?.data_as_of ?? string(bundle.analysis_cutoff);
    if (!detail.run_id || !detail.snapshot_id || !detail.trade_date || !asOf) throw new Error("宏观报告缺少冻结身份。");
    editionEvidence(detail, { reportId, runId: detail.run_id, snapshotId: detail.snapshot_id, tradeDate: detail.trade_date, asOf });
    const input = record(bundle.analysis_input);
    const options = record(input.options);
    snapshot = record(options.data);
    const inputId = string(record(input.input_snapshot_ids).options);
    const domain = record(record(record(input.input_validation).domains).options);
    if (domain.status !== "available" || options.status !== "available" || !inputId || inputId !== snapshot.snapshot_id
        || (snapshot.generated_at != null && !availableBy(snapshot.generated_at, asOf))
        || !Array.isArray(detail.input_snapshot_ids) || !detail.input_snapshot_ids.includes(inputId)) {
      throw new Error("这份宏观报告缺少已核对的 CME 输入快照。");
    }
  } else {
    if (detail.family !== "cme_options_research_markdown") throw new Error("这份报告没有受支持的 CME 冻结证据。");
    if (!detail.run_id || bundle.run_id !== detail.run_id || !detail.snapshot_id || bundle.snapshot_id !== detail.snapshot_id ||
        !detail.trade_date || bundle.trade_date !== detail.trade_date) throw new Error("期权报告与封存分析的身份不一致。");
  }

  const source = record(snapshot.data_source);
  const date = string(snapshot.trade_date);
  const analysis = record(snapshot.cme_main_analysis);
  const main = snapshot.schema_version === "cme_main_analysis.v1";
  if (!main && snapshot.schema_version !== "cme_options_analysis.v2") throw new Error("本版未提供可读取的 CME 结构明细。");
  if (source.product !== "OG" || !date || (source.report_date != null && date !== source.report_date) ||
      (main && (date !== analysis.trade_date || source.status !== analysis.stage))) throw new Error("报告内的公告日期、版本或黄金产品身份不一致。");

  const summary = rows(analysis.summary);
  const full = summary.find(row => row.month === "combined" && row.scope === "full");
  const gex = record(snapshot.gex);
  const audit = record(record(snapshot.audit).black76_audit);
  const analysisRange = record(record(snapshot.parameters).analysis_range);
  const expiries = Array.isArray(source.expiries) ? source.expiries.filter((e): e is string => typeof e === "string") : [];
  const inputs = record(source.input_snapshot_ids);
  const documents = Object.entries(record(analysis.sources)).map(([section, value]) => {
    const saved = record(value);
    if (inputs[section] != null && inputs[section] !== saved.sha256) throw new Error(section + " 原件与报告锁定的摘要不一致。");
    return { section, pages: numeric(saved.pages), sha256: string(saved.sha256) };
  });

  const scopeLabel = (value: string | null) => value === "full" ? "全链" : value === "main" ? "主区" : value === "tail" ? "主区以外" : value ?? "—";
  const knownNote = (value: unknown, labels: Record<string, string>) => {
    const saved = record(value);
    const status = string(saved.status);
    const reason = string(saved.reason);
    if (!status && !reason) return null;
    return labels[reason ?? ""] ?? [status === "unavailable" ? "未提供" : status, reason].filter(Boolean).join("：");
  };
  return {
    title: detail.title, reportId, macro, snapshotId: string(snapshot.snapshot_id), date,
    comparison: main ? frozenComparison(analysis, expiries, full) : null,
    version: string(source.status), bulletin: string(analysis.bulletin) ?? numeric(analysis.bulletin), range: string(analysis.range_method),
    strikeMin: numeric(analysisRange.strike_min), strikeMax: numeric(analysisRange.strike_max),
    chainRows: numeric(main ? full?.rows : source.row_count),
    netGex: numeric(main ? full?.net_gex : record(gex.netgex_aggregate).net_gex),
    historical: detail.output_mode === "historical_replay" || detail.report_identity?.output_mode === "historical_replay",
    candidate: detail.output_mode === "candidate",
    dataStatus: detail.data_status,
    ranges: summary.filter(row => row.month === "combined").map(row => ({ scope: string(row.scope), rows: numeric(row.rows),
      modelled: numeric(row.modelled), netGex: numeric(row.net_gex) })),
    warnings: (detail.warnings ?? []).map(item => item.message), documents,
    expiries: expiries.map(month => {
      const contract = record(record(analysis.contracts)[month]);
      const model = record(audit[month]);
      const byExpiry = record(record(gex.by_expiry)[month]);
      const skew = main ? record(record(analysis.skew)[month]) : record(byExpiry.iv_skew);
      const f = numeric(main ? contract.F : model.F);
      return { month, underlying: string(contract.underlying), date: string(main ? contract.expiry : model.expiry_date),
        estimated: model.expiry_source === "estimated_from_delivery_month", f,
        fSource: f === null ? null : main ? "PG62 结算" : string(model.F_source),
        atm: numeric(skew.atm_iv), skew25: numeric(main ? skew.skew_25d_put_minus_call : skew.skew_25d),
        skew10: numeric(main ? skew.skew_10d_put_minus_call : skew.tail_skew_10d) };
    }),
    checks: rows(analysis.validation).map(row => ({
      expiry: string(row.expiry), side: string(row.side), field: fields[String(row.field)] ?? string(row.field),
      rows: numeric(row.rows), expected: numeric(row.expected), actual: numeric(row.actual),
      diff: numeric(row.diff), page: numeric(row.source_page),
    })),
    months: rows(analysis.summary).map(row => ({
      month: string(row.month) === "combined" ? "合计" : string(row.month) ?? "—",
      scope: scopeLabel(string(row.scope)), rows: numeric(row.rows), modelled: numeric(row.modelled),
      oi: numeric(row.oi), netGex: numeric(row.net_gex), deltaOz: numeric(row.dex_oz),
      vega: numeric(row.vega_usd_per_vol_point), theta: numeric(row.theta_usd_per_day),
    })),
    walls: rows(analysis.walls).map(row => ({
      expiry: string(row.expiry), strike: numeric(row.strike), oi: numeric(row.oi), change: numeric(row.abs_doi),
      regular: numeric(row.regular), pnt: numeric(row.pnt), gex: numeric(row.gex), score: numeric(row.wallscore),
    })),
    flows: rows(analysis.active_flow).map(row => ({
      expiry: string(row.expiry), right: string(row.option_type), strike: numeric(row.strike),
      main: row.main === true, change: numeric(row.oi_change), regular: numeric(row.regular_volume), pnt: numeric(row.pnt_volume),
    })),
    priorChain: knownNote(analysis.historical_comparison, {
      "no prior local qualified full chain": "未找到可直接比较的上期登记报告。同阶段公告对比仅使用本版封存的公告原件。",
    }),
    officialEvents: knownNote(analysis.official_events, {
      "calendar store unavailable": "事件日历库不可用，公告日的官方日程未并入本版。",
      "calendar publication after analysis cutoff": "日历发布晚于本版研究截止时间，未纳入本次分析。",
    }),
    greekScope: string(analysis.greek_scope) === "gross long-option gamma/vega/theta and signed long-option delta; not dealer position"
      ? "按多头期权计 Gamma、Vega、Theta，Delta 带符号；不是交易商持仓。" : string(analysis.greek_scope),
  };
}
