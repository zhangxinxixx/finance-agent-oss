import { fetchJson, ApiError } from "@/adapters/apiClient";
import type {
  MarketMonitorResponse,
  MarketAgentRegimeSummary,
  CrossAssetCalendar,
} from "@/types/market-monitor";
import type {
  MarketOddsEvidenceViewModel,
  MarketOddsHistoryResponse,
} from "@/types/reports";

const MARKET_MONITOR_OVERVIEW_PATH = "/api/market/monitor";
const MARKET_MONITOR_HISTORY_PATH = "/api/market/monitor/history";
export const EXTERNAL_MARKET_ODDS_LATEST_PATH = "/api/market-odds/external/latest";
export const EXTERNAL_MARKET_ODDS_HISTORY_PATH = "/api/market-odds/external/history";
export const EXTERNAL_MARKET_ODDS_SNAPSHOT_PATH = "/api/market-odds/external/snapshot";

type RawMarketAgentRegimeSummary = {
  agent_name?: unknown;
  created_at?: unknown;
  regime?: unknown;
  regime_label?: unknown;
  regime_short_label?: unknown;
  label_zh?: unknown;
  confidence?: unknown;
  summary?: unknown;
  key_drivers?: unknown;
  llm_model?: unknown;
  llm_elapsed_seconds?: unknown;
  run_id?: unknown;
  snapshot_id?: unknown;
};

function asString(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}

function asOptionalString(value: unknown): string | null {
  return typeof value === "string" && value.trim().length > 0 ? value : null;
}

function asNumberOrNull(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function asStringList(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return value.filter((item): item is string => typeof item === "string" && item.trim().length > 0);
}

function normalizeAgentMarketRegime(raw: RawMarketAgentRegimeSummary | null | undefined): MarketAgentRegimeSummary | null {
  if (!raw) return null;
  const fallbackLabel = asOptionalString(raw.label_zh) ?? "市场阶段待生成";
  return {
    agentName: asOptionalString(raw.agent_name),
    regime: asString(raw.regime, "unknown"),
    regimeLabel: asString(raw.regime_label, fallbackLabel),
    regimeShortLabel: asOptionalString(raw.regime_short_label),
    labelZh: asOptionalString(raw.label_zh),
    confidence: asNumberOrNull(raw.confidence),
    summary: asString(raw.summary),
    keyDrivers: asStringList(raw.key_drivers),
    llmModel: asOptionalString(raw.llm_model),
    llmElapsedSeconds: asNumberOrNull(raw.llm_elapsed_seconds),
    createdAt: asOptionalString(raw.created_at),
    runId: asOptionalString(raw.run_id),
    snapshotId: asOptionalString(raw.snapshot_id),
  };
}

function normalizeOverviewResponse(raw: unknown): MarketMonitorResponse {
  if (
    !raw
    || typeof raw !== "object"
    || !Array.isArray((raw as { metrics?: unknown }).metrics)
    || !Array.isArray((raw as { source_trace?: unknown }).source_trace)
    || (raw as { metrics: unknown[] }).metrics.some((metric) => !metric || typeof metric !== "object")
  ) {
    throw new ApiError("市场监控总览数据结构无效", { url: MARKET_MONITOR_OVERVIEW_PATH });
  }

  const payload = raw as MarketMonitorResponse & { agent_market_regime?: RawMarketAgentRegimeSummary | null };
  const realtimeRegime = payload.realtime_regime;
  const primaryDriver = payload.primary_driver;
  return {
    ...payload,
    metrics: payload.metrics.map((metric) => ({
      ...metric,
      // A missing observation date is a real gap. Keep it null so the UI
      // renders an unavailable date instead of inferring it from generated_at.
      latest_date: asOptionalString(metric.latest_date),
    })),
    agent_market_regime: normalizeAgentMarketRegime(payload.agent_market_regime),
    realtime_regime: realtimeRegime
      ? {
          regime: asString(realtimeRegime.regime),
          regime_short_label: asOptionalString((realtimeRegime as Record<string, unknown>).regime_short_label),
          label_zh: asOptionalString((realtimeRegime as Record<string, unknown>).label_zh),
          confidence: asNumberOrNull(realtimeRegime.confidence),
          available: Boolean(realtimeRegime.available),
        }
      : null,
    primary_driver: primaryDriver
      ? {
          driver: asString(primaryDriver.driver),
          secondary: asOptionalString(primaryDriver.secondary),
          confidence: asNumberOrNull(primaryDriver.confidence),
        }
      : null,
  };
}

export async function fetchMarketMonitorData({ signal }: Pick<RequestInit, "signal"> = {}): Promise<MarketMonitorResponse> {
  const payload = await fetchJson<unknown>(MARKET_MONITOR_OVERVIEW_PATH, { signal });
  return normalizeOverviewResponse(payload);
}

export async function fetchLatestExternalMarketOdds(init?: RequestInit): Promise<MarketOddsEvidenceViewModel | null> {
  try {
    return await fetchJson<MarketOddsEvidenceViewModel>(EXTERNAL_MARKET_ODDS_LATEST_PATH, init);
  } catch (error) {
    if (error instanceof ApiError && error.status === 404 && error.responseBody) {
      // Only the documented empty archive is a missing observation. A missing route is a service error.
      let detail: unknown;
      try { detail = JSON.parse(error.responseBody)?.detail; } catch { throw error; }
      if (detail === "External market odds evidence not found") return null;
    }
    throw error;
  }
}

export async function fetchExternalMarketOddsHistory(limit = 20, init?: RequestInit): Promise<MarketOddsHistoryResponse> {
  return await fetchJson<MarketOddsHistoryResponse>(
    `${EXTERNAL_MARKET_ODDS_HISTORY_PATH}?limit=${encodeURIComponent(String(limit))}`,
    init,
  );
}

export async function fetchExternalMarketOddsSnapshot(
  tradeDate: string,
  articleId: string,
  init?: RequestInit,
): Promise<MarketOddsEvidenceViewModel> {
  return await fetchJson<MarketOddsEvidenceViewModel>(
    `${EXTERNAL_MARKET_ODDS_SNAPSHOT_PATH}?trade_date=${encodeURIComponent(tradeDate)}&article_id=${encodeURIComponent(articleId)}`,
    init,
  );
}

export interface MarketMonitorHistoryPoint {
  date: string;
  BRENT?: number | null;
  XAUUSD?: number | null;
  xauusd_ohlc?: {
    open: number;
    high: number;
    low: number;
    close: number;
  } | null;
  DXY?: number | null;
  USD_BROAD?: number | null;
  US03M?: number | null;
  US10Y?: number | null;
  US02Y?: number | null;
  US05Y?: number | null;
  US30Y?: number | null;
  REAL_10Y?: number | null;
  REAL10Y?: number | null;
  T10YIE?: number | null;
  YIELD_SPREAD_10Y_2Y?: number | null;
  YIELD_SPREAD_2Y_3M?: number | null;
  YIELD_SPREAD_30Y_10Y?: number | null;
  GLD_HOLDINGS?: number | null;
}

export interface MarketMonitorHistoryResponse {
  generated_at: string;
  timeframe?: string;
  resolution?: string;
  window?: {
    start_date?: string | null;
    end_date?: string | null;
    as_of?: string | null;
    date_basis?: string | null;
    limit_policy?: string | null;
  };
  source_timeframe?: string;
  series: MarketMonitorHistoryPoint[];
  available_points: number;
  available_fields: string[];
  degraded: boolean;
  message: string;
  data_gaps?: string[];
  coverage_note?: string | null;
  normalization_errors?: string[];
  series_sources?: Record<string, { source: string; symbol: string; unit: string; basis: string }>;
  field_coverage?: Record<string, number>;
  invalid_fields?: Array<{ date: string; field: string; reason: string }>;
  invalid_numeric_fields?: Array<{ date: string; field: string; reason: string }>;
  source_trace?: Array<Record<string, unknown>>;
  series_metadata?: Record<string, {
    field?: string;
    source?: string | null;
    symbol?: string | null;
    provider_symbol?: string | null;
    unit: string;
    native_frequency: string | null;
    valid_points: number;
    observed_points: number;
    observed_start?: string | null;
    observed_end?: string | null;
    actual_start: string | null;
    actual_end: string | null;
    latest_observation_date?: string | null;
    rejection_reasons?: Record<string, number>;
    calendar_status?: string;
    coverage_ratio?: number | null;
    coverage_reason?: string;
    observations?: Array<{
      date: string;
      value: number | null;
      qualified: boolean;
      quality_status: string;
      reason: string | null;
      unit: string | null;
      frequency: string | null;
      source: string | null;
      symbol: string | null;
      retrieved_at?: string | null;
      published_at?: string | null;
      raw_ref?: Record<string, unknown> | null;
      provider_symbol?: string | null;
      version_sha256?: string | null;
    }>;
    line_eligible: boolean;
    expected_calendar_known: boolean;
    gap_reason: string;
  }>;
}

function normalizeHistoryPoint(value: unknown): MarketMonitorHistoryPoint | null {
  const row = value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
  const date = asOptionalString(row.date);
  if (!date) return null;
  const keys = [
    "XAUUSD", "DXY", "BRENT", "USD_BROAD", "US03M", "US02Y", "US05Y", "US10Y", "US30Y",
    "REAL_10Y", "REAL10Y", "T10YIE", "YIELD_SPREAD_10Y_2Y", "YIELD_SPREAD_2Y_3M",
    "YIELD_SPREAD_30Y_10Y", "GLD_HOLDINGS",
  ] as const;
  const point: MarketMonitorHistoryPoint = { date };
  keys.forEach(key => { point[key] = asNumberOrNull(row[key]); });
  const ohlc = row.xauusd_ohlc && typeof row.xauusd_ohlc === "object" && !Array.isArray(row.xauusd_ohlc)
    ? row.xauusd_ohlc as Record<string, unknown> : null;
  point.xauusd_ohlc = ohlc && ["open", "high", "low", "close"].every(key => asNumberOrNull(ohlc[key]) !== null)
    ? {
        open: asNumberOrNull(ohlc.open) as number,
        high: asNumberOrNull(ohlc.high) as number,
        low: asNumberOrNull(ohlc.low) as number,
        close: asNumberOrNull(ohlc.close) as number,
      }
    : null;
  return point;
}

export function normalizeMarketMonitorHistory(value: unknown): MarketMonitorHistoryResponse {
  const raw = value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
  const rows = Array.isArray(raw.series) ? raw.series.map(normalizeHistoryPoint).filter((row): row is MarketMonitorHistoryPoint => row !== null) : [];
  const fieldCoverage = raw.field_coverage && typeof raw.field_coverage === "object" && !Array.isArray(raw.field_coverage)
    ? Object.fromEntries(Object.entries(raw.field_coverage).filter(([, count]) => typeof count === "number" && Number.isFinite(count))) as Record<string, number>
    : {};
  const metadata = raw.series_metadata && typeof raw.series_metadata === "object" && !Array.isArray(raw.series_metadata)
    ? raw.series_metadata as MarketMonitorHistoryResponse["series_metadata"]
    : undefined;
  return {
    generated_at: asString(raw.generated_at, ""),
    timeframe: asOptionalString(raw.timeframe) ?? undefined,
    resolution: asOptionalString(raw.resolution) ?? undefined,
    window: raw.window && typeof raw.window === "object" && !Array.isArray(raw.window) ? {
      start_date: asOptionalString((raw.window as Record<string, unknown>).start_date),
      end_date: asOptionalString((raw.window as Record<string, unknown>).end_date),
      as_of: asOptionalString((raw.window as Record<string, unknown>).as_of),
      date_basis: asOptionalString((raw.window as Record<string, unknown>).date_basis),
      limit_policy: asOptionalString((raw.window as Record<string, unknown>).limit_policy),
    } : undefined,
    source_timeframe: asOptionalString(raw.source_timeframe) ?? undefined,
    series: rows,
    normalization_errors: !Array.isArray(raw.series) ? ["历史响应缺少序列数组，已拒绝该窗口。"]
      : rows.length !== raw.series.length ? ["历史响应存在缺少日期的记录，拒绝连接或绘制该窗口。"] : [],
    available_points: typeof raw.available_points === "number" && Number.isFinite(raw.available_points) ? raw.available_points : rows.length,
    available_fields: asStringList(raw.available_fields),
    degraded: raw.degraded === true,
    message: asString(raw.message),
    data_gaps: asStringList(raw.data_gaps),
    coverage_note: asOptionalString(raw.coverage_note),
    series_sources: raw.series_sources && typeof raw.series_sources === "object" && !Array.isArray(raw.series_sources)
      ? raw.series_sources as MarketMonitorHistoryResponse["series_sources"] : undefined,
    field_coverage: fieldCoverage,
    invalid_fields: Array.isArray(raw.invalid_fields) ? raw.invalid_fields.map(item => {
      const row = item && typeof item === "object" && !Array.isArray(item) ? item as Record<string, unknown> : {};
      return { date: asString(row.date), field: asString(row.field), reason: asString(row.reason) };
    }) : undefined,
    invalid_numeric_fields: Array.isArray(raw.invalid_numeric_fields) ? raw.invalid_numeric_fields.map(item => {
      const row = item && typeof item === "object" && !Array.isArray(item) ? item as Record<string, unknown> : {};
      return { date: asString(row.date), field: asString(row.field), reason: asString(row.reason) };
    }) : undefined,
    source_trace: Array.isArray(raw.source_trace) ? raw.source_trace.filter(item => item && typeof item === "object") as Array<Record<string, unknown>> : undefined,
    series_metadata: metadata,
  };
}

export async function fetchMarketMonitorHistory(timeframe = "1M", limit = 30, init?: RequestInit): Promise<MarketMonitorHistoryResponse> {
  return normalizeMarketMonitorHistory(await fetchJson<unknown>(
    `${MARKET_MONITOR_HISTORY_PATH}?timeframe=${encodeURIComponent(timeframe)}&limit=${limit}`,
    init,
  ));
}

export function normalizeCrossAssetCalendar(value: unknown): CrossAssetCalendar {
  const raw = value && typeof value === "object" ? value as Record<string, unknown> : {};
  const freshness = raw.freshness && typeof raw.freshness === "object" ? raw.freshness as Record<string, unknown> : {};
  return {
    status: asOptionalString(raw.status) ?? "unknown",
    generated_at: asOptionalString(raw.generated_at),
    is_stale: freshness.is_stale === true || raw.status === "stale",
    events: (Array.isArray(raw.events) ? raw.events : []).map((item, index) => {
      const event = item && typeof item === "object" ? item as Record<string, unknown> : {};
      return {
        id: asOptionalString(event.event_id) ?? `calendar-${index}`,
        title: asString(event.title),
        event_date: asOptionalString(event.event_date),
        start_date: asOptionalString(event.start_date),
        pub_time: asOptionalString(event.pub_time),
        timezone: asOptionalString(event.timezone),
        time_precision: asOptionalString(event.time_precision),
        source_refs: Array.isArray(event.source_refs) ? event.source_refs.filter(ref => ref && typeof ref === "object" && !Array.isArray(ref)) as Array<Record<string, unknown>> : [],
        impact_summary: asOptionalString(event.impact_summary),
        release_state: asOptionalString(event.release_state),
      };
    }),
  };
}
