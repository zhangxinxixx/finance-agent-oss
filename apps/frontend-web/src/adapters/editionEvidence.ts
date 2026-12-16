import { fetchReportDetail } from "./reports";
import { record, sameResearchInstant } from "./researchWorkbench";
import { validResearchTimestamp } from "./researchEvidence";
import type { ReportDetailResponse } from "@/types/reports";
import type { GoldWorkspace } from "@/types/gold-workspace";

type Row = Record<string, unknown>;
export type EditionIdentity = { reportId: string; runId: string; snapshotId: string; tradeDate: string; asOf: string };
export type EditionAnchor = { date: string; value: number; change: number };
export type EditionMetric = {
  key: string; label: string; unit: string; source: string | null; endDate: string | null;
  value: number | null; day: EditionAnchor | null; week: EditionAnchor | null;
};
export type CotScope = "futures_only" | "combined";
export type CotEvidence = {
  scope: CotScope; date: string; previous: string | null; source: string;
  positions: Array<{ label: string; long: number | null; short: number | null; net: number | null; previousNet: number | null; currentNet: number | null }>;
  openInterestChange: number | null;
};
export type PriorContext = {
  cadence: "daily" | "weekly"; status: "included" | "excluded" | "unverified"; reportId: string | null; cutoff: string | null;
  reason: string | null; rejections: Array<{ reason: string; count: number }>;
};
export type PriorZoneReview = {
  previousSnapshot: string; start: string; end: string; timeframe: string; ticker: string;
  lower: number; upper: number; events: { time: string; close: number; label: string }[];
};
export type EditionEvidence = {
  coordinatorSummary: string | null; excerpts: { title: string; paragraph: string }[]; metrics: EditionMetric[]; holdings: EditionMetric | null;
  jointResponse: { start: string; end: string; label: string } | null;
  positioning: CotEvidence[]; prior: PriorContext[]; priorZoneReviews: PriorZoneReview[];
};

const metricDefinitions = [
  ["US03M", "3个月国债", "%"], ["US02Y", "2年期国债", "%"], ["US05Y", "5年期国债", "%"],
  ["US10Y", "10年期国债", "%"], ["US30Y", "30年期国债", "%"],
  ["REAL5Y", "5年期实际利率", "%"], ["REAL10Y", "10年期实际利率", "%"], ["REAL30Y", "30年期实际利率", "%"],
  ["BREAKEVEN_10Y", "10年期通胀补偿", "%"], ["DXY", "美元指数", "index"],
  ["XAUUSD_DAILY", "XAUUSD 日线代理收盘", "USD/oz"],
  ["DXY_DAILY_PROXY", "美元指数日收盘", "index"], ["BROAD_DOLLAR", "广义美元", "index"],
  ["WTI_SPOT", "WTI 现货", "USD/bbl"], ["BRENT_SPOT", "Brent 现货", "USD/bbl"],
  ["SOFR", "隔夜融资利率", "%"], ["RESERVES", "准备金余额", "B"],
  ["HY_OAS", "高收益债信用利差", "%"], ["VIX", "VIX 指数", "index"],
  ["CPI", "消费价格指数", "index"], ["PCE", "个人消费支出价格指数", "index"],
  ["JOLTS", "职位空缺", "thousands"], ["INITIAL_CLAIMS", "初请失业金人数", "claims"],
  ["BREAKEVEN_5Y", "5年期通胀补偿", "%"], ["YIELD_SPREAD_2Y_3M", "2年减3个月利差", "%"],
  ["YIELD_SPREAD_10Y_2Y", "10年减2年利差", "%"], ["YIELD_SPREAD_30Y_10Y", "30年减10年利差", "%"],
  ["EFFR", "有效联邦基金利率", "%"], ["IORB", "准备金余额利率", "%"],
  ["SOFR_MINUS_IORB", "SOFR 减 IORB", "%"], ["EFFR_MINUS_IORB", "EFFR 减 IORB", "%"],
  ["TGA", "财政部一般账户余额", "B"], ["TGA_WEEKLY_AVERAGE", "财政部一般账户周均余额", "B"],
  ["ON_RRP_USAGE", "隔夜逆回购用量", "B"],
] as const;
const num = (v: unknown) => typeof v === "number" && Number.isFinite(v) ? v : null;
const text = (v: unknown) => typeof v === "string" && v.trim() ? v : null;
const records = (v: unknown) => Array.isArray(v) ? v.map(record) : [];

export function workspaceEditionBinding(edition: GoldWorkspace["research"]) {
  const identity = edition.research_identity;
  const fields = ["report_id", "run_id", "snapshot_id", "trade_date"] as const;
  if (identity?.binding?.status === "mismatched" || fields.some(key => identity?.[key] != null && identity[key] !== edition[key])) return "mismatched";
  if (identity?.data_as_of != null && edition.as_of != null && !sameResearchInstant(identity.data_as_of, edition.as_of)) return "mismatched";
  return fields.every(key => Boolean(edition[key]) && identity?.[key] === edition[key]) ? "matched" : "partial";
}

export function availableBy(value: unknown, cutoff: unknown, inclusive = true) {
  if (!validResearchTimestamp(value) || !validResearchTimestamp(cutoff)) return false;
  const difference = Date.parse(value) - Date.parse(cutoff);
  // Date.parse only resolves milliseconds. Keep sub-millisecond cutoffs ordered too.
  const subMs = (v: string) => (v.match(/\.(\d+)/)?.[1].slice(3) ?? "").replace(/0+$/, "");
  return difference < 0 || (difference === 0 && (inclusive ? subMs(value) <= subMs(cutoff) : subMs(value) < subMs(cutoff)));
}

function observedDay(value: unknown, lastDay: string) {
  return typeof value === "string" && value.length === 10 && validResearchTimestamp(value + "T00:00:00Z")
    && value <= lastDay ? value : null;
}

function sourceOf(row: Row) {
  return [...new Set(records(row.source_refs).map(ref => text(ref.source)).filter(Boolean))].join("、") || null;
}

function anchor(date: unknown, value: unknown, change: unknown, end: string | null): EditionAnchor | null {
  const start = end && observedDay(date, end);
  const base = num(value), delta = num(change);
  return start && end && start < end && base !== null && delta !== null ? { date: start, value: base, change: delta } : null;
}

function passportMetrics(daily: Row, validation: Row, lastDay: string): EditionMetric[] {
  const passport = records(daily.passport);
  const rejected = new Set(records(validation.field_rejections).map(item => item.path));
  const accepted = record(record(validation.domains).macro).symbols;
  return metricDefinitions.map(([key, label, unit]) => {
    const index = passport.findIndex(row => row.symbol === key);
    const row = passport[index];
    const path = `daily_research.passport[${index}]`;
    const source = row && sourceOf(row);
    const valid = row && Array.isArray(accepted) && accepted.includes(key) && !passport.slice(index + 1).some(other => other.symbol === key) && !rejected.has(path)
      && row.unit === unit && source && row.status === "fresh" && (row.lineage_status == null || row.lineage_status === "verified");
    const endDate = valid ? observedDay(row.observation_date, lastDay) : null;
    const value = endDate ? num(row.value) : null;
    // The bundle already contains the validated change. A missing endpoint or rejected
    // comparison has no substitute, even when the provider also returned a quote delta.
    const comparable = value !== null && row.lineage_status === "verified" && (row.change_unit == null || row.change_unit === unit);
    return { key, label, unit, source: source ?? null, endDate, value,
      day: comparable && !rejected.has(path + ".previous") ? anchor(row.previous_date, row.previous_value, row.change, endDate) : null,
      week: comparable && !rejected.has(path + ".weekly") ? anchor(row.weekly_anchor_date, row.weekly_anchor_value, row.weekly_change, endDate) : null };
  });
}

function fundHoldings(daily: Row, lastDay: string): EditionMetric | null {
  const fund = record(daily.official_etf);
  const date = observedDay(fund.gold_holdings_tonnes_reported_on, lastDay);
  const value = num(fund.gold_holdings_tonnes);
  const source = sourceOf(fund);
  if (fund.ticker !== "GLD" || fund.verification_status !== "official_primary" || !["available", "partial"].includes(String(fund.status))
      || !source || !date || value === null) return null;
  return { key: "GLD", label: "GLD 信托黄金持仓", unit: "吨", source, endDate: date, value,
    day: anchor(fund.gold_holdings_tonnes_previous_reported_on, fund.gold_holdings_tonnes_previous_value, fund.gold_holdings_tonnes_delta, date),
    week: anchor(fund.gold_holdings_tonnes_weekly_anchor_date, fund.gold_holdings_tonnes_weekly_anchor_value, fund.gold_holdings_tonnes_weekly_delta, date) };
}

function cotEvidence(daily: Row, lastDay: string): CotEvidence[] {
  const reports = record(daily.cot_reports);
  return (["futures_only", "combined"] as const).flatMap(scope => {
    const cot = record(reports[scope]);
    const date = observedDay(cot.report_date, lastDay), source = sourceOf(cot);
    if (!date || !source || cot.report_type !== scope || cot.quality_status !== "accepted" || cot.alignment_status !== "aligned" || cot.readiness !== "ready") return [];
    const start = observedDay(cot.previous_report_date, date);
    const previous = start && start < date ? start : null;
    const positions = [["managed_money", "管理基金"], ["producer_merchant", "生产商／贸易商"], ["swap_dealers", "掉期商"], ["other_reportables", "其他可报告账户"]].map(([key, label]) => {
      const group = record(cot[key]), delta = record(group.delta);
      const start = record(group.previous), end = record(group.latest);
      const comparable = previous && delta.unit === "contracts" && start.unit === "contracts" && end.unit === "contracts";
      const change = (key: string) => comparable && num(start[key]) !== null && num(end[key]) !== null ? num(delta[key]) : null;
      return { label, long: change("long"), short: change("short"), net: change("net"),
        previousNet: previous && start.unit === "contracts" ? num(start.net) : null, currentNet: end.unit === "contracts" ? num(end.net) : null };
    });
    const oi = record(cot.open_interest);
    return [{ scope, date, previous, source, positions,
      openInterestChange: previous && oi.unit === "contracts" && num(oi.previous) !== null && num(oi.value) !== null ? num(oi.delta) : null }];
  });
}

function priorContexts(input: Row, id: EditionIdentity): PriorContext[] {
  const saved = record(input.prior_report_contexts);
  if (saved.schema_version !== "gold_report_context.v1" || saved.asset !== "XAUUSD" || saved.current_snapshot_id !== id.snapshotId || !sameResearchInstant(saved.cutoff, id.asOf)) return [];
  const contexts = record(saved.contexts);
  return (["daily", "weekly"] as const).flatMap(cadence => {
    const row = record(contexts[cadence]);
    if (row.cadence !== cadence) return [];
    const included = row.status === "verified" && row.model_input_status === "included_full_body" && row.asset === "XAUUSD"
      && Boolean(text(row.report_id) && text(row.body)) && /^[a-f0-9]{64}$/i.test(String(row.verified_body_sha256))
      && availableBy(row.actual_cutoff, row.generated_at) && availableBy(row.generated_at, row.available_at) && availableBy(row.available_at, id.asOf, false);
    const status: PriorContext["status"] = included ? "included" : row.model_input_status === "not_included" ? "excluded" : "unverified";
    const reasons = record(record(row.details).rejected_reason_counts);
    return [{ cadence, status, reportId: included ? text(row.report_id) : null, cutoff: included ? text(row.actual_cutoff) : null,
      reason: text(row.reason_code), rejections: Object.entries(reasons).flatMap(([reason, n]) =>
        typeof n === "number" && Number.isSafeInteger(n) && n > 0 ? [{ reason, count: n }] : []) }];
  });
}

function savedJointResponse(input: Row, id: EditionIdentity, lastDay: string): EditionEvidence["jointResponse"] {
  const macro = record(record(input.gold_workflow).macro_causal);
  if (macro.schema_version !== "gold_macro_causal.v4" || macro.snapshot_id !== id.snapshotId || !sameResearchInstant(macro.as_of, id.asOf)) return null;
  const check = record(record(record(macro.engines).response).joint_channel_check);
  const start = observedDay(check.from, lastDay), end = observedDay(check.to, lastDay);
  if (!start || !end || start >= end) return null;
  if (check.status === "unavailable") return { start, end, label: "同窗证据不足" };
  if (check.status !== "observed" || !sourceOf(check)) return null;
  const label = ({ POSITIVE_QUALITATIVE_DIVERGENCE: "正向背离候选", NEGATIVE_QUALITATIVE_DIVERGENCE: "负向背离候选",
    NOT_CONFIRMED: "背离未确认" } as Record<string, string>)[String(check.divergence)];
  return label ? { start, end, label } : null;
}

const zoneEventLabels = new Map([
  ["ZONE_TEST", "触及区间并守住"], ["ZONE_BREAK", "收盘越界，待回测"],
  ["RECLAIM", "收回原边界"], ["RETEST_FAILED", "回测失败，角色翻转"],
]);

function priorZoneReviews(input: Row, id: EditionIdentity): PriorZoneReview[] {
  const workflow = record(input.gold_workflow);
  const prior = record(workflow.previous_research);
  const previousSnapshot = text(prior.snapshot_id), start = text(prior.snapshot_time);
  const pa = record(workflow.price_action);
  if (workflow.schema_version !== "gold_workflow.v2" || !sameResearchInstant(workflow.analysis_time, id.asOf)
      || prior.status !== "verified" || !start || !previousSnapshot || previousSnapshot === id.snapshotId
      || previousSnapshot !== record(input.input_snapshot_ids).previous_research || !availableBy(start, id.asOf, false)
      || pa.schema_version !== "price_action.v1") return [];

  return Object.entries(record(pa.timeframes)).flatMap(([timeframe, value]) => {
    const frame = record(value);
    const end = text(frame.latest_bar_time), ticker = text(frame.ticker);
    if (frame.status !== "available" || !ticker || !/(?:^|:)XAUUSD$/.test(ticker) || !end || !sameResearchInstant(frame.zone_known_at, start)
        || !availableBy(start, end, false) || !availableBy(end, id.asOf)) return [];
    return records(frame.zone_states).flatMap(zone => {
      const lower = num(zone.low), upper = num(zone.high);
      if (lower === null || upper === null || lower > upper) return [];
      const events = records(zone.events).flatMap(event => {
        const label = zoneEventLabels.get(String(event.type));
        const time = text(event.time), close = num(event.close);
        return label && time && close !== null && availableBy(start, time, false) && availableBy(time, end)
          ? [{ time, close, label }] : [];
      });
      return events.length ? [{ previousSnapshot, start, end, timeframe, ticker, lower, upper, events }] : [];
    });
  });
}

/** Passport, COT and joint-response rows are stored only on a gold macro daily bundle. */
export function macroDailyEditionIdentity(report: {
  report_id?: string | null; run_id?: string | null; snapshot_id?: string | null;
  trade_date?: string | null; as_of?: string | null;
} | null | undefined): EditionIdentity | null {
  if (!report?.report_id?.startsWith("gold_macro_daily:")) return null;
  const { report_id, run_id, snapshot_id, trade_date, as_of } = report;
  if (!report_id || !run_id || !snapshot_id || !trade_date || !as_of) return null;
  return { reportId: report_id, runId: run_id, snapshotId: snapshot_id, tradeDate: trade_date, asOf: as_of };
}

/** Read only the saved report bundle. The reader's independent current_context is never part of a frozen comparison. */
export function editionEvidence(detail: ReportDetailResponse, id: EditionIdentity): EditionEvidence {
  const bundle = record(detail.structured_payload), input = record(bundle.analysis_input);
  const validation = record(input.input_validation), daily = record(input.daily_research);
  if (detail.family !== "gold_macro_daily_markdown" || bundle.schema_version !== "gold_macro_daily_bundle.v1" || daily.schema_version !== "daily_research.v1") {
    throw new Error("该版本没有黄金宏观日报的结构化定量资料。");
  }
  const ri = detail.research_identity;
  if (detail.report_id !== id.reportId || detail.asset !== "XAUUSD" || ri?.binding?.status === "mismatched" ||
      [bundle, input].some(part => part.asset != null && part.asset !== "XAUUSD") ||
      [detail, bundle, input].some(part => part.run_id !== id.runId || part.snapshot_id !== id.snapshotId || part.trade_date !== id.tradeDate) ||
      (ri && ((ri.snapshot_id != null && ri.snapshot_id !== id.snapshotId) || (ri.run_id != null && ri.run_id !== id.runId) ||
              (ri.report_id != null && ri.report_id !== id.reportId) || (ri.trade_date != null && ri.trade_date !== id.tradeDate) ||
              (ri.data_as_of != null && !sameResearchInstant(ri.data_as_of, id.asOf)))) ||
      !sameResearchInstant(bundle.analysis_cutoff, id.asOf) || !sameResearchInstant(input.snapshot_time, id.asOf)) {
    throw new Error("报告与所选快照的身份或截止时间不一致，已关闭专题数据。");
  }
  if (validation.schema_version !== "analysis_input_validation.v1" || !availableBy(daily.as_of, id.asOf) || validation.can_analyze !== true ||
      !/^[a-f0-9]{64}$/i.test(String(bundle.input_sha256)) || bundle.input_sha256 !== validation.input_sha256 ||
      validation.source_snapshot_id !== id.snapshotId || validation.run_id !== id.runId || !sameResearchInstant(validation.cutoff, id.asOf) ||
      !["available", "partial", "live"].includes(detail.data_status) || ["blocked", "rejected"].includes(detail.review_status ?? "")) {
    throw new Error("该版报告未提供通过核对的研究输入。");
  }
  const lastDay = new Date(id.asOf).toISOString().slice(0, 10);
  const coordinator = record(bundle.coordinator);
  const coordinatorSummary = coordinator.snapshot_id === id.snapshotId && ["available", "partial", "ok"].includes(String(coordinator.status)) ? text(coordinator.summary) : null;
  const section = records(bundle.sections).find(s => s.section_id === "model_research" && ["available", "partial", "ok"].includes(String(s.status)));
  const excerpts = (text(section?.body) ?? "").split(/(?=^#{2,3}\s+)/m).flatMap(block => {
    const match = block.match(/^#{2,3}\s+([^\n]+)\n+([\s\S]*)/);
    const paragraph = match?.[2].trim().split(/\n\s*\n/)[0];
    return paragraph ? [{ title: match![1].trim(), paragraph }] : [];
  });
  return { coordinatorSummary, excerpts, jointResponse: savedJointResponse(input, id, lastDay),
    metrics: passportMetrics(daily, validation, lastDay), holdings: fundHoldings(daily, lastDay),
    positioning: record(record(validation.domains).positioning).status === "available" ? cotEvidence(daily, lastDay) : [],
    prior: priorContexts(input, id), priorZoneReviews: priorZoneReviews(input, id) };
}

export async function fetchEditionEvidence(id: EditionIdentity, signal: AbortSignal) {
  const detail = await fetchReportDetail(id.reportId, signal, "reader");
  return editionEvidence(detail, id);
}
