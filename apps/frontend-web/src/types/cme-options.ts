export type CMEOptionsDataSourceStatus = "FINAL" | "PRELIM" | "UNKNOWN";
export type CMEBulletinPhase = "FINAL" | "PRELIMINARY";

export type CMEOptionsNetGEXDirection = "positive" | "negative" | "neutral";

export type CMEOptionsWallType = "Call Wall" | "Put Wall" | "Balanced Wall" | "Active Wall" | "Pin Wall" | "Static Wall" | "Turnover Wall" | "New Wall" | "Resistance Wall" | "Support Wall";

export type CMEOptionsSourceStatus = "ok" | "warn" | "error" | "unavailable" | "info";

export interface CMEOptionsWallScore {
  expiry?: string;
  strike: number | null;
  wall_type: CMEOptionsWallType;
  side?: "CALL" | "PUT" | null;
  oi: number | null;
  delta_oi: number | null;
  wall_score: number | null;
  pnt: number | null;
  observed_pnt?: number | null;
}

export interface CMEOptionsLevelItem {
  strike: number | null;
  wall_score: number | null;
  distance_pct: number | null;
}

export interface CMEOptionsSupportResistance {
  resistance: CMEOptionsLevelItem[];
  support: CMEOptionsLevelItem[];
}

export interface CMEOptionsGammaZero {
  price: number | null;
  method: string;
}

export interface CMEOptionsNetGEXAggregate {
  net_gex: number | null;
  net_gex_direction: CMEOptionsNetGEXDirection | null;
  gamma_zero: CMEOptionsGammaZero;
}

// ── Per-expiry detail (P2-11) ──

export interface CMEOptionsGEXTopItem {
  strike: number | null;
  call_gex: number | null;
  put_gex: number | null;
  net_gex: number | null;
  total_gex: number | null;
}

export interface CMEOptionsExpirySummary {
  forward_price?: number | null;
  f_value?: number | null;
  gamma_zero?: number | null;
  gamma_zero_method?: string | null;
  net_gex?: number | null;
  call_gex?: number | null;
  put_gex?: number | null;
  call_gex_signed?: number | null;
  put_gex_signed?: number | null;
  total_gex?: number | null;
  atm_iv?: number | null;
  time_to_expiry?: number | null;
  structure?: string | null;
}

export interface CMEOptionsIVSkew {
  atm_iv?: number | null;
  call_25d_iv?: number | null;
  put_25d_iv?: number | null;
  skew_25d?: number | null;
  call_10d_iv?: number | null;
  put_10d_iv?: number | null;
  skew_10d?: number | null;
  tail_skew_10d?: number | null;
  interpretation?: string | null;
}

export interface CMEOptionsGEXByExpiry {
  gex_top: CMEOptionsGEXTopItem[];
  summary: CMEOptionsExpirySummary;
  iv_skew: CMEOptionsIVSkew;
}

export interface CMEOptionsGEX {
  netgex_aggregate: CMEOptionsNetGEXAggregate;
  by_expiry: Record<string, CMEOptionsGEXByExpiry>;
}

// ── Exposure (P2-11) ──

export interface CMEOptionsExpiryExposure {
  net_delta_exposure?: number | null;
  total_vega?: number | null;
  total_theta?: number | null;
  call_delta_exposure?: number | null;
  put_delta_exposure?: number | null;
}

export interface CMEOptionsExposure {
  [expiry: string]: CMEOptionsExpiryExposure;
}

// ── Roll signals ──

export interface CMEOptionsRollSignal {
  roll_type?: string | null;
  near_expiry: string;
  far_expiry: string;
  evidence: string[];
  confidence: number;
}

// ── Intent ──

export interface CMEOptionsIntent {
  type: string;
  confidence: number | null;
  score?: number | null;
  evidence?: string[];
}

// ── Calibration ──

export interface CMEOptionsCalibration {
  calculation_method?: string | null;
  wall_map?: Record<string, unknown> | null;
  wall_score_delta_1d?: Record<string, number> | null;
  wall_score_delta_1w?: Record<string, number> | null;
  oi_change_by_strike?: Record<string, number[]> | null;
  expiry_roll_signal?: CMEOptionsRollSignal[];
  near_month_vs_next_month?: {
    near_total_oi?: number | null;
    near_total_volume?: number | null;
    next_total_oi?: number | null;
    next_total_volume?: number | null;
    oi_ratio?: number | null;
    volume_ratio?: number | null;
  } | null;
  calibration_warnings?: string[];
  source_refs?: string[];
}

export interface CMEOptionsDataQuality {
  categories?: Record<string, number | null | undefined>;
  warnings?: string[];
}

export interface CMEOptionsDataSource {
  product: string;
  status: CMEOptionsDataSourceStatus;
  history_phases?: Record<string, CMEBulletinPhase | null>;
  history_sha256?: Record<string, string | null>;
  raw_sha256?: string;
  feature_version?: string;
  feature_revision?: string;
  expiries: string[];
  row_count: number | null;
  report_date?: string | null;
  source_url?: string | null;
  input_snapshot_ids?: string[];
}

export interface CMEOptionsSourceTraceItem {
  name: string;
  source_phase?: "PRELIMINARY" | "FINAL";
  trade_date: string;
  file: string;
  snapshot_id: string | null;
  source_ref: string;
  status: CMEOptionsSourceStatus;
  endpoint?: string | null;
  latest_raw_time?: string | null;
  latest_parsed_time?: string | null;
  model_version?: string | null;
}

export interface CMEOptionsDataLevelItem {
  field: string;
  description: string;
  count?: number;
}

export interface CMEOptionsDataLevel {
  label: string;
  items: CMEOptionsDataLevelItem[];
}

export interface CMEOptionsDataLevels {
  level_1_confirmed: CMEOptionsDataLevel;
  level_2_computed: CMEOptionsDataLevel;
  level_3_interpretive: CMEOptionsDataLevel;
}

export interface CMEOptionsClaimReview {
  claim_id: string;
  verdict: string;
  reason: string;
}

export interface CMEOptionsAnalysisAgentSummary {
  agent_output_id: string;
  agent_name: string;
  display_name: string;
  status: string;
  bias: string;
  confidence: number;
  summary: string;
  fact_review_status?: string | null;
  synthesis_status?: string | null;
  key_findings: string[];
  risk_points: string[];
  watchlist: string[];
  invalid_conditions: string[];
  claim_count: number;
  claim_reviews: CMEOptionsClaimReview[];
  warning_count?: number;
  warnings?: Array<{ code: string; message: string }>;
  reading_order?: string[];
  consensus_points?: string[];
  divergent_points?: string[];
  excluded_claim_ids?: string[];
  review_item_ids?: string[];
}

export interface CMEOptionsPendingReview {
  review_id: string;
  claim_id: string | null;
  source_module: string;
  severity: string;
  reason: string;
  suggested_action: string | null;
}

export interface CMEOptionsAnalysis {
  snapshot_id: string | null;
  run_id: string | null;
  fact_review_status: string | null;
  cme_options_agent: CMEOptionsAnalysisAgentSummary | null;
  fact_review: CMEOptionsAnalysisAgentSummary | null;
  synthesis: CMEOptionsAnalysisAgentSummary | null;
  pending_review_count: number;
  pending_reviews: CMEOptionsPendingReview[];
}

export interface CMEOptionsParameters {
  f_value?: number | null;
  r_value?: number | null;
  p0?: number | null;
  p0_source?: string | null;
  report_p0?: number | null;
  report_p0_source?: string | null;
  live_p0?: number | null;
  live_p0_source?: string | null;
  price_anchor_rule?: string | null;
  model?: string | null;
  used_real_gex?: boolean | null;
  netgex_scope?: string | null;
  analysis_range?: {
    strike_min?: number | null;
    strike_max?: number | null;
    source?: string | null;
  } | null;
}

export interface CMEOptionsOverviewView {
  structure_chart?: {
    rows: Array<{ key: string; strike: number; expiryCode: string | null; expiryLabel: string;
      callOi: number | null; putOi: number | null; totalOi: number | null;
      callDelta: number | null; putDelta: number | null; totalDelta: number | null; dominantLabel: string }>;
    hasDeltaComparison: boolean; coverageScopeLabel: string; tradeDateLabel: string; expiryScopeLabel: string;
  };
  primary_summary: { label: string; text: string };
  risk_notices: string[];
  level_cards: Array<{ label: string; value: string; detail: string; tone: string }>;
  value_rows: Array<{ label: string; value: string; detail: string; tone: string }>;
  report_highlights: Array<{ label: string; value: string; detail: string; tone: string }>;
  analyst_readout: Array<{ label: string; value: string; detail: string; tone: string }>;
  report_basis: { summary: string; detail: string };
  analysis_range: { min: number | null; max: number | null; source: string };
  near_expiry: string | null;
  distribution_expiry: string | null;
}
export interface CMEOptionsOverviewProjection {
  aggregate: CMEOptionsOverviewView;
  by_expiry: Record<string, CMEOptionsOverviewView>;
}

export interface CMEOptionsPresentation {
  overview?: CMEOptionsOverviewProjection | null;
  version: string;
  open_interest: { call: number | null; put: number | null; partial: boolean; scope: string };
  directional_walls: Record<"CALL" | "PUT", {
    strike: number | null; wallScore: number | null; oi: number | null; deltaOi: number | null;
    pnt: number | null; distancePct: number | null; gexValue: number | null; expiry: string | null;
    source: "wall_scores" | "support_resistance" | "gex";
  } | null>;
  pin_wall: CMEOptionsWallScore | null;
  nearest_support: CMEOptionsSupportResistance["support"][number] | null;
  nearest_resistance: CMEOptionsSupportResistance["resistance"][number] | null;
  analysis_range: { min: number | null; max: number | null; source: string | null };
  report_price_gamma_relation: string;
  by_expiry: Record<string, {
    expiry: string; callGex: number | null; putGex: number | null; netGex: number | null;
    totalGex: number | null; gammaZero: number | null; structure: string | null;
    callTop: { strike: number; value: number } | null; putTop: { strike: number; value: number } | null;
    totalTop: Array<{ strike: number; value: number }>; skewNote: string | null;
    dominance: string; direction: string; partial: boolean;
  }>;
}

export interface CMEOptionsObservedOpenInterestItem {
  expiry: string;
  side: string;
  contracts: number | null;
  open_interest: number | null;
}

export interface CMEOptionsExpirySelection {
  selected_expiries: string[];
  all_expiry_count: number;
  hidden_expiry_count: number;
  policy?: string;
}

export interface CMEOptionsSnapshot {
  observation_only?: boolean;
  research_unavailable_reason?: string | null;
  /** Present only when this id is the publication result the quality record is stored under. */
  quality_snapshot_id?: string | null;
  observed_open_interest?: CMEOptionsObservedOpenInterestItem[];
  active_expiries?: string[];
  expiry_selection?: CMEOptionsExpirySelection | null;
  active_observed_open_interest?: CMEOptionsObservedOpenInterestItem[];
  presentation?: CMEOptionsPresentation | null;
  trade_date: string;
  data_source: CMEOptionsDataSource;
  parameters: CMEOptionsParameters;
  gex: CMEOptionsGEX;
  wall_scores: CMEOptionsWallScore[];
  support_resistance: CMEOptionsSupportResistance;
  intent: CMEOptionsIntent;
  calibration: CMEOptionsCalibration;
  source_trace: CMEOptionsSourceTraceItem[];
  has_data: boolean;
  source: "api" | "mock" | "unavailable";
  error_reason?: string | null;
  data_levels?: CMEOptionsDataLevels;
  run_id?: string | null;
  snapshot_id?: string | null;
  analysis?: CMEOptionsAnalysis | null;
  exposure?: CMEOptionsExposure | null;
  roll_signals?: CMEOptionsRollSignal[];
  normalization?: Record<string, unknown> | null;
  data_quality?: CMEOptionsDataQuality | null;
  audit?: Record<string, unknown> | null;
}

export interface CMEOptionsMockFile extends CMEOptionsSnapshot {}

export interface CMEOptionsResponse extends CMEOptionsSnapshot {}

// ── Decision ViewModel ──

export type CMEOptionsDecisionStatus = "available" | "partial" | "unavailable";

export interface CMEOptionsDecisionMetric {
  current: number | null;
  previous: number | null;
  delta: number | null;
  pct_change: number | null;
}

export interface CMEOptionsDecisionOIByExpiry {
  expiry: string;
  expiry_scope: string;
  comparison_status: "available" | "unavailable";
  total: CMEOptionsDecisionMetric;
  call: CMEOptionsDecisionMetric;
  put: CMEOptionsDecisionMetric;
}

export interface CMEOptionsDecisionGammaSummary {
  regime: string;
  net_gex: number | null;
  gamma_zero: number | null;
  method: string | null;
  flip_band: { lower: number; upper: number; step: number } | null;
  live_price: number | null;
  coordinate_space?: string | null;
}

export interface CMEOptionsDecisionKeyLevel {
  strike: number | null;
  band: { lower: number; upper: number; step?: number | null } | null;
  role: string;
  strength: number | string | null;
  trend: string | null;
  evidence: string[];
  invalidation: string[];
  expiry_scope: string;
  coordinate_space?: string | null;
  distance_pct: number | null;
  report_distance_pct?: number | null;
  structural_role_at_report: string;
  current_relation: "below_price" | "above_price" | "at_price" | null;
  dynamic_role: string;
}

export interface CMEOptionsDecisionRoll {
  near_expiry: string;
  far_expiry: string;
  near_oi_delta: number | null;
  far_oi_delta: number | null;
  far_put_delta: number | null;
  far_call_delta: number | null;
  labels: string[];
}

export interface CMEOptionsDecisionSetup {
  triggers: string[];
  targets: number[];
  invalidation: string[];
}

export interface CMEOptionsDecisionStrategy {
  status: CMEOptionsDecisionStatus;
  horizon?: string;
  reason?: string;
  regime?: string;
  bias?: string;
  summary?: string;
  no_trade_zone?: number[];
  long_setup?: CMEOptionsDecisionSetup | null;
  short_setup?: CMEOptionsDecisionSetup | null;
  confirmation?: string[];
  invalidation?: string[];
  targets?: number[];
  structure_bias?: string;
  oi_trend?: string;
  sample_count?: number;
  required_sample_count?: number;
  sample_window?: { from: string; to: string } | null;
  call_oi_change?: number | null;
  put_oi_change?: number | null;
  confidence?: number | null;
  coordinate_space?: string | null;
  execution_scope?: string | null;
  risk_notes: string[];
}

export interface CMEOptionsDecisionLargeOiLevel {
  expiry: string;
  strike: number | null;
  call_oi: number | null;
  put_oi: number | null;
  total_oi: number | null;
  total_oi_change: number | null;
  volume: number | null;
  distance_pct: number | null;
  dominant_side: string;
}

export interface CMEOptionsDecisionOiChange {
  expiry: string;
  strike: number | null;
  option_type: string;
  current_oi: number | null;
  previous_oi: number | null;
  delta: number | null;
  volume: number | null;
  block: number | null;
  pnt: number | null;
}

export interface CMEOptionsDecisionScenarioPath {
  path_id: string;
  label: string;
  status: string;
  triggers: string[];
  targets: number[];
  invalidation: string[];
  coordinate_space?: string;
  execution_scope?: string;
}

export interface CMEOptionsDecisionActivityTotals {
  call: number | null;
  put: number | null;
  total: number | null;
}

export interface CMEActivityRow {
  expiry: string;
  strike: number | null;
  side: string | null;
  pnt: number | null;
  block: number | null;
  delta: number | null;
}

export interface CMEWallChange {
  expiry: string;
  strike: number;
  side: "CALL" | "PUT" | "BOTH";
  trend: "strengthening" | "weakening" | "new" | "invalidated" | "stable";
  current_wall_score: number | null;
  previous_wall_score: number | null;
  wall_score_change_1d: number | null;
}

export interface CMEGammaChanges {
  net_gex_previous: number | null;
  net_gex_change_1d: number | null;
  gamma_zero_previous: number | null;
  gamma_zero_change_1d: number | null;
}

export interface CMEExpiryChange {
  expiry: string;
  previous_iv: CMEOptionsIVSkew | null;
  net_gex_current: number | null;
  net_gex_previous: number | null;
  net_gex_change: number | null;
  matched_gex: {
    common_legs: number;
    current_excluded_legs: number;
    previous_excluded_legs: number;
    net_gex_current: number;
    net_gex_previous: number;
    net_gex_change: number;
  } | null;
  atm_iv_change_pp: number | null;
  put_25d_change_pp: number | null;
  call_25d_change_pp: number | null;
  skew_25d_change_pp: number | null;
  put_10d_change_pp: number | null;
  call_10d_change_pp: number | null;
  skew_10d_change_pp: number | null;
  skew_explanation: string | null;
}

export type CMEExpiryComparison =
  | { status: "unavailable"; reason: string }
  | {
      status: "available" | "partial";
      reason: string;
      previous_trade_date: string;
      previous_snapshot_id: string;
      previous_phase: CMEBulletinPhase;
      current_phase: CMEBulletinPhase;
      previous_strike_range: [number, number] | null;
      current_strike_range: [number, number] | null;
      items: CMEExpiryChange[];
    };

export interface CMEOptionsDecisionResponse {
  presentation?: { version: string; overview: CMEOptionsOverviewProjection | null } | null;
  schema_version: "cme_options_decision.v1";
  status: CMEOptionsDecisionStatus;
  meta: {
    current_trade_date: string | null;
    previous_trade_date: string | null;
    product: string;
    lookback_days: number;
    comparison_status: "available" | "unavailable";
    structure_result_id?: string | null;
    input_snapshot_ids?: string[];
    result_id?: string | null;
    observation_only?: boolean;
  };
  executive_summary: {
    oi_delta: number | null;
    gamma_regime: string;
    roll_status: CMEOptionsDecisionStatus;
    intraday_status: CMEOptionsDecisionStatus;
  };
  price_context: {
    report_p0: number | null;
    report_p0_source: string | null;
    report_p0_timestamp: string | null;
    live_p0: number | null;
    live_p0_source: string | null;
    live_p0_timestamp: string | null;
    live_price_status: "fresh" | "stale" | "future" | "unavailable";
    live_price_freshness_seconds: number | null;
    live_price_coverage_status: "complete" | "degraded" | "unavailable";
    live_coordinate_space?: string | null;
    basis_status?: string | null;
    basis_reason?: string | null;
    gc_equivalent_p0?: number | null;
    live_price_unavailable_reason?: string | null;
    structure_coordinate_space?: string | null;
    model_f: Record<string, number>;
    price_anchor_rule: string | null;
  };
  oi_summary: {
    comparison_status: "available" | "unavailable";
    total: CMEOptionsDecisionMetric;
    call: CMEOptionsDecisionMetric;
    put: CMEOptionsDecisionMetric;
  };
  oi_by_expiry: CMEOptionsDecisionOIByExpiry[];
  large_oi_levels: CMEOptionsDecisionLargeOiLevel[];
  nearby_large_oi_levels: CMEOptionsDecisionLargeOiLevel[];
  oi_change_rankings: {
    comparison_status: "available" | "unavailable";
    largest_increases: CMEOptionsDecisionOiChange[];
    largest_decreases: CMEOptionsDecisionOiChange[];
  };
  pnt_summary: {
    legacy: boolean;
    status: CMEOptionsDecisionStatus;
    totals: CMEOptionsDecisionActivityTotals;
    pnt_totals: CMEOptionsDecisionActivityTotals;
    block_totals: CMEOptionsDecisionActivityTotals;
    block_coverage_status: "observed" | "partial" | "not_verified" | "unavailable";
    warnings: string[];
    top_activity: CMEActivityRow[];
    block_only_activity: CMEActivityRow[];
  };
  gamma_summary: CMEOptionsDecisionGammaSummary;
  gamma_changes: CMEGammaChanges | null;
  expiry_comparison?: CMEExpiryComparison | null;
  wall_changes: CMEWallChange[];
  wall_change_reason?: string;
  gamma_profile: { price_grid: Array<number | null>; net_gex_values: Array<number | null>; scope: string };
  key_levels: CMEOptionsDecisionKeyLevel[];
  roll_summary: { status: CMEOptionsDecisionStatus; reason?: string; items: CMEOptionsDecisionRoll[] };
  intent_summary: {
    type: string | null;
    score: number | null;
    confidence: number | null;
    wording: string | null;
    scores: Record<string, number | null>;
    evidence: string[];
  };
  structure_summary: {
    state: string;
    label: string;
    summary: string;
    reference_price: number | null;
    reference_price_source?: string | null;
    reference_coordinate_space?: string | null;
    gamma_zero: number | null;
    below_gamma_zero: boolean;
    gamma_zero_relation?: "below" | "above" | "unavailable" | string;
    net_gex: number | null;
    net_gex_change: number | null;
    repair_detected: boolean;
    trend_launch_watch: boolean;
    trend_confirmed: boolean;
    execution_scope?: string | null;
    execution_note?: string | null;
  };
  scenario_paths: CMEOptionsDecisionScenarioPath[];
  intraday_strategy: CMEOptionsDecisionStrategy;
  swing_strategy: CMEOptionsDecisionStrategy;
  data_quality: { cme_status: string | string[] | null; warnings: string[]; [key: string]: unknown };
  source_refs: CMEOptionsSourceTraceItem[];
  artifact_refs: string[];
}

// ── Full-Chain ViewModel (/api/options/chain) ──

export type CMEOptionsChainSortBy = "strike" | "total_oi" | "delta_oi" | "volume" | "wall_score" | "gex";

export interface CMEOptionsChainItem {
  expiry: string;
  strike: number;
  call_oi: number | null;
  put_oi: number | null;
  total_oi: number | null;
  call_delta_oi: number | null;
  put_delta_oi: number | null;
  delta_oi: number | null;
  call_settlement: number | null;
  put_settlement: number | null;
  call_delta: number | null;
  put_delta: number | null;
  volume: number | null;
  block: number | null;
  pnt: number | null;
  call_iv: number | null;
  put_iv: number | null;
  gex: number | null;
  wall_score: number | null;
  wall_type: string | null;
}

export interface CMEOptionsChainExpirySummary {
  expiry: string;
  total_oi: number | null;
  oi_share: number | null;
}

export interface CMEOptionsChainResponse {
  trade_date: string;
  snapshot_id: string | null;
  record_kind: "research" | "observation";
  anchor_price: number | null;
  anchor_source: string | null;
  strike_band: { min: number; max: number } | null;
  selected_expiries: string[];
  expiry_summaries: CMEOptionsChainExpirySummary[];
  total_chain_oi: number | null;
  window_oi: number | null;
  window_oi_share: number | null;
  total_rows: number;
  page: number;
  limit: number;
  items: CMEOptionsChainItem[];
}

export interface CMEOptionsChainParams {
  date?: string;
  expiry?: string;
  side?: "ALL" | "CALL" | "PUT";
  strike_min?: number;
  strike_max?: number;
  sort_by?: CMEOptionsChainSortBy;
  sort_dir?: "asc" | "desc";
  page?: number;
  limit?: number;
  includeObservationFallback?: boolean;
}
