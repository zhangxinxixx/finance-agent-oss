import type { SourceTraceItem } from "@/types/dashboard";

export type MarketMonitorStatus = "ok" | "warn" | "error" | "unavailable" | "info";

export type MarketMonitorMetricGroup = "metals" | "dollar" | "rates" | "liquidity" | "funding" | "positioning";

export type MarketMonitorChange = string | number | null;

export type MarketRegimeKey =
  | "rate_pressure"
  | "transition_release"
  | "trend_tailwind"
  | "liquidity_crunch"
  | "monetary_credit_repricing";

export type MarketEnvironmentFilterKey = "us10y" | "dxy" | "us02y" | "xauusd_price_reaction";

export interface MarketMonitorMetric {
  key: string;
  label: string;
  group: MarketMonitorMetricGroup;
  latest_date: string | null;
  latest_value: number | string | null;
  unit: string;
  one_week_change: MarketMonitorChange;
  one_month_change: MarketMonitorChange;
  status: MarketMonitorStatus;
  interpretation: string;
  source_refs?: string[];
  snapshot_id?: string | null;
  source_trace?: SourceTraceItem[];
  /** Optional point-in-time metadata supplied by the read model. */
  quality_status?: string | null;
  quality_reason?: string | null;
  reference_period?: string | null;
  published_at?: string | null;
  available_at?: string | null;
  source?: string | null;
  provider_symbol?: string | null;
  source_symbol?: string | null;
  source_version?: string | null;
  derived_from?: string[];
  is_synthetic?: boolean;
}

export interface MarketRegime {
  label: string;
  status: MarketMonitorStatus;
  confidence: number | null;
  description: string;
  interpretation: string;
  drivers: string[];
}

export interface MarketAgentRegimeSummary {
  agentName?: string | null;
  regime: string;
  regimeLabel: string;
  regimeShortLabel?: string | null;
  labelZh?: string | null;
  confidence: number | null;
  summary: string;
  keyDrivers: string[];
  llmModel: string | null;
  llmElapsedSeconds: number | null;
  createdAt: string | null;
  runId: string | null;
  snapshotId: string | null;
}

export interface MarketEnvironmentFilter {
  label: string;
  status: MarketMonitorStatus;
  latest_value: number | string | null;
  one_week_change: MarketMonitorChange;
  one_month_change: MarketMonitorChange;
  interpretation: string;
  unit?: string;
}

export interface MarketMonitorSourceTraceItem extends SourceTraceItem {}

export interface MarketMonitorMockFile {
  generated_at: string;
  latest_date: string | null;
  has_data: boolean;
  source: "api" | "mock" | "unavailable";
  metrics: MarketMonitorMetric[];
  market_regimes: Record<MarketRegimeKey, MarketRegime>;
  environment_filters: Record<MarketEnvironmentFilterKey, MarketEnvironmentFilter>;
  source_trace: MarketMonitorSourceTraceItem[];
  error_reason?: string | null;
  realtime_regime?: {
    regime: string;
    regime_short_label?: string | null;
    label_zh?: string | null;
    confidence: number | null;
    available: boolean;
  } | null;
  primary_driver?: {
    driver: string;
    secondary?: string | null;
    confidence: number | null;
  } | null;
  agent_market_regime?: MarketAgentRegimeSummary | null;
}

export interface MarketMonitorResponse extends MarketMonitorMockFile {}

export type CrossAssetWindow = "30D" | "90D";
export type CrossAssetKey = "XAUUSD" | "DXY" | "BRENT";

/** Date-only events retain a null clock and timezone. */
export interface CrossAssetEvent {
  id: string;
  title: string;
  event_date: string | null;
  start_date: string | null;
  pub_time: string | null;
  timezone: string | null;
  time_precision: string | null;
  source_refs: Array<Record<string, unknown>>;
  impact_summary: string | null;
  release_state: string | null;
}

export interface CrossAssetCalendar {
  events: CrossAssetEvent[];
  status: string;
  generated_at: string | null;
  is_stale: boolean;
}

/**
 * Macro result read-model contracts. These fields are optional at the HTTP
 * boundary because older snapshots only expose ``indicators``. The adapter
 * normalizes missing domains to null instead of manufacturing observations.
 */
export interface MacroIndicatorView {
  symbol: string;
  date: string | null;
  value: number | null;
  daily_change: number | null;
  weekly_change: number | null;
  monthly_change: number | null;
  unit: string;
  label: string;
  direction_note: string;
  derivation_version: string | null;
  previous_date: string | null;
  previous_value: number | null;
  weekly_anchor_date: string | null;
  weekly_anchor_value: number | null;
  monthly_anchor_date: string | null;
  monthly_anchor_value: number | null;
  components: Array<{ source_symbol: string; date: string | null; value: number | null }>;
  status: string | null;
  reason: string | null;
  source_refs: Array<Record<string, unknown>>;
}

export interface MacroInflationSeriesView {
  series_key: string;
  status: string;
  reason: string | null;
  symbol: string | null;
  observation_date: string | null;
  level: number | null;
  adjustment: string | null;
  mom_pct: number | null;
  yoy_pct: number | null;
  yoy_basis: string | null;
  saar_3m_pct: number | null;
  saar_6m_pct: number | null;
  previous_saar_3m_pct: number | null;
  momentum: string | null;
  formula: string | null;
}

export interface MacroInflationView {
  schema_version: string | null;
  as_of: string | null;
  inflation_type: string | null;
  series: Record<string, MacroInflationSeriesView>;
  assessments: Record<string, { status: string; reason: string | null }>;
  limitations: string[];
}

export interface MacroGrowthMetricView {
  symbol: string;
  label: string;
  status: string;
  reason: string | null;
  value: number | null;
  unit: string;
  observation_date: string | null;
  reference_period: string | null;
  previous_reference_period: string | null;
  previous_value: number | null;
  change: number | null;
  release_date: string | null;
  release_time: string | null;
  release_time_precision: string | null;
  source_key: string | null;
  collector_status: string | null;
  source_staleness: string | null;
  expected_freshness: string | null;
  expected_release_date: string | null;
  expected_release_time: string | null;
  expected_release_timezone: string | null;
  actual_latest_date: string | null;
  official_latest_date: string | null;
  source: string | null;
  source_url: string | null;
  source_retrieved_at: string | null;
}

export interface MacroGrowthView {
  as_of: string | null;
  status: string;
  unavailable_symbols: string[];
  warnings: string[];
  metrics: Record<string, MacroGrowthMetricView>;
}

export interface MacroLatestHeader {
  asset: string | null;
  trade_date: string | null;
  analysis_cutoff: string | null;
  schema_version: string | null;
  rule_version: string | null;
  status: string | null;
  quality_status: string | null;
  quality_reason: string | null;
  input_known_at: string | null;
  computed_at: string | null;
  persisted_at: string | null;
  input_set_hash: string | null;
  input_identity_status: string | null;
  publishable: boolean | null;
}

export interface MacroLatestResponse {
  header: MacroLatestHeader;
  indicators: Record<string, MacroIndicatorView>;
  inflation: MacroInflationView | null;
  growth: MacroGrowthView | null;
  conclusion: Record<string, unknown> | null;
  inputs: Array<Record<string, unknown>>;
  compatibility: Record<string, unknown>;
  aliases: Array<Record<string, unknown>>;
  as_of: string | null;
  trade_date: string | null;
  run_id: string | null;
  snapshot_id: string | null;
  source: string | null;
  status: string | null;
  result_id: string | null;
  data_version: {
    schema_version: string | null;
    rule_version: string | null;
    input_set_hash: string | null;
    content_hash: string | null;
  } | null;
  quality_status: string | null;
  input_identity_status: string | null;
  publication_status: string | null;
  facts_status: string | null;
  research_status: string | null;
  source_refs: Array<Record<string, unknown>>;
}

export interface LiquidityComparisonView {
  date: string | null;
  value: number | null;
}

export interface LiquidityMetricView {
  symbol: string;
  date: string | null;
  value: number | null;
  daily_change: number | null;
  weekly_change: number | null;
  monthly_change: number | null;
  unit: string;
  label: string;
  direction_note: string;
  derivation_version: string | null;
  previous_date: string | null;
  previous_value: number | null;
  weekly_anchor_date: string | null;
  weekly_anchor_value: number | null;
  monthly_anchor_date: string | null;
  monthly_anchor_value: number | null;
  components: Array<{ source_symbol: string; date: string | null; value: number | null }>;
  comparison: {
    previous: LiquidityComparisonView;
    weekly: LiquidityComparisonView;
    monthly: LiquidityComparisonView;
  };
  status: string;
  quality: { status: string; gaps: string[]; reason: string | null };
  source_refs: Array<Record<string, unknown>>;
  interpretation: { status: string; reason: string | null };
}

export interface LiquidityGroupView {
  key: string;
  label: string;
  status: string;
  metrics: LiquidityMetricView[];
}

export interface LiquidityReadModel {
  schema_version: string | null;
  view_version: string | null;
  view_kind: string | null;
  result_id: string | null;
  macro_result_id: string | null;
  status: string;
  reason: string | null;
  channel: string | null;
  research_first: boolean;
  asset: string | null;
  trade_date: string | null;
  run_id: string | null;
  requested_at: string | null;
  analysis_cutoff: string | null;
  publication_status: string | null;
  publication_id: string | null;
  snapshot_id: string | null;
  research_snapshot_id: string | null;
  feature_snapshot_id: string | null;
  result_status: string | null;
  result_quality_status: string | null;
  result_quality_reason: string | null;
  input_identity_status: string | null;
  data_version: {
    schema_version: string | null;
    rule_version: string | null;
    input_set_hash: string | null;
    content_hash: string | null;
  } | null;
  parent: Record<string, unknown>;
  quality: { status: string; gaps: string[]; reason: string | null };
  groups: Record<string, LiquidityGroupView>;
  source_refs: Array<Record<string, unknown>>;
  interpretation: { status: string; reason: string | null };
  page_layer: string | null;
}
