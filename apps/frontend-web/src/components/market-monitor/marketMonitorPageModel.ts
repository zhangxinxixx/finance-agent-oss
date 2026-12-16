import { findMetric, marketMonitorSourceLabel } from "@/components/market-monitor/format";
import type { MarketMonitorHistoryResponse } from "@/adapters/marketMonitor";
import type {
  MarketAgentRegimeSummary,
  MarketMonitorMetric,
  MarketMonitorMockFile,
  MarketMonitorSourceTraceItem,
  MarketMonitorStatus,
} from "@/types/market-monitor";

export type MarketMonitorShape = {
  generated_at?: string | null;
  latest_date?: string | null;
  source?: string | null;
  error_reason?: string | null;
  has_data?: boolean | null;
  metrics?: MarketMonitorMetric[] | null;
  market_regimes?: MarketMonitorMockFile["market_regimes"] | null;
  environment_filters?: MarketMonitorMockFile["environment_filters"] | null;
  source_trace?: MarketMonitorSourceTraceItem[] | null;
  realtime_regime?: MarketMonitorMockFile["realtime_regime"] | null;
  primary_driver?: MarketMonitorMockFile["primary_driver"] | null;
  agent_market_regime?: MarketAgentRegimeSummary | null;
};

/** Presentation state only; financial conclusions remain supplied by the API. */
export function buildMarketMonitorPageModel({
  data, history, isLoading, isRefreshing, isError,
}: {
  data: MarketMonitorShape | null;
  history: MarketMonitorHistoryResponse | null;
  isLoading: boolean;
  isRefreshing: boolean;
  isError: boolean;
}) {
  const snapshot = data ?? {};
  const metrics = Array.isArray(snapshot.metrics) ? snapshot.metrics : [];
  const marketRegimes = (snapshot.market_regimes ?? {}) as MarketMonitorMockFile["market_regimes"];
  const sourceTrace = Array.isArray(snapshot.source_trace) ? snapshot.source_trace : [];
  const realtimeRegime = snapshot.realtime_regime;
  const primaryDriver = snapshot.primary_driver;
  const agentMarketRegime = snapshot.agent_market_regime ?? null;
  const hasRenderableSnapshot = metrics.length > 0 || Boolean(history)
    || sourceTrace.length > 0 || Boolean(agentMarketRegime)
    || Boolean(realtimeRegime) || Boolean(primaryDriver);
  const isEmpty = !data || !hasRenderableSnapshot;
  const pageStatus = isError ? "error" : isLoading ? "info" : isEmpty ? "unavailable" : diagnosisStatus(metrics);
  const pageStatusText = diagnosisText(pageStatus);
  return {
    snapshot, metrics, marketRegimes, sourceTrace, realtimeRegime, primaryDriver, agentMarketRegime,
    sourceLabel: marketMonitorSourceLabel(snapshot.source),
    pageStatus,
    pageStatusLabel: isRefreshing ? `上次读取：${pageStatusText}` : pageStatusText,
    hasExistingResult: Boolean(data || history),
  };
}

export function diagnosisStatus(metrics: MarketMonitorMetric[]): MarketMonitorStatus {
  if (!metrics.length) {
    return "unavailable";
  }

  const xau = findMetric(metrics, "XAUUSD");
  const dxy = findMetric(metrics, "DXY");
  const real = findMetric(metrics, "REAL_10Y");

  if (xau?.status === "error" || dxy?.status === "error" || real?.status === "error") {
    return "error";
  }
  if (metrics.some((metric) => metric.status === "warn")) {
    return "warn";
  }
  if (metrics.some((metric) => metric.status === "ok" && metric.latest_value !== null && metric.latest_value !== undefined)) {
    return "ok";
  }
  return "info";
}

export function diagnosisText(status: MarketMonitorStatus) {
  if (status === "ok") return "观测可用，驱动待确认";
  if (status === "warn") return "部分观测需复核";
  if (status === "error") return "观测读取失败";
  if (status === "unavailable") return "数据不可用";
  return "等待市场观测";
}
