import type { MarketOddsEvidenceItemView, MarketOddsEvidenceViewModel } from "@/types/reports";

export const ODDS_STALE_AFTER_DAYS = 3;
const DAY_MS = 86_400_000;
const DATE = /^\d{4}-\d{2}-\d{2}$/;
const TIMESTAMP = /^\d{4}-\d{2}-\d{2}T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d+)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)$/;

function validDate(value: string): boolean {
  if (!DATE.test(value)) return false;
  const parsed = Date.parse(`${value}T00:00:00Z`);
  return Number.isFinite(parsed) && new Date(parsed).toISOString().slice(0, 10) === value;
}

export function oddsDataDate(evidence: MarketOddsEvidenceViewModel): string {
  return evidence.trade_date || evidence.as_of?.slice(0, 10) || "";
}

export function oddsSnapshotDate(evidence: MarketOddsEvidenceViewModel, now = Date.now()) {
  const raw = evidence.as_of?.trim();
  if (!raw) return { status: "missing", ageDays: null } as const;
  if (!TIMESTAMP.test(raw) || !validDate(raw.slice(0, 10)) || !Number.isFinite(now)
    || (evidence.trade_date && (!validDate(evidence.trade_date) || evidence.trade_date !== raw.slice(0, 10)))) {
    return { status: "invalid", ageDays: null } as const;
  }
  const timestamp = Date.parse(raw);
  if (!Number.isFinite(timestamp)) return { status: "invalid", ageDays: null } as const;
  if (timestamp > now) return { status: "future", ageDays: null } as const;
  const elapsed = now - timestamp;
  return { status: elapsed > ODDS_STALE_AFTER_DAYS * DAY_MS ? "stale" : "recent", ageDays: Math.floor(elapsed / DAY_MS) } as const;
}

export function oddsAgeDays(evidence: MarketOddsEvidenceViewModel, now = Date.now()): number | null {
  return oddsSnapshotDate(evidence, now).ageDays;
}

export function oddsSourceLabel(status: string | null | undefined): string {
  if (status === "single_source") return "单一来源 · 未独立交叉核验";
  if (status === "multi_source_supported") return "多源支持";
  if (status === "conflicted") return "来源存在冲突";
  return "来源状态未核验";
}

export function oddsSourceKindLabel(sourceKind: string | null | undefined): string {
  if (sourceKind === "polymarket_primary_odds") return "Polymarket 一手实时赔率";
  if (sourceKind === "jin10_external_market_odds") return "金十外部赔率归档";
  return "外部事件赔率";
}

export function formatOddsDeltaPp(delta: number | null | undefined): string | null {
  if (typeof delta !== "number" || !Number.isFinite(delta)) return null;
  const sign = delta > 0 ? "+" : "";
  return `${sign}${delta.toFixed(1)}pp`;
}

export function formatUsdCompact(value: number | null | undefined): string | null {
  if (typeof value !== "number" || !Number.isFinite(value) || value < 0) return null;
  if (value >= 1_000_000) return `$${(value / 1_000_000).toFixed(2)}M`;
  if (value >= 1_000) return `$${(value / 1_000).toFixed(1)}k`;
  return `$${value.toFixed(0)}`;
}

const ASSET_LABELS: Record<string, string> = {
  XAUUSD: "现货黄金",
  XAGUSD: "现货白银",
  WTI: "WTI 原油",
  BRENT: "布伦特原油",
  FED_POLICY_RATE: "美联储利率",
  MACRO_INFLATION: "美国通胀",
  MACRO_LABOR: "美国就业",
  MACRO_GROWTH: "美国宏观",
  GEOPOLITICS_IRAN: "中东地缘",
  STRAIT_OF_HORMUZ: "霍尔木兹海峡",
  GEOPOLITICS: "地缘局势",
  USDJPY: "美元/日元",
  EQUITY_TECH: "科技股",
  SPX: "标普 500",
  NDX: "纳斯达克 100",
  FEDWATCH: "CME FedWatch",
  CME_GOLD_OPTIONS: "CME 黄金期权",
};

const PROBABILITY_SEMANTICS_LABELS: Record<string, string> = {
  event_occurs_before_horizon: "期限内事件发生概率",
  ever_touch_before_horizon: "期限前曾触及目标位概率",
  settle_above_at_horizon: "到期结算高于目标值概率",
  settle_below_at_horizon: "到期结算低于目标值概率",
  end_in_range: "到期落入指定区间概率",
};

const FRESHNESS_LABELS: Record<string, string> = {
  fresh: "有效",
  stale: "接近过期",
  historical: "历史归档",
  expired: "期限已过",
};

const BLOCK_REASON_LABELS: Record<string, string> = {
  horizon_expired: "事件期限已截止",
  horizon_missing_or_invalid: "缺少有效截止期限",
  observation_time_missing_or_invalid: "缺少观测时间戳",
  freshness_stale: "快照超过 72 小时阈值",
  freshness_historical: "快照超过 7 天时效窗口",
  extraction_not_accepted: "VLM 提取仍待复核或未通过",
  event_semantics_incomplete: "事件目标值或概率口径字段不完整",
  evidence_anchor_incomplete: "缺少完整页码 / 图号 / OCR 原文锚点",
};

export function oddsAssetLabel(asset: string | null | undefined): string | null {
  if (!asset) return null;
  return ASSET_LABELS[asset] ?? null;
}

export function oddsProbabilitySemanticsLabel(value: string | null | undefined): string {
  if (!value) return "未提供";
  const mapped = PROBABILITY_SEMANTICS_LABELS[value];
  return mapped ? `${mapped}（${value}）` : value;
}

export function oddsFreshnessLabel(status: string | null | undefined): string {
  if (!status) return "未标明";
  return FRESHNESS_LABELS[status] ?? status;
}

export function oddsBlockReasonLabel(code: string): string {
  return BLOCK_REASON_LABELS[code] ?? code;
}

export function oddsEvidenceAccepted(evidence: MarketOddsEvidenceViewModel): boolean {
  return evidence.extraction_status === "accepted"
    && evidence.source_role === "supplemental_source"
    && ["single_source", "multi_source_supported"].includes(evidence.source_verification_status)
    && Boolean(evidence.article_id?.trim() && evidence.report_id?.trim());
}

export function validProbability(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 && value <= 1;
}

function acceptedItem(item: MarketOddsEvidenceItemView): boolean {
  // Accepted extraction must retain either a byte-backed JSON pointer anchor or a figure crop anchor.
  const hasJsonAnchor = item.anchor_kind === "json"
    && item.anchor_status === "anchored"
    && Boolean(item.source_sha256?.trim() && item.source_locator?.trim() && item.ocr_text?.trim());
  const hasFigureAnchor = Number.isInteger(item.page_no) && (item.page_no ?? 0) > 0
    && Boolean(item.figure_id?.trim() && item.ocr_text?.trim());
  return item.extraction_status === "accepted" && validProbability(item.probability)
    && Boolean(item.item_id && item.asset && item.outcome_label && item.predicate && item.probability_semantics)
    && (validDate(item.horizon_end) || (TIMESTAMP.test(item.horizon_end) && validDate(item.horizon_end.slice(0, 10)) && Number.isFinite(Date.parse(item.horizon_end))))
    && (hasJsonAnchor || hasFigureAnchor);
}

export function qualifiedOddsItems(evidence: MarketOddsEvidenceViewModel): MarketOddsEvidenceItemView[] {
  if (!oddsEvidenceAccepted(evidence)) return [];
  return evidence.groups.flatMap((group) => group.items).filter(acceptedItem);
}

export function topOddsItems(evidence: MarketOddsEvidenceViewModel, limit = 5): MarketOddsEvidenceItemView[] {
  return qualifiedOddsItems(evidence).sort((a, b) => {
    const moveA = typeof a.change_24h === "number" && Number.isFinite(a.change_24h) ? Math.abs(a.change_24h) : 0;
    const moveB = typeof b.change_24h === "number" && Number.isFinite(b.change_24h) ? Math.abs(b.change_24h) : 0;
    if (evidence.source_kind === "polymarket_primary_odds" && (moveA > 0 || moveB > 0)) {
      return (moveB * 2 + b.probability * 10) - (moveA * 2 + a.probability * 10);
    }
    return b.probability - a.probability;
  }).slice(0, Math.max(0, limit));
}

export function acceptedAnalysisReady(evidence: MarketOddsEvidenceViewModel, now = Date.now()): boolean {
  if (oddsSnapshotDate(evidence, now).status !== "recent" || !oddsEvidenceAccepted(evidence)) return false;
  const rawItems = evidence.groups.flatMap((group) => group.items);
  const qualifiedItems = qualifiedOddsItems(evidence);
  const analysis = evidence.analysis_context;
  const itemsReady = evidence.source_kind === "polymarket_primary_odds"
    ? qualifiedItems.length > 0 && qualifiedItems.some((item) => item.analysis_eligible === true && item.freshness_status === "fresh")
    : rawItems.length > 0 && qualifiedItems.length === rawItems.length
      && qualifiedItems.every((item) => item.analysis_eligible === true && item.freshness_status === "fresh");
  return itemsReady && analysis?.source === "accepted_agent_analysis" && analysis.quality_status === "accepted";
}

export function qualifiedOddsComparisons(evidence: MarketOddsEvidenceViewModel, now = Date.now()) {
  if (oddsSnapshotDate(evidence, now).status !== "recent") return [];
  const eligibleItems = new Map(qualifiedOddsItems(evidence)
    .filter((item) => item.analysis_eligible === true && item.freshness_status === "fresh")
    .map((item) => [item.item_id, item]));
  const requiredProof = ["underlying", "event_type", "predicate", "target_value", "target_unit", "probability_semantics", "horizon_start", "horizon_end"]
    .map((field) => `same_${field}`).concat("observation_time_within_limit");
  return (evidence.internal_comparisons ?? []).filter((item) =>
    eligibleItems.has(item.external_item_id ?? "") && Boolean(item.internal_event_id)
    && ["supports", "conflicts"].includes(item.comparison_status) && item.aggregation_allowed === false
    && validProbability(item.external_probability) && validProbability(item.internal_probability)
    && Number.isFinite(item.probability_gap) && Math.abs(item.probability_gap) <= 1
    && Array.isArray(item.reason_codes) && requiredProof.every((proof) => item.reason_codes.includes(proof))
    && Number.isFinite(item.observation_gap_hours) && (item.observation_gap_hours ?? -1) >= 0 && (item.observation_gap_hours ?? Infinity) <= 24
    // Validate the supplied values without deriving a new comparison or gap for display.
    && Math.abs(item.external_probability - eligibleItems.get(item.external_item_id ?? "")!.probability) < 1e-8
    && Math.abs(item.probability_gap - (item.external_probability - item.internal_probability)) < 1e-8);
}
