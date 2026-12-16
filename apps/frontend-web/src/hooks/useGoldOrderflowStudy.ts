import { useQuery } from "@tanstack/react-query";
import { fetchJson } from "@/adapters/apiClient";

export interface StudyStatus {
  start_utc: string;
  end_utc: string;
  as_of_utc: string;
  markets: { market: string; complete_minutes: number; frames: number; last_complete_end: number | null }[];
  sources: { source: string; status: string; at: number; detail: string }[];
  references: { ticker: string; bars: number; last_close: number }[];
}

interface Forecast {
  reference_pairs: number;
  signals: Record<string, { n: number; train_n: number; test_n: number; pearson: number | null; status: string }>;
}

interface MarketStudy {
  last_close_epoch: number | null;
  last_minute: Record<string, number | null> | null;
  xauusd_forward: Record<string, Forecast>;
}

export interface StudyReport {
  window_status: "collecting" | "elapsed";
  start_utc: string;
  end_utc: string;
  generated_at: string;
  forward_label_reference_closes: number;
  markets_by_type: { spot: Record<string, MarketStudy>; linear_perpetual: Record<string, MarketStudy> };
}

interface MissingStudy { status: "unavailable"; reason: string }

export interface FlowMinutePoint {
  mid: number | null; delta: number | null; pressure: number | null; obi: number | null;
  buy: number | null; sell: number | null; trades: number | null;
  state: "buy" | "sell" | "balanced" | "quiet" | "unavailable";
  segment: string | null;
}

export interface FlowHistoryVenue {
  market: string; name: string; symbol: string; base: string; quote: string;
  group: "spot" | "linear_perpetual";
  points: (FlowMinutePoint | null)[];
}

export interface FlowHistory {
  times: number[];
  venues: FlowHistoryVenue[];
}

export interface StudyReading {
  study_id: string;
  snapshot_id: string;
  start_utc: string;
  end_utc: string;
  window_start_utc: string | null;
  window_end_utc: string | null;
  state: "current" | "partial" | "stale" | "ended" | "waiting" | "missing";
  headline: string;
  meaning: string;
  watch: string;
  reference: { ticker: string; observed: number; required: number; change_bps: number | null; detail: string } | null;
  history: FlowHistory;
  groups: {
    group: string; label: string; verdict: string; detail: string; response: string;
    absorption: string | null; covered: number; expected: number;
  }[];
  markets: {
    market: string; name: string; group: "spot" | "linear_perpetual"; minutes: number; reason: string | null; net_fraction: number | null; chart_note: string;
    trades: number | null; buy: number | null; sell: number | null; ofi: number | null; mid_change_bps: number | null;
    absorption: { minute_end: string; matched_base: number; fraction: number } | null;
  }[];
  validation: {
    status: string; headline: string; detail: string; report_as_of: string | null;
    horizons: { minutes: number; label: string; detail: string }[];
  };
}

class StudyUnavailableError extends Error {
  constructor(
    readonly reason: string,
    message: string,
  ) {
    super(message);
  }
}

const isStudyUnconfigured = (error: unknown) =>
  error instanceof StudyUnavailableError && error.reason === "study_not_configured";

async function readStudy<T extends StudyStatus | StudyReport | StudyReading>(view: "status" | "report" | "reading", signal: AbortSignal) {
  const result = await fetchJson<T | MissingStudy>(`/api/market/gold-orderflow-study/${view}`, { signal });
  if ("status" in result && result.status === "unavailable") {
    throw new StudyUnavailableError(
      result.reason,
      result.reason === "study_not_configured" ? "当前服务尚未配置黄金订单流研究。" : "研究文件尚未发布。",
    );
  }
  return result as T;
}

export function useGoldOrderflowStudy(showEvidence: boolean) {
  const retry = (failureCount: number, error: Error) => !isStudyUnconfigured(error) && failureCount < 1;
  const reading = useQuery({
    queryKey: ["gold-orderflow-study", "reading"],
    queryFn: ({ signal }) => readStudy<StudyReading>("reading", signal),
    retry,
    refetchInterval: (query) => (isStudyUnconfigured(query.state.error) ? false : 15_000),
  });
  const status = useQuery({
    queryKey: ["gold-orderflow-study", "status"],
    queryFn: ({ signal }) => readStudy<StudyStatus>("status", signal),
    retry,
    refetchInterval: (query) => (isStudyUnconfigured(query.state.error) ? false : 15_000),
    enabled: showEvidence,
  });
  const report = useQuery({
    queryKey: ["gold-orderflow-study", "report"],
    queryFn: ({ signal }) => readStudy<StudyReport>("report", signal),
    retry,
    refetchInterval: (query) => (isStudyUnconfigured(query.state.error) ? false : 300_000),
    enabled: showEvidence,
  });
  return { reading, status, report, unconfigured: isStudyUnconfigured(reading.error) && !reading.data };
}
