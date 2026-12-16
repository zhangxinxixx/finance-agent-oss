import { fetchJson } from "@/adapters/apiClient";

export type MarketFundsAvailability = "available" | "partial" | "unavailable";

export interface MarketSourceRefItem {
  source: string | null;
  label: string | null;
  url: string | null;
  source_ref: string | null;
  observed_at: string | null;
}

export interface MarketEtfFundSummary {
  ticker: string;
  fund_name: string;
  status: MarketFundsAvailability;
  observation_date: string | null;
  previous_date: string | null;
  weekly_anchor_date: string | null;
  holdings_tonnes: number | null;
  daily_change_tonnes: number | null;
  weekly_change_tonnes: number | null;
  shares_outstanding: number | null;
  shares_delta: number | null;
  nav_per_share: number | null;
  total_net_assets_usd: number | null;
  verification_status: string | null;
  source_refs: MarketSourceRefItem[];
  reason: string | null;
}

export interface MarketEtfHistoryPoint {
  observation_date: string;
  ticker: string;
  holdings_tonnes: number | null;
  daily_change_tonnes: number | null;
  weekly_change_tonnes: number | null;
  source: string | null;
}

export interface MarketCotHistoryPoint {
  report_date: string;
  managed_money_net: number | null;
  managed_money_net_change: number | null;
  managed_money_long: number | null;
  managed_money_short: number | null;
  open_interest: number | null;
}

export type MarketCotReportType = "combined" | "futures_only";

export interface MarketCotReportSummary {
  status: MarketFundsAvailability;
  report_type: MarketCotReportType;
  report_date: string | null;
  previous_report_date: string | null;
  as_of: string | null;
  freshness_status: string | null;
  managed_money_net: number | null;
  managed_money_net_change: number | null;
  managed_money_long: number | null;
  managed_money_short: number | null;
  open_interest: number | null;
  open_interest_change: number | null;
  source_refs: MarketSourceRefItem[];
  warnings: string[];
  history: MarketCotHistoryPoint[];
}

export interface MarketFundsSummaryResponse {
  status: MarketFundsAvailability;
  etf: {
    status: MarketFundsAvailability;
    funds: MarketEtfFundSummary[];
    history: MarketEtfHistoryPoint[];
  };
  cot: {
    status: MarketFundsAvailability;
    default_report_type: MarketCotReportType;
    reports: {
      combined: MarketCotReportSummary | null;
      futures_only: MarketCotReportSummary | null;
    };
  };
  warnings: string[];
}

export interface MarketStructureQuoteItem {
  symbol: string;
  label: string;
  status: MarketFundsAvailability;
  value: number | null;
  unit: string | null;
  change_pct: number | null;
  observed_at: string | null;
  observation_date: string | null;
  source: string | null;
  source_url: string | null;
  source_refs: MarketSourceRefItem[];
  reason: string | null;
}

export interface MarketStructureRatio {
  status: MarketFundsAvailability;
  value: number | null;
  same_window: boolean | null;
  note: string | null;
}

export interface MarketStructureFactor {
  key: string;
  label: string;
  status: MarketFundsAvailability;
  reading: string | null;
  observed_at: string | null;
  source: string | null;
  boundary_note: string | null;
}

export interface MarketStructureSummaryResponse {
  status: MarketFundsAvailability;
  quotes: {
    xauusd: MarketStructureQuoteItem | null;
    xagusd: MarketStructureQuoteItem | null;
  };
  gold_silver_ratio: MarketStructureRatio;
  factors: MarketStructureFactor[];
  warnings: string[];
}

type UnknownRecord = Record<string, unknown>;

function asRecord(value: unknown): UnknownRecord | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as UnknownRecord)
    : null;
}

function asStringOrNull(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const trimmed = value.trim();
  return trimmed.length > 0 ? trimmed : null;
}

function asNumberOrNull(value: unknown): number | null {
  if (typeof value === "number") {
    return Number.isFinite(value) ? value : null;
  }
  if (typeof value === "string") {
    const cleaned = value.trim().replace(/,/g, "");
    if (!cleaned) return null;
    const parsed = Number(cleaned);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
}

function asBooleanOrNull(value: unknown): boolean | null {
  return typeof value === "boolean" ? value : null;
}

function asAvailability(value: unknown): MarketFundsAvailability {
  const normalized = asStringOrNull(value)?.toLowerCase();
  if (normalized === "available" || normalized === "ok" || normalized === "fresh") {
    return "available";
  }
  if (normalized === "partial" || normalized === "degraded" || normalized === "warn" || normalized === "stale") {
    return "partial";
  }
  return "unavailable";
}

function asStringList(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value
    .map((item) => asStringOrNull(item))
    .filter((item): item is string => item !== null);
}

export function safeExternalUrl(value: unknown): string | null {
  const raw = asStringOrNull(value);
  if (!raw) return null;
  try {
    const parsed = new URL(raw);
    if ((parsed.protocol === "https:" || parsed.protocol === "http:") && !parsed.username && !parsed.password) {
      return parsed.href;
    }
    return null;
  } catch {
    return null;
  }
}

function normalizeSourceRefs(value: unknown): MarketSourceRefItem[] {
  if (!Array.isArray(value)) return [];
  const items: MarketSourceRefItem[] = [];
  for (const entry of value) {
    if (typeof entry === "string") {
      const trimmed = entry.trim();
      if (!trimmed) continue;
      items.push({
        source: null,
        label: trimmed,
        url: safeExternalUrl(trimmed),
        source_ref: trimmed,
        observed_at: null,
      });
      continue;
    }
    const record = asRecord(entry);
    if (!record) continue;
    const url = safeExternalUrl(record.url ?? record.source_url ?? record.href ?? record.reference);
    const source = asStringOrNull(record.source ?? record.provider ?? record.source_name);
    const label = asStringOrNull(record.label ?? record.name ?? record.title) ?? source;
    const sourceRef = asStringOrNull(record.source_ref ?? record.ref ?? record.reference);
    const observedAt = asStringOrNull(record.observed_at ?? record.as_of ?? record.observation_date);
    if (source || label || url || sourceRef) {
      items.push({ source, label, url, source_ref: sourceRef, observed_at: observedAt });
    }
  }
  return items;
}

function normalizeEtfFund(raw: unknown): MarketEtfFundSummary | null {
  const record = asRecord(raw);
  if (!record) return null;
  const ticker = asStringOrNull(record.ticker) ?? "UNKNOWN";
  return {
    ticker: ticker.toUpperCase(),
    fund_name: asStringOrNull(record.fund_name ?? record.name) ?? ticker.toUpperCase(),
    status: asAvailability(record.status),
    observation_date: asStringOrNull(record.observation_date),
    previous_date: asStringOrNull(record.previous_date),
    weekly_anchor_date: asStringOrNull(record.weekly_anchor_date),
    holdings_tonnes: asNumberOrNull(record.holdings_tonnes),
    daily_change_tonnes: asNumberOrNull(record.daily_change_tonnes),
    weekly_change_tonnes: asNumberOrNull(record.weekly_change_tonnes),
    shares_outstanding: asNumberOrNull(record.shares_outstanding),
    shares_delta: asNumberOrNull(record.shares_delta),
    nav_per_share: asNumberOrNull(record.nav_per_share),
    total_net_assets_usd: asNumberOrNull(record.total_net_assets_usd),
    verification_status: asStringOrNull(record.verification_status),
    source_refs: normalizeSourceRefs(record.source_refs),
    reason: asStringOrNull(record.reason),
  };
}

function normalizeEtfHistoryPoint(raw: unknown): MarketEtfHistoryPoint | null {
  const record = asRecord(raw);
  if (!record) return null;
  const observationDate = asStringOrNull(record.observation_date ?? record.date);
  if (!observationDate) return null;
  return {
    observation_date: observationDate,
    ticker: (asStringOrNull(record.ticker) ?? "GLD").toUpperCase(),
    holdings_tonnes: asNumberOrNull(record.holdings_tonnes),
    daily_change_tonnes: asNumberOrNull(record.daily_change_tonnes),
    weekly_change_tonnes: asNumberOrNull(record.weekly_change_tonnes),
    source: asStringOrNull(record.source),
  };
}

function normalizeCotHistoryPoint(raw: unknown): MarketCotHistoryPoint | null {
  const record = asRecord(raw);
  if (!record) return null;
  const reportDate = asStringOrNull(record.report_date ?? record.date);
  if (!reportDate) return null;
  return {
    report_date: reportDate,
    managed_money_net: asNumberOrNull(record.managed_money_net),
    managed_money_net_change: asNumberOrNull(record.managed_money_net_change),
    managed_money_long: asNumberOrNull(record.managed_money_long),
    managed_money_short: asNumberOrNull(record.managed_money_short),
    open_interest: asNumberOrNull(record.open_interest),
  };
}

function normalizeCotReport(raw: unknown, fallbackType: MarketCotReportType): MarketCotReportSummary | null {
  const record = asRecord(raw);
  if (!record) return null;
  const rawType = asStringOrNull(record.report_type);
  if (rawType && rawType !== fallbackType) return null;
  const rawHistory = Array.isArray(record.history) ? record.history : [];
  const history = rawHistory
    .map(normalizeCotHistoryPoint)
    .filter((item): item is MarketCotHistoryPoint => item !== null)
    .sort((a, b) => a.report_date.localeCompare(b.report_date));

  return {
    status: asAvailability(record.status),
    report_type: fallbackType,
    report_date: asStringOrNull(record.report_date),
    previous_report_date: asStringOrNull(record.previous_report_date),
    as_of: asStringOrNull(record.as_of),
    freshness_status: asStringOrNull(record.freshness_status),
    managed_money_net: asNumberOrNull(record.managed_money_net),
    managed_money_net_change: asNumberOrNull(record.managed_money_net_change),
    managed_money_long: asNumberOrNull(record.managed_money_long),
    managed_money_short: asNumberOrNull(record.managed_money_short),
    open_interest: asNumberOrNull(record.open_interest),
    open_interest_change: asNumberOrNull(record.open_interest_change),
    source_refs: normalizeSourceRefs(record.source_refs),
    warnings: asStringList(record.warnings),
    history,
  };
}

export function normalizeMarketFundsSummary(raw: unknown): MarketFundsSummaryResponse {
  const record = asRecord(raw);
  if (!record) {
    throw new Error("资金持仓汇总数据结构无效");
  }

  const etfRaw = asRecord(record.etf);
  const funds = Array.isArray(etfRaw?.funds)
    ? etfRaw.funds.map(normalizeEtfFund).filter((item): item is MarketEtfFundSummary => item !== null)
    : [];
  const etfHistory = Array.isArray(etfRaw?.history)
    ? etfRaw.history
        .map(normalizeEtfHistoryPoint)
        .filter((item): item is MarketEtfHistoryPoint => item !== null)
        .sort((a, b) => a.observation_date.localeCompare(b.observation_date))
    : [];

  const cotRaw = asRecord(record.cot);
  const reportsRaw = asRecord(cotRaw?.reports);
  const defaultReportType: MarketCotReportType =
    asStringOrNull(cotRaw?.default_report_type) === "futures_only" ? "futures_only" : "combined";

  return {
    status: asAvailability(record.status),
    etf: {
      status: asAvailability(etfRaw?.status),
      funds,
      history: etfHistory,
    },
    cot: {
      status: asAvailability(cotRaw?.status),
      default_report_type: defaultReportType,
      reports: {
        combined: normalizeCotReport(reportsRaw?.combined, "combined"),
        futures_only: normalizeCotReport(reportsRaw?.futures_only, "futures_only"),
      },
    },
    warnings: asStringList(record.warnings),
  };
}

function normalizeQuoteItem(raw: unknown, fallbackSymbol: string, fallbackLabel: string): MarketStructureQuoteItem | null {
  const record = asRecord(raw);
  if (!record) return null;
  const sourceRefs = normalizeSourceRefs(record.source_refs);
  const sourceUrl = safeExternalUrl(record.source_url ?? record.url) ?? sourceRefs.find((ref) => ref.url)?.url ?? null;
  return {
    symbol: (asStringOrNull(record.symbol ?? record.instrument) ?? fallbackSymbol).toUpperCase(),
    label: asStringOrNull(record.label ?? record.name) ?? fallbackLabel,
    status: asAvailability(record.status),
    value: asNumberOrNull(record.value ?? record.price ?? record.latest_value),
    unit: asStringOrNull(record.unit),
    change_pct: asNumberOrNull(record.change_pct),
    observed_at: asStringOrNull(record.observed_at ?? record.as_of ?? record.time),
    observation_date: asStringOrNull(record.observation_date ?? record.latest_date),
    source: asStringOrNull(record.source ?? record.provider),
    source_url: sourceUrl,
    source_refs: sourceRefs,
    reason: asStringOrNull(record.reason),
  };
}

function normalizeStructureFactor(raw: unknown, index: number): MarketStructureFactor | null {
  const record = asRecord(raw);
  if (!record) return null;
  const label = asStringOrNull(record.label ?? record.name);
  const key = asStringOrNull(record.key) ?? `factor_${index}`;
  if (!label && !key) return null;
  return {
    key,
    label: label ?? key,
    status: asAvailability(record.status),
    reading: asStringOrNull(record.reading ?? record.value),
    observed_at: asStringOrNull(record.observed_at ?? record.as_of),
    source: asStringOrNull(record.source),
    boundary_note: asStringOrNull(record.boundary_note ?? record.note),
  };
}

export function normalizeMarketStructureSummary(raw: unknown): MarketStructureSummaryResponse {
  const record = asRecord(raw);
  if (!record) {
    throw new Error("结构性需求汇总数据结构无效");
  }

  const quotesRaw = asRecord(record.quotes);
  const ratioRaw = asRecord(record.gold_silver_ratio);
  const factorsRaw = Array.isArray(record.factors) ? record.factors : [];

  return {
    status: asAvailability(record.status),
    quotes: {
      xauusd: normalizeQuoteItem(quotesRaw?.xauusd, "XAUUSD", "现货黄金（XAUUSD）"),
      xagusd: normalizeQuoteItem(quotesRaw?.xagusd, "XAGUSD", "现货白银（XAGUSD）"),
    },
    gold_silver_ratio: {
      status: asAvailability(ratioRaw?.status),
      value: asNumberOrNull(ratioRaw?.value),
      same_window: asBooleanOrNull(ratioRaw?.same_window),
      note: asStringOrNull(ratioRaw?.note),
    },
    factors: factorsRaw
      .map((item, index) => normalizeStructureFactor(item, index))
      .filter((item): item is MarketStructureFactor => item !== null),
    warnings: asStringList(record.warnings),
  };
}

export async function fetchMarketFundsSummary(init?: RequestInit): Promise<MarketFundsSummaryResponse> {
  const raw = await fetchJson<unknown>("/api/market/funds/summary", init);
  return normalizeMarketFundsSummary(raw);
}

export async function fetchMarketStructureSummary(init?: RequestInit): Promise<MarketStructureSummaryResponse> {
  const raw = await fetchJson<unknown>("/api/market/structure/summary", init);
  return normalizeMarketStructureSummary(raw);
}
