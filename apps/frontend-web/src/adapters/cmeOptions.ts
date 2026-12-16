import { ApiError, fetchJson } from "@/adapters/apiClient";
import type {
  CMEBulletinPhase,
  CMEExpiryComparison,
  CMEOptionsAnalysis,
  CMEOptionsAnalysisAgentSummary,
  CMEOptionsCalibration,
  CMEOptionsChainExpirySummary,
  CMEOptionsChainItem,
  CMEOptionsChainParams,
  CMEOptionsChainResponse,
  CMEOptionsDataSource,
  CMEOptionsDecisionKeyLevel,
  CMEOptionsDecisionLargeOiLevel,
  CMEOptionsDecisionMetric,
  CMEOptionsDecisionOiChange,
  CMEOptionsDecisionOIByExpiry,
  CMEOptionsDecisionResponse,
  CMEWallChange,
  CMEOptionsDecisionRoll,
  CMEOptionsDecisionSetup,
  CMEOptionsDecisionStatus,
  CMEOptionsDecisionStrategy,
  CMEOptionsExpirySelection,
  CMEOptionsExposure,
  CMEOptionsGEXByExpiry,
  CMEOptionsGEXTopItem,
  CMEOptionsIVSkew,
  CMEOptionsObservedOpenInterestItem,
  CMEOptionsParameters,
  CMEOptionsPresentation,
  CMEOptionsOverviewProjection,
  CMEOptionsOverviewView,
  CMEOptionsPendingReview,
  CMEOptionsResponse,
  CMEOptionsRollSignal,
  CMEOptionsSourceTraceItem,
  CMEOptionsSupportResistance,
  CMEOptionsWallScore,
} from "@/types/cme-options";

const CME_OPTIONS_SNAPSHOT_PATH = "/api/options/snapshot";
const CME_OPTIONS_DATES_PATH = "/api/options/dates";
const CME_OPTIONS_DECISION_PATH = "/api/options/decision";
const CME_OPTIONS_CHAIN_PATH = "/api/options/chain";

function sortDatesDesc(dates: string[]): string[] {
  return [...dates].sort((left, right) => right.localeCompare(left));
}

type RawCMEOptionsDataSource = {
  product?: unknown;
  status?: unknown;
  feature_version?: unknown;
  feature_revision?: unknown;
  expiries?: unknown;
  row_count?: unknown;
  report_date?: unknown;
  source_url?: unknown;
  source_refs?: unknown;
  input_snapshot_ids?: unknown;
};

type RawCMEOptionsParameters = {
  f_value?: unknown;
  r_value?: unknown;
  r?: unknown;
  p0?: unknown;
  p0_source?: unknown;
  report_p0?: unknown;
  report_p0_source?: unknown;
  live_p0?: unknown;
  live_p0_source?: unknown;
  price_anchor_rule?: unknown;
  model?: unknown;
  used_real_gex?: unknown;
  netgex_scope?: unknown;
  analysis_range?: unknown;
};

type RawCMEOptionsWallScore = {
  strike?: unknown;
  expiry?: unknown;
  wall_type?: unknown;
  side?: unknown;
  oi?: unknown;
  delta_oi?: unknown;
  oi_change?: unknown;
  wall_score?: unknown;
  pnt?: unknown;
  observed_pnt?: unknown;
};

type RawCMEOptionsLevelItem = {
  strike?: unknown;
  wall_score?: unknown;
  distance_pct?: unknown;
};

type RawCMEOptionsIntent = {
  type?: unknown;
  confidence?: unknown;
  score?: unknown;
  evidence?: unknown;
};

type RawCMEOptionsCalibration = {
  calculation_method?: unknown;
  calibration_warnings?: unknown;
  expiry_roll_signal?: unknown;
  oi_change_by_strike?: unknown;
  near_month_vs_next_month?: unknown;
  source_refs?: unknown;
  wall_score_delta_1d?: unknown;
  wall_score_delta_1w?: unknown;
  wall_map?: unknown;
};

type RawCMEOptionsGEX = {
  netgex_aggregate?: {
    net_gex?: unknown;
    net_gex_direction?: unknown;
    gamma_zero?: {
      price?: unknown;
      method?: unknown;
    };
  };
  by_expiry?: unknown;
};

type RawCMEOptionsSnapshot = {
  observation_only?: unknown;
  pnt_activity_method?: unknown;
  quality_snapshot_id?: unknown;
  observed_open_interest?: unknown;
  active_expiries?: unknown;
  expiry_selection?: unknown;
  active_observed_open_interest?: unknown;
  presentation?: unknown;
  trade_date?: unknown;
  run_id?: unknown;
  snapshot_id?: unknown;
  data_source?: RawCMEOptionsDataSource;
  parameters?: RawCMEOptionsParameters;
  gex?: RawCMEOptionsGEX;
  wall_scores?: unknown;
  support_resistance?: {
    resistance?: unknown;
    support?: unknown;
  };
  intent?: RawCMEOptionsIntent;
  calibration?: RawCMEOptionsCalibration;
  source_trace?: unknown;
  has_data?: unknown;
  error_reason?: unknown;
  version?: unknown;
  analysis?: unknown;
  exposure?: unknown;
  roll_signals?: unknown;
  normalization?: unknown;
  data_quality?: unknown;
  audit?: unknown;
};

type RawCMEOptionsDatesResponse = {
  dates?: unknown;
};

function asNumber(value: unknown, fallback = 0): number {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

function asNullableNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function asString(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}

function asStringArray(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string") : [];
}

export function normalizeCmeStatus(value: unknown): string | string[] | null {
  if (typeof value === "string") {
    const normalized = value.trim();
    return normalized || null;
  }
  if (Array.isArray(value)) {
    const normalized = asStringArray(value).map(item => item.trim()).filter(Boolean);
    return normalized.length ? Array.from(new Set(normalized)) : null;
  }
  return null;
}

function asBoolean(value: unknown, fallback = false): boolean {
  return typeof value === "boolean" ? value : fallback;
}

function asDecisionStatus(value: unknown): CMEOptionsDecisionStatus {
  return value === "available" || value === "partial" || value === "unavailable" ? value : "unavailable";
}

function asMetric(value: unknown): CMEOptionsDecisionMetric {
  const raw = value && typeof value === "object" ? value as Record<string, unknown> : {};
  return {
    current: asNullableNumber(raw.current),
    previous: asNullableNumber(raw.previous),
    delta: asNullableNumber(raw.delta),
    pct_change: asNullableNumber(raw.pct_change),
  };
}

function asNumberRecord(value: unknown): Record<string, number> {
  if (!value || typeof value !== "object") return {};
  return Object.fromEntries(
    Object.entries(value as Record<string, unknown>).filter((entry): entry is [string, number] => typeof entry[1] === "number" && Number.isFinite(entry[1])),
  );
}

function asModelFRecord(prices: Record<string, unknown>): Record<string, number> {
  const flat = asNumberRecord(prices.model_f_values);
  if (Object.keys(flat).length > 0) return flat;
  const rawModelF = prices.model_f;
  if (!rawModelF || typeof rawModelF !== "object") return {};
  const out: Record<string, number> = {};
  for (const [expiry, entry] of Object.entries(rawModelF as Record<string, unknown>)) {
    if (typeof entry === "number" && Number.isFinite(entry)) {
      out[expiry] = entry;
    } else if (entry && typeof entry === "object") {
      const fValue = asNullableNumber((entry as Record<string, unknown>).f_value);
      if (fValue !== null) out[expiry] = fValue;
    }
  }
  return out;
}

function asNumberArray(value: unknown): number[] {
  return Array.isArray(value) ? value.filter((item): item is number => typeof item === "number" && Number.isFinite(item)) : [];
}

function asNullableNumberArray(value: unknown): Array<number | null> {
  return Array.isArray(value) ? value.map(asNullableNumber) : [];
}

function normalizeDecisionStrategy(value: unknown): CMEOptionsDecisionStrategy {
  const raw = value && typeof value === "object" ? value as Record<string, unknown> : {};
  const setup = (item: unknown): CMEOptionsDecisionSetup | null => {
    if (!item || typeof item !== "object") return null;
    const setupRaw = item as Record<string, unknown>;
    return {
      triggers: asStringArray(setupRaw.triggers),
      targets: asNumberArray(setupRaw.targets),
      invalidation: asStringArray(setupRaw.invalidation),
    };
  };
  return {
    status: asDecisionStatus(raw.status),
    horizon: typeof raw.horizon === "string" ? raw.horizon : undefined,
    reason: typeof raw.reason === "string" ? raw.reason : undefined,
    regime: typeof raw.regime === "string" ? raw.regime : undefined,
    bias: typeof raw.bias === "string" ? raw.bias : undefined,
    summary: typeof raw.summary === "string" ? raw.summary : undefined,
    no_trade_zone: asNumberArray(raw.no_trade_zone),
    long_setup: setup(raw.long_setup),
    short_setup: setup(raw.short_setup),
    confirmation: asStringArray(raw.confirmation),
    invalidation: asStringArray(raw.invalidation),
    targets: asNumberArray(raw.targets),
    structure_bias: typeof raw.structure_bias === "string" ? raw.structure_bias : undefined,
    oi_trend: typeof raw.oi_trend === "string" ? raw.oi_trend : undefined,
    sample_count: typeof raw.sample_count === "number" ? raw.sample_count : undefined,
    required_sample_count: typeof raw.required_sample_count === "number" ? raw.required_sample_count : undefined,
    sample_window: raw.sample_window && typeof raw.sample_window === "object"
      ? {
          from: asString((raw.sample_window as Record<string, unknown>).from),
          to: asString((raw.sample_window as Record<string, unknown>).to),
        }
      : null,
    call_oi_change: asNullableNumber(raw.call_oi_change),
    put_oi_change: asNullableNumber(raw.put_oi_change),
    confidence: asNullableNumber(raw.confidence),
    coordinate_space: typeof raw.coordinate_space === "string" ? raw.coordinate_space : null,
    execution_scope: typeof raw.execution_scope === "string" ? raw.execution_scope : null,
    risk_notes: asStringArray(raw.risk_notes),
  };
}

function normalizeDecisionKeyLevels(value: unknown): CMEOptionsDecisionKeyLevel[] {
  if (!Array.isArray(value)) return [];
  return value.map((item) => {
    const raw = item && typeof item === "object" ? item as Record<string, unknown> : {};
    const bandRaw = raw.band && typeof raw.band === "object" ? raw.band as Record<string, unknown> : null;
    return {
      strike: asNullableNumber(raw.strike),
      band: bandRaw && asNullableNumber(bandRaw.lower) !== null && asNullableNumber(bandRaw.upper) !== null
        ? { lower: asNumber(bandRaw.lower), upper: asNumber(bandRaw.upper), step: asNullableNumber(bandRaw.step) }
        : null,
      role: asString(raw.role, "unavailable"),
      strength: typeof raw.strength === "string" ? raw.strength : asNullableNumber(raw.strength),
      trend: typeof raw.trend === "string" ? raw.trend : null,
      evidence: asStringArray(raw.evidence),
      invalidation: asStringArray(raw.invalidation),
      expiry_scope: asString(raw.expiry_scope, "aggregate"),
      coordinate_space: typeof raw.coordinate_space === "string" ? raw.coordinate_space : null,
      distance_pct: asNullableNumber(raw.distance_pct),
      report_distance_pct: asNullableNumber(raw.report_distance_pct),
      structural_role_at_report: asString(raw.structural_role_at_report, asString(raw.role, "unavailable")),
      current_relation: raw.current_relation === "below_price" || raw.current_relation === "above_price" || raw.current_relation === "at_price"
        ? raw.current_relation
        : null,
      dynamic_role: asString(raw.dynamic_role, asString(raw.role, "unavailable")),
    };
  });
}

function normalizeLargeOiLevels(value: unknown): CMEOptionsDecisionLargeOiLevel[] {
  if (!Array.isArray(value)) return [];
  return value.map((item) => {
    const raw = item && typeof item === "object" ? item as Record<string, unknown> : {};
    return {
      expiry: asString(raw.expiry, "—"),
      strike: asNullableNumber(raw.strike),
      call_oi: asNullableNumber(raw.call_oi),
      put_oi: asNullableNumber(raw.put_oi),
      total_oi: asNullableNumber(raw.total_oi),
      total_oi_change: asNullableNumber(raw.total_oi_change),
      volume: asNullableNumber(raw.volume),
      distance_pct: asNullableNumber(raw.distance_pct),
      dominant_side: asString(raw.dominant_side, "BALANCED"),
    };
  });
}

function normalizeOiChanges(value: unknown): CMEOptionsDecisionOiChange[] {
  if (!Array.isArray(value)) return [];
  return value.map((item) => {
    const raw = item && typeof item === "object" ? item as Record<string, unknown> : {};
    return {
      expiry: asString(raw.expiry, "—"),
      strike: asNullableNumber(raw.strike),
      option_type: asString(raw.option_type, "—"),
      current_oi: asNullableNumber(raw.current_oi),
      previous_oi: asNullableNumber(raw.previous_oi),
      delta: asNullableNumber(raw.delta),
      volume: asNullableNumber(raw.volume),
      block: asNullableNumber(raw.block),
      pnt: asNullableNumber(raw.pnt),
    };
  });
}

function buildDecisionPath(date?: string): string {
  return date ? `${CME_OPTIONS_DECISION_PATH}?date=${encodeURIComponent(date)}` : CME_OPTIONS_DECISION_PATH;
}

function object(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
}

function recordedIntent(value: unknown): Record<string, unknown> {
  const intent = object(value);
  return asStringArray(intent.evidence).includes("no_metrics") ? {} : intent;
}

function bulletinPhase(value: unknown): CMEBulletinPhase | null {
  if (value === "PRELIMINARY" || value === "PRELIM") return "PRELIMINARY";
  return value === "FINAL" ? "FINAL" : null;
}

function strikeRange(value: unknown): [number, number] | null {
  if (!Array.isArray(value) || value.length !== 2 || !value.every(Number.isFinite) ||
      value[0] <= 0 || value[0] > value[1]) return null;
  return [value[0], value[1]];
}

function matchedGex(value: unknown) {
  const row = object(value);
  const common = asNullableNumber(row.common_legs);
  const previous = asNullableNumber(row.previous_excluded_legs);
  const current = asNullableNumber(row.current_excluded_legs);
  const now = asNullableNumber(row.net_gex_current);
  const before = asNullableNumber(row.net_gex_previous);
  const change = asNullableNumber(row.net_gex_change);
  if (common === null || common < 1 || previous === null || previous < 0 || current === null || current < 0 ||
      ![common, previous, current].every(Number.isSafeInteger) || now === null || before === null || change === null) return null;
  return { common_legs: common, previous_excluded_legs: previous, current_excluded_legs: current,
    net_gex_current: now, net_gex_previous: before, net_gex_change: change };
}

function normalizeExpiryComparison(value: unknown, meta: Record<string, unknown>): CMEExpiryComparison | null {
  if (value == null) return null;
  const raw = object(value);
  const reason = asString(raw.reason);
  if (raw.status === "unavailable") return { status: "unavailable", reason };
  const previousPhase = bulletinPhase(raw.previous_phase);
  const currentPhase = bulletinPhase(raw.current_phase);
  const previousId = asString(raw.previous_snapshot_id);
  const invalid = { status: "unavailable", reason: "snapshot_identity_mismatch" } as const;
  if ((raw.status !== "available" && raw.status !== "partial") || !currentPhase || !previousPhase ||
      !isCMETradeDate(raw.previous_trade_date) || !isCMETradeDate(meta.current_trade_date) ||
      raw.previous_trade_date >= meta.current_trade_date || !previousId || previousId.trim() !== previousId ||
      !asString(meta.structure_result_id) || previousId === meta.structure_result_id ||
      !Array.isArray(raw.items) || !raw.items.length) return invalid;
  const items = raw.items.map(item => {
    const row = object(item);
    return {
      expiry: asString(row.expiry),
      net_gex_current: asNullableNumber(row.net_gex_current),
      net_gex_previous: asNullableNumber(row.net_gex_previous),
      net_gex_change: asNullableNumber(row.net_gex_change),
      matched_gex: matchedGex(row.matched_gex),
      previous_iv: row.previous_iv == null ? null : normalizeIVSkew(row.previous_iv),
      atm_iv_change_pp: asNullableNumber(row.atm_iv_change_pp),
      put_25d_change_pp: asNullableNumber(row.put_25d_change_pp),
      call_25d_change_pp: asNullableNumber(row.call_25d_change_pp),
      skew_25d_change_pp: asNullableNumber(row.skew_25d_change_pp),
      put_10d_change_pp: asNullableNumber(row.put_10d_change_pp),
      call_10d_change_pp: asNullableNumber(row.call_10d_change_pp),
      skew_10d_change_pp: asNullableNumber(row.skew_10d_change_pp),
      skew_explanation: asString(row.skew_explanation) || null,
    };
  });
  if (new Set(items.map(row => row.expiry)).size !== items.length) return invalid;
  return { status: raw.status, reason, previous_trade_date: raw.previous_trade_date, previous_snapshot_id: previousId,
    previous_strike_range: strikeRange(raw.previous_strike_range), current_strike_range: strikeRange(raw.current_strike_range),
    previous_phase: previousPhase, current_phase: currentPhase, items };
}

function normalizeWallChanges(value: unknown): CMEWallChange[] {
  const walls = object(value);
  if (walls.status !== "available" || !Array.isArray(walls.items)) return [];
  return walls.items.flatMap((item): CMEWallChange[] => {
    const row = object(item);
    const { trend, side } = row;
    const strike = asNullableNumber(row.strike);
    const expiry = asString(row.expiry).trim();
    if (!expiry || strike === null || (side !== "CALL" && side !== "PUT" && side !== "BOTH")) return [];
    if (trend !== "new" && trend !== "invalidated" && trend !== "strengthening" && trend !== "weakening" && trend !== "stable") return [];
    const current = asNullableNumber(row.current_wall_score);
    const previous = asNullableNumber(row.previous_wall_score);
    if ((trend !== "invalidated" && current === null) || (trend !== "new" && previous === null)) return [];
    return [{ expiry, strike, side, trend,
      current_wall_score: current, previous_wall_score: previous,
      wall_score_change_1d: asNullableNumber(row.wall_score_change_1d) }];
  });
}

const PNT_METHOD = "cme_pnt_includes_block.v1";

function normalizePntSummary(value: unknown): CMEOptionsDecisionResponse["pnt_summary"] {
  const pnt = object(value);
  const legacy = pnt.activity_method !== PNT_METHOD;
  // Earlier writers stored missing legs as zero and ranked PNT + Block.
  const count = (v: unknown) => legacy && v === 0 ? null : asNullableNumber(v);
  const totals = (v: unknown) => {
    const row = object(v);
    return { call: count(row.call), put: count(row.put), total: count(row.total) };
  };
  const rows = (v: unknown) => Array.isArray(v) ? v.map(item => {
    const row = object(item);
    return {
      expiry: asString(row.expiry, "—"), strike: asNullableNumber(row.strike),
      side: asString(row.option_type ?? row.side) || null, pnt: count(row.pnt), block: count(row.block),
      delta: asNullableNumber(row.delta_oi ?? row.oi_change ?? row.delta),
    };
  }) : [];
  const blocks = totals(pnt.block_totals);
  const coverage = pnt.block_coverage_status;
  return {
    legacy, status: asDecisionStatus(pnt.status), totals: totals(legacy ? null : pnt.totals),
    pnt_totals: totals(pnt.pnt_totals), block_totals: blocks,
    block_coverage_status: legacy && blocks.total !== null ? "partial" :
      coverage === "observed" || coverage === "partial" || coverage === "not_verified" ? coverage : "unavailable",
    warnings: asStringArray(pnt.warnings),
    top_activity: rows(legacy ? pnt.legacy_activity ?? pnt.top_activity : pnt.top_activity),
    block_only_activity: rows(pnt.block_only_activity),
  };
}

function normalizeDecisionResponse(payload: unknown): CMEOptionsDecisionResponse {
  if (!payload || typeof payload !== "object") {
    throw new ApiError("CME Options decision API 响应无效", { url: CME_OPTIONS_DECISION_PATH });
  }
  const raw = payload as Record<string, unknown>;
  if (raw.schema_version !== "cme_options_decision.v1") {
    throw new ApiError("CME Options decision API schema 不兼容", { url: CME_OPTIONS_DECISION_PATH });
  }
  const meta = raw.meta && typeof raw.meta === "object" ? raw.meta as Record<string, unknown> : {};
  const executive = raw.executive_summary && typeof raw.executive_summary === "object" ? raw.executive_summary as Record<string, unknown> : {};
  const prices = raw.price_context && typeof raw.price_context === "object" ? raw.price_context as Record<string, unknown> : {};
  const oi = raw.oi_summary && typeof raw.oi_summary === "object" ? raw.oi_summary as Record<string, unknown> : {};
  const gamma = raw.gamma_summary && typeof raw.gamma_summary === "object" ? raw.gamma_summary as Record<string, unknown> : {};
  const canCompare = meta.comparison_status === "available" && isCMETradeDate(meta.current_trade_date)
    && isCMETradeDate(meta.previous_trade_date) && meta.previous_trade_date < meta.current_trade_date;
  const changes = object(raw.gamma_changes);
  const band = gamma.flip_band && typeof gamma.flip_band === "object" ? gamma.flip_band as Record<string, unknown> : null;
  const profile = raw.gamma_profile && typeof raw.gamma_profile === "object" ? raw.gamma_profile as Record<string, unknown> : {};
  const roll = raw.roll_summary && typeof raw.roll_summary === "object" ? raw.roll_summary as Record<string, unknown> : {};
  const quality = raw.data_quality && typeof raw.data_quality === "object" ? raw.data_quality as Record<string, unknown> : {};
  const rankings = raw.oi_change_rankings && typeof raw.oi_change_rankings === "object" ? raw.oi_change_rankings as Record<string, unknown> : {};
  const intent = recordedIntent(raw.intent_summary);
  const structure = raw.structure_summary && typeof raw.structure_summary === "object" ? raw.structure_summary as Record<string, unknown> : {};
  const oiByExpiry: CMEOptionsDecisionOIByExpiry[] = Array.isArray(raw.oi_by_expiry) ? raw.oi_by_expiry.map((item) => {
    const entry = item && typeof item === "object" ? item as Record<string, unknown> : {};
    return {
      expiry: asString(entry.expiry, "—"),
      expiry_scope: asString(entry.expiry_scope, "contract_expiry"),
      comparison_status: entry.comparison_status === "available" ? "available" : "unavailable",
      total: asMetric(entry.total), call: asMetric(entry.call), put: asMetric(entry.put),
    };
  }) : [];
  const rolls: CMEOptionsDecisionRoll[] = Array.isArray(roll.items) ? roll.items.map((item) => {
    const entry = item && typeof item === "object" ? item as Record<string, unknown> : {};
    return {
      near_expiry: asString(entry.near_expiry, "—"), far_expiry: asString(entry.far_expiry, "—"),
      near_oi_delta: asNullableNumber(entry.near_oi_delta), far_oi_delta: asNullableNumber(entry.far_oi_delta),
      far_put_delta: asNullableNumber(entry.far_put_delta), far_call_delta: asNullableNumber(entry.far_call_delta), labels: asStringArray(entry.labels),
    };
  }) : [];
  return {
    schema_version: "cme_options_decision.v1", status: asDecisionStatus(raw.status),
    presentation: normalizeDecisionPresentation(raw.presentation),
    meta: { ...(typeof meta.observation_only === "boolean" ? { observation_only: meta.observation_only } : {}), current_trade_date: typeof meta.current_trade_date === "string" ? meta.current_trade_date : null, previous_trade_date: typeof meta.previous_trade_date === "string" ? meta.previous_trade_date : null, product: asString(meta.product), lookback_days: asNumber(meta.lookback_days), comparison_status: meta.comparison_status === "available" ? "available" : "unavailable", structure_result_id: typeof meta.structure_result_id === "string" ? meta.structure_result_id : null, input_snapshot_ids: asStringArray(meta.input_snapshot_ids), result_id: typeof meta.result_id === "string" ? meta.result_id : null },
    executive_summary: { oi_delta: asNullableNumber(executive.oi_delta), gamma_regime: asString(executive.gamma_regime, "unavailable"), roll_status: asDecisionStatus(executive.roll_status), intraday_status: asDecisionStatus(executive.intraday_status) },
    price_context: {
      report_p0: asNullableNumber(prices.report_p0),
      report_p0_source: typeof prices.report_p0_source === "string" ? prices.report_p0_source : null,
      report_p0_timestamp: typeof prices.report_p0_timestamp === "string" ? prices.report_p0_timestamp : null,
      live_p0: asNullableNumber(prices.live_p0),
      live_p0_source: typeof prices.live_p0_source === "string" ? prices.live_p0_source : null,
      live_p0_timestamp: typeof prices.live_p0_timestamp === "string" ? prices.live_p0_timestamp : null,
      live_price_status: prices.live_price_status === "fresh" || prices.live_price_status === "stale" || prices.live_price_status === "future"
        ? prices.live_price_status
        : "unavailable",
      live_price_freshness_seconds: asNullableNumber(prices.live_price_freshness_seconds),
      live_price_coverage_status: prices.live_price_coverage_status === "complete" || prices.live_price_coverage_status === "degraded"
        ? prices.live_price_coverage_status
        : "unavailable",
      live_coordinate_space: typeof prices.live_coordinate_space === "string" ? prices.live_coordinate_space : null,
      basis_status: typeof prices.basis_status === "string" ? prices.basis_status : null,
      basis_reason: typeof prices.basis_reason === "string" ? prices.basis_reason : null,
      gc_equivalent_p0: asNullableNumber(prices.gc_equivalent_p0),
      live_price_unavailable_reason: typeof prices.live_price_unavailable_reason === "string" ? prices.live_price_unavailable_reason : null,
      structure_coordinate_space: typeof prices.structure_coordinate_space === "string" ? prices.structure_coordinate_space : null,
      model_f: asModelFRecord(prices),
      price_anchor_rule: typeof prices.price_anchor_rule === "string" ? prices.price_anchor_rule : null,
    },
    oi_summary: { comparison_status: oi.comparison_status === "available" ? "available" : "unavailable", total: asMetric(oi.total), call: asMetric(oi.call), put: asMetric(oi.put) },
    oi_by_expiry: oiByExpiry,
    large_oi_levels: normalizeLargeOiLevels(raw.large_oi_levels),
    nearby_large_oi_levels: normalizeLargeOiLevels(raw.nearby_large_oi_levels),
    oi_change_rankings: {
      comparison_status: rankings.comparison_status === "available" ? "available" : "unavailable",
      largest_increases: normalizeOiChanges(rankings.largest_increases),
      largest_decreases: normalizeOiChanges(rankings.largest_decreases),
    },
    pnt_summary: normalizePntSummary(raw.pnt_summary),
    gamma_changes: canCompare && changes.status === "available" && asNullableNumber(gamma.net_gex) !== null
      && changes.net_gex_current === gamma.net_gex ? {
        net_gex_previous: asNullableNumber(changes.net_gex_previous),
        net_gex_change_1d: asNullableNumber(changes.net_gex_previous) === null ? null : asNullableNumber(changes.net_gex_change_1d),
        gamma_zero_previous: asNullableNumber(changes.gamma_zero_previous),
        gamma_zero_change_1d: asNullableNumber(changes.gamma_zero_previous) !== null && changes.gamma_zero_current === gamma.gamma_zero
          && asNullableNumber(gamma.gamma_zero) !== null ? asNullableNumber(changes.gamma_zero_change_1d) : null,
      } : null,
    expiry_comparison: normalizeExpiryComparison(raw.expiry_comparison, meta),
    wall_changes: canCompare ? normalizeWallChanges(raw.wall_changes) : [],
    wall_change_reason: asString(object(raw.wall_changes).reason),
    gamma_summary: { regime: asString(gamma.regime, "unavailable"), net_gex: asNullableNumber(gamma.net_gex), gamma_zero: asNullableNumber(gamma.gamma_zero), method: typeof gamma.method === "string" ? gamma.method : null, flip_band: band && asNullableNumber(band.lower) !== null && asNullableNumber(band.upper) !== null && asNullableNumber(band.step) !== null ? { lower: asNumber(band.lower), upper: asNumber(band.upper), step: asNumber(band.step) } : null, live_price: asNullableNumber(gamma.live_price), coordinate_space: typeof gamma.coordinate_space === "string" ? gamma.coordinate_space : null },
    gamma_profile: { price_grid: asNullableNumberArray(profile.price_grid), net_gex_values: asNullableNumberArray(profile.net_gex_values), scope: asString(profile.scope, "aggregate_across_expiries") },
    key_levels: normalizeDecisionKeyLevels(raw.key_levels),
    roll_summary: { status: asDecisionStatus(roll.status), reason: typeof roll.reason === "string" ? roll.reason : undefined, items: rolls },
    intent_summary: {
      type: typeof intent.type === "string" ? intent.type : null,
      score: asNullableNumber(intent.score),
      confidence: asNullableNumber(intent.confidence),
      wording: typeof intent.wording === "string" ? intent.wording : null,
      scores: Object.fromEntries(Object.entries(intent.scores && typeof intent.scores === "object" ? intent.scores as Record<string, unknown> : {}).map(([key, value]) => [key, asNullableNumber(value)])),
      evidence: asStringArray(intent.evidence),
    },
    structure_summary: {
      state: asString(structure.state, "unavailable"),
      label: asString(structure.label, "结构不可用"),
      summary: asString(structure.summary, "后端未返回结构摘要。"),
      reference_price: asNullableNumber(structure.reference_price),
      reference_price_source: typeof structure.reference_price_source === "string" ? structure.reference_price_source : null,
      reference_coordinate_space: typeof structure.reference_coordinate_space === "string" ? structure.reference_coordinate_space : null,
      gamma_zero: asNullableNumber(structure.gamma_zero),
      below_gamma_zero: asBoolean(structure.below_gamma_zero),
      gamma_zero_relation: typeof structure.gamma_zero_relation === "string" ? structure.gamma_zero_relation : "unavailable",
      net_gex: asNullableNumber(structure.net_gex),
      net_gex_change: asNullableNumber(structure.net_gex_change),
      repair_detected: asBoolean(structure.repair_detected),
      trend_launch_watch: asBoolean(structure.trend_launch_watch),
      trend_confirmed: asBoolean(structure.trend_confirmed),
      execution_scope: typeof structure.execution_scope === "string" ? structure.execution_scope : null,
      execution_note: typeof structure.execution_note === "string" ? structure.execution_note : null,
    },
    scenario_paths: Array.isArray(raw.scenario_paths) ? raw.scenario_paths.map((item) => {
      const path = item && typeof item === "object" ? item as Record<string, unknown> : {};
      return {
        path_id: asString(path.path_id),
        label: asString(path.label),
        status: asString(path.status),
        triggers: asStringArray(path.triggers),
        targets: asNumberArray(path.targets),
        invalidation: asStringArray(path.invalidation),
        coordinate_space: typeof path.coordinate_space === "string" ? path.coordinate_space : undefined,
        execution_scope: typeof path.execution_scope === "string" ? path.execution_scope : undefined,
      };
    }) : [],
    intraday_strategy: normalizeDecisionStrategy(raw.intraday_strategy), swing_strategy: normalizeDecisionStrategy(raw.swing_strategy),
    source_refs: normalizeSourceTrace(raw.source_refs),
    artifact_refs: asStringArray(raw.artifact_refs),
    data_quality: {
      ...quality,
      cme_status: normalizeCmeStatus(quality.cme_status),
      warnings: asStringArray(quality.warnings),
    },
  };
}

function normalizeWallType(value: unknown, side?: unknown): CMEOptionsWallScore["wall_type"] {
  if (value === "Call Wall" || value === "Put Wall" || value === "Balanced Wall") {
    return value;
  }

  const mapping: Record<string, CMEOptionsWallScore["wall_type"]> = {
    "pin": "Pin Wall",
    "active": "Active Wall",
    "static": "Static Wall",
    "turnover": "Turnover Wall",
    "new": "New Wall",
    "resistance": "Resistance Wall",
    "support": "Support Wall",
    "Pin Wall": "Pin Wall",
    "Active Wall": "Active Wall",
    "Static Wall": "Static Wall",
    "Turnover Wall": "Turnover Wall",
    "New Wall": "New Wall",
    "Resistance Wall": "Resistance Wall",
    "Support Wall": "Support Wall",
  };

  if (typeof value === "string" && value in mapping) {
    const mapped = mapping[value];
    if (value === "active" || value === "Active Wall") {
      if (side === "CALL") return "Call Wall";
      if (side === "PUT") return "Put Wall";
    }
    return mapped;
  }

  if (side === "CALL") return "Call Wall";
  if (side === "PUT") return "Put Wall";
  return "Balanced Wall";
}

function normalizeNetGEXDirection(value: unknown): "positive" | "negative" | "neutral" | null {
  return value === "positive" || value === "negative" || value === "neutral" ? value : null;
}

function normalizeSourceTraceItem(value: unknown): CMEOptionsSourceTraceItem | null {
  if (!value || typeof value !== "object") {
    return null;
  }

  const item = value as Record<string, unknown>;
  const status = item.status;
  const normalizedStatus =
    status === "ok" || status === "warn" || status === "error" || status === "unavailable" || status === "info"
      ? status
      : "info";

  return {
    name: asString(item.name),
    ...(status === "PRELIMINARY" || status === "FINAL" ? { source_phase: status } : {}),
    trade_date: asString(item.trade_date),
    file: asString(item.file),
    snapshot_id: typeof item.snapshot_id === "string" ? item.snapshot_id : null,
    source_ref: asString(item.source_ref),
    status: normalizedStatus,
    endpoint: typeof item.endpoint === "string" ? item.endpoint : null,
    latest_raw_time: typeof item.latest_raw_time === "string" ? item.latest_raw_time : null,
    latest_parsed_time: typeof item.latest_parsed_time === "string" ? item.latest_parsed_time : null,
    model_version: typeof item.model_version === "string" ? item.model_version : null,
  };
}

function normalizeSourceTrace(value: unknown): CMEOptionsSourceTraceItem[] {
  if (!Array.isArray(value)) {
    return [];
  }

  return value
    .map((item) => normalizeSourceTraceItem(item))
    .filter((item): item is CMEOptionsSourceTraceItem => item !== null);
}

function normalizeClaimReviews(value: unknown): CMEOptionsAnalysisAgentSummary["claim_reviews"] {
  if (!Array.isArray(value)) {
    return [];
  }

  return value
    .map((item) => {
      if (!item || typeof item !== "object") {
        return null;
      }
      const raw = item as Record<string, unknown>;
      return {
        claim_id: asString(raw.claim_id),
        verdict: asString(raw.verdict),
        reason: asString(raw.reason),
      };
    })
    .filter((item): item is CMEOptionsAnalysisAgentSummary["claim_reviews"][number] => item !== null && Boolean(item.claim_id));
}

function normalizeAnalysisAgent(value: unknown): CMEOptionsAnalysisAgentSummary | null {
  if (!value || typeof value !== "object") {
    return null;
  }

  const raw = value as Record<string, unknown>;
  const warnings = Array.isArray(raw.warnings)
    ? raw.warnings
      .map((item) => {
        if (!item || typeof item !== "object") return null;
        const warning = item as Record<string, unknown>;
        return {
          code: asString(warning.code),
          message: asString(warning.message),
        };
      })
      .filter((item): item is { code: string; message: string } => item !== null && Boolean(item.code || item.message))
    : [];

  return {
    agent_output_id: asString(raw.agent_output_id),
    agent_name: asString(raw.agent_name),
    display_name: asString(raw.display_name, asString(raw.agent_name)),
    status: asString(raw.status),
    bias: asString(raw.bias, "neutral"),
    confidence: asNumber(raw.confidence),
    summary: asString(raw.summary_zh, asString(raw.summary)),
    fact_review_status: typeof raw.fact_review_status === "string" ? raw.fact_review_status : null,
    synthesis_status: typeof raw.synthesis_status === "string" ? raw.synthesis_status : null,
    key_findings: asStringArray(raw.key_findings),
    risk_points: asStringArray(raw.risk_points),
    watchlist: asStringArray(raw.watchlist),
    invalid_conditions: asStringArray(raw.invalid_conditions),
    claim_count: asNumber(raw.claim_count),
    claim_reviews: normalizeClaimReviews(raw.claim_reviews),
    warning_count: typeof raw.warning_count === "number" ? raw.warning_count : undefined,
    warnings,
    reading_order: asStringArray(raw.reading_order),
    consensus_points: asStringArray(raw.consensus_points),
    divergent_points: asStringArray(raw.divergent_points),
    excluded_claim_ids: asStringArray(raw.excluded_claim_ids),
    review_item_ids: asStringArray(raw.review_item_ids),
  };
}

function normalizePendingReviews(value: unknown): CMEOptionsPendingReview[] {
  if (!Array.isArray(value)) {
    return [];
  }

  return value
    .map((item) => {
      if (!item || typeof item !== "object") {
        return null;
      }
      const raw = item as Record<string, unknown>;
      return {
        review_id: asString(raw.review_id),
        claim_id: typeof raw.claim_id === "string" ? raw.claim_id : null,
        source_module: asString(raw.source_module),
        severity: asString(raw.severity, "warning"),
        reason: asString(raw.reason),
        suggested_action: typeof raw.suggested_action === "string" ? raw.suggested_action : null,
      };
    })
    .filter((item): item is CMEOptionsPendingReview => item !== null && Boolean(item.review_id));
}

function normalizeAnalysis(value: unknown): CMEOptionsAnalysis | null {
  if (!value || typeof value !== "object") {
    return null;
  }

  const raw = value as Record<string, unknown>;
  return {
    snapshot_id: typeof raw.snapshot_id === "string" ? raw.snapshot_id : null,
    run_id: typeof raw.run_id === "string" ? raw.run_id : null,
    fact_review_status: typeof raw.fact_review_status === "string" ? raw.fact_review_status : null,
    cme_options_agent: normalizeAnalysisAgent(raw.cme_options_agent),
    fact_review: normalizeAnalysisAgent(raw.fact_review),
    synthesis: normalizeAnalysisAgent(raw.synthesis),
    pending_review_count: asNumber(raw.pending_review_count),
    pending_reviews: normalizePendingReviews(raw.pending_reviews),
  };
}

function normalizeSupportResistance(value: RawCMEOptionsSnapshot["support_resistance"]): CMEOptionsSupportResistance {
  const normalizeLevels = (levels: unknown) => {
    if (!Array.isArray(levels)) {
      return [];
    }

    return levels.map((level) => {
      const entry = (level ?? {}) as RawCMEOptionsLevelItem;
      return {
        strike: asNullableNumber(entry.strike),
        wall_score: asNullableNumber(entry.wall_score),
        distance_pct: asNullableNumber(entry.distance_pct),
      };
    });
  };

  return {
    resistance: normalizeLevels(value?.resistance),
    support: normalizeLevels(value?.support),
  };
}

function normalizeNumberMap(value: unknown): Record<string, number> | null {
  if (!value || typeof value !== "object") return null;
  const map: Record<string, number> = {};
  for (const [k, v] of Object.entries(value as Record<string, unknown>)) {
    if (typeof v === "number" && Number.isFinite(v)) map[k] = v;
  }
  return Object.keys(map).length > 0 ? map : null;
}

function normalizeIVSkew(value: unknown): CMEOptionsIVSkew {
  if (!value || typeof value !== "object") return {};
  const r = value as Record<string, unknown>;
  return {
    atm_iv: asNullableNumber(r.atm_iv),
    call_25d_iv: asNullableNumber(r.call_25d_iv),
    put_25d_iv: asNullableNumber(r.put_25d_iv),
    skew_25d: asNullableNumber(r.skew_25d),
    call_10d_iv: asNullableNumber(r.call_10d_iv),
    put_10d_iv: asNullableNumber(r.put_10d_iv),
    skew_10d: asNullableNumber(r.skew_10d),
    tail_skew_10d: asNullableNumber(r.tail_skew_10d),
    interpretation: typeof r.interpretation === "string" ? r.interpretation : null,
  };
}

function normalizeGEXTopItems(value: unknown): CMEOptionsGEXTopItem[] {
  if (!Array.isArray(value)) return [];
  return value.map((item) => {
    const r = (item ?? {}) as Record<string, unknown>;
    return {
      strike: asNullableNumber(r.strike),
      call_gex: asNullableNumber(r.call_gex),
      put_gex: asNullableNumber(r.put_gex),
      net_gex: asNullableNumber(r.net_gex),
      total_gex: asNullableNumber(r.total_gex),
    };
  });
}

function normalizeGEXByExpiry(value: unknown): Record<string, CMEOptionsGEXByExpiry> {
  if (!value || typeof value !== "object") return {};
  const result: Record<string, CMEOptionsGEXByExpiry> = {};
  for (const [expiry, data] of Object.entries(value as Record<string, unknown>)) {
    if (!data || typeof data !== "object") continue;
    const r = data as Record<string, unknown>;
    const summary = r.summary && typeof r.summary === "object" ? r.summary as Record<string, unknown> : r;
    result[expiry] = {
      gex_top: normalizeGEXTopItems(r.gex_top),
      summary: {
        forward_price: asNullableNumber(summary.forward_price) ?? asNullableNumber(summary.f_value),
        f_value: asNullableNumber(summary.f_value),
        gamma_zero: asNullableNumber(summary.gamma_zero),
        gamma_zero_method: typeof summary.gamma_zero_method === "string" ? summary.gamma_zero_method : null,
        net_gex: asNullableNumber(summary.net_gex),
        call_gex: asNullableNumber(summary.call_gex),
        put_gex: asNullableNumber(summary.put_gex),
        call_gex_signed: asNullableNumber(summary.call_gex_signed),
        put_gex_signed: asNullableNumber(summary.put_gex_signed),
        total_gex: asNullableNumber(summary.total_gex),
        atm_iv: asNullableNumber(summary.atm_iv),
        time_to_expiry: asNullableNumber(summary.time_to_expiry),
        structure: typeof summary.structure === "string" ? summary.structure : null,
      },
      iv_skew: normalizeIVSkew(r.iv_skew),
    };
  }
  return result;
}

function normalizeOverviewProjection(value: unknown): CMEOptionsOverviewProjection | null {
  if (!value || typeof value !== "object") return null;
  const view = (value: unknown): CMEOptionsOverviewView | null => {
    const row = object(value), primary = object(row.primary_summary), basis = object(row.report_basis), range = object(row.analysis_range);
    const groups = [row.level_cards, row.value_rows, row.report_highlights, row.analyst_readout];
    if (typeof primary.label !== "string" || typeof primary.text !== "string" ||
        typeof basis.summary !== "string" || typeof basis.detail !== "string" || typeof range.source !== "string" ||
        !Array.isArray(row.risk_notices) || !row.risk_notices.every(item => typeof item === "string") ||
        groups.some(group => !Array.isArray(group) || !group.every(item => {
          const cell = object(item); return [cell.label, cell.value, cell.detail, cell.tone].every(v => typeof v === "string");
        })) || ![row.near_expiry, row.distribution_expiry].every(v => v === null || typeof v === "string")) return null;
    const chart = object(row.structure_chart);
    const chartRows = Array.isArray(chart.rows) ? chart.rows.map(object).filter(item => asNullableNumber(item.strike) !== null) : [];
    return { ...row, primary_summary: { label: primary.label, text: primary.text },
      structure_chart: row.structure_chart ? {
        rows: chartRows.map(item => ({ key: asString(item.key), strike: asNullableNumber(item.strike),
          expiryCode: typeof item.expiryCode === "string" ? item.expiryCode : null, expiryLabel: asString(item.expiryLabel),
          callOi: asNullableNumber(item.callOi), putOi: asNullableNumber(item.putOi), totalOi: asNullableNumber(item.totalOi),
          callDelta: asNullableNumber(item.callDelta), putDelta: asNullableNumber(item.putDelta), totalDelta: asNullableNumber(item.totalDelta),
          dominantLabel: asString(item.dominantLabel),
        })),
        hasDeltaComparison: chart.hasDeltaComparison === true,
        coverageScopeLabel: asString(chart.coverageScopeLabel), tradeDateLabel: asString(chart.tradeDateLabel),
        expiryScopeLabel: asString(chart.expiryScopeLabel),
      } : undefined,
      report_basis: { summary: basis.summary, detail: basis.detail },
      analysis_range: { min: asNullableNumber(range.min), max: asNullableNumber(range.max), source: range.source },
    } as unknown as CMEOptionsOverviewView;
  };
  const raw = object(value), aggregate = view(raw.aggregate);
  if (!aggregate) return null;
  const byExpiry: Record<string, CMEOptionsOverviewView> = {};
  for (const [expiry, data] of Object.entries(object(raw.by_expiry))) {
    const item = view(data); if (item) byExpiry[expiry] = item;
  }
  return { aggregate, by_expiry: byExpiry };
}
function normalizeDecisionPresentation(value: unknown): CMEOptionsDecisionResponse["presentation"] {
  if (!value || typeof value !== "object") return null;
  const raw = value as Record<string, unknown>;
  return raw.version === "cme-presentation.v2" ? { version: raw.version, overview: normalizeOverviewProjection(raw.overview) } : null;
}

function normalizePresentation(value: unknown): CMEOptionsPresentation | null {
  if (!value || typeof value !== "object") return null;
  const raw = value as Record<string, unknown>;
  if (raw.version !== "cme-presentation.v1" && raw.version !== "cme-presentation.v2") return null;
  const text = (v: unknown) => typeof v === "string" ? v : null;
  const point = (v: unknown) => {
    const row = object(v), strike = asNullableNumber(row.strike), amount = asNullableNumber(row.value);
    return strike === null || amount === null ? null : { strike, value: amount };
  };
  const wall = (v: unknown): CMEOptionsPresentation["directional_walls"]["CALL"] => {
    const row = object(v);
    if (row.source !== "wall_scores" && row.source !== "support_resistance" && row.source !== "gex") return null;
    return { strike: asNullableNumber(row.strike), wallScore: asNullableNumber(row.wallScore),
      oi: asNullableNumber(row.oi), deltaOi: asNullableNumber(row.deltaOi), pnt: asNullableNumber(row.pnt),
      distancePct: asNullableNumber(row.distancePct), gexValue: asNullableNumber(row.gexValue),
      expiry: text(row.expiry), source: row.source };
  };
  const level = (v: unknown) => v && typeof v === "object"
    ? normalizeSupportResistance({ support: [v] }).support[0] ?? null : null;
  const byExpiry: CMEOptionsPresentation["by_expiry"] = {};
  for (const [expiry, value] of Object.entries(object(raw.by_expiry))) {
    const row = object(value);
    if (row.expiry !== expiry) continue;
    byExpiry[expiry] = { expiry, callGex: asNullableNumber(row.callGex), putGex: asNullableNumber(row.putGex),
      netGex: asNullableNumber(row.netGex), totalGex: asNullableNumber(row.totalGex), gammaZero: asNullableNumber(row.gammaZero),
      structure: text(row.structure), callTop: point(row.callTop), putTop: point(row.putTop),
      totalTop: Array.isArray(row.totalTop) ? row.totalTop.map(point).filter((v): v is { strike: number; value: number } => v !== null) : [],
      skewNote: text(row.skewNote), dominance: asString(row.dominance, "结构未提供"),
      direction: asString(row.direction, "方向未提供"), partial: row.partial !== false };
  }
  const directional = object(raw.directional_walls), range = object(raw.analysis_range);
  const oi = object(raw.open_interest);
  return { version: raw.version, overview: raw.version === "cme-presentation.v2" ? normalizeOverviewProjection(raw.overview) : null, open_interest: { call: asNullableNumber(oi.call), put: asNullableNumber(oi.put), partial: oi.partial !== false, scope: asString(oi.scope) }, directional_walls: { CALL: wall(directional.CALL), PUT: wall(directional.PUT) },
    pin_wall: raw.pin_wall ? normalizeWallScores([raw.pin_wall])[0] ?? null : null,
    nearest_support: level(raw.nearest_support), nearest_resistance: level(raw.nearest_resistance),
    analysis_range: { min: asNullableNumber(range.min), max: asNullableNumber(range.max), source: text(range.source) },
    report_price_gamma_relation: asString(raw.report_price_gamma_relation, "unavailable"), by_expiry: byExpiry };
}

function normalizeExposure(value: unknown): CMEOptionsExposure | null {
  if (!value || typeof value !== "object") return null;
  const result: CMEOptionsExposure = {};
  for (const [expiry, data] of Object.entries(value as Record<string, unknown>)) {
    if (!data || typeof data !== "object") continue;
    const r = data as Record<string, unknown>;
    result[expiry] = {
      net_delta_exposure: typeof r.net_dex === "number" ? r.net_dex : null,
      total_vega: asNullableNumber(r.total_vega),
      total_theta: asNullableNumber(r.total_theta),
      call_delta_exposure: null,
      put_delta_exposure: null,
    };
  }
  return Object.keys(result).length > 0 ? result : null;
}

function normalizeRollSignals(value: unknown): CMEOptionsRollSignal[] {
  if (!Array.isArray(value)) return [];
  return value.map((item) => {
    const r = (item ?? {}) as Record<string, unknown>;
    return {
      roll_type: typeof r.roll_type === "string" ? r.roll_type : null,
      near_expiry: asString(r.near_expiry),
      far_expiry: asString(r.far_expiry),
      evidence: asStringArray(r.evidence),
      confidence: asNumber(r.confidence),
    };
  });
}

function normalizeParameters(value: unknown): CMEOptionsParameters {
  if (!value || typeof value !== "object") return {};
  const r = value as Record<string, unknown>;
  const analysisRange = r.analysis_range && typeof r.analysis_range === "object"
    ? r.analysis_range as Record<string, unknown>
    : null;
  return {
    f_value: typeof r.f_value === "number" ? r.f_value : null,
    r_value: typeof r.r_value === "number" ? r.r_value : (typeof r.r === "number" ? r.r : null),
    p0: typeof r.p0 === "number" ? r.p0 : (typeof r.report_p0 === "number" ? r.report_p0 : null),
    p0_source: typeof r.p0_source === "string" ? r.p0_source : (typeof r.report_p0_source === "string" ? r.report_p0_source : null),
    report_p0: typeof r.report_p0 === "number" ? r.report_p0 : null,
    report_p0_source: typeof r.report_p0_source === "string" ? r.report_p0_source : null,
    live_p0: typeof r.live_p0 === "number" ? r.live_p0 : null,
    live_p0_source: typeof r.live_p0_source === "string" ? r.live_p0_source : null,
    price_anchor_rule: typeof r.price_anchor_rule === "string" ? r.price_anchor_rule : null,
    model: typeof r.model === "string" ? r.model : null,
    used_real_gex: typeof r.used_real_gex === "boolean" ? r.used_real_gex : null,
    netgex_scope: typeof r.netgex_scope === "string" ? r.netgex_scope : null,
    analysis_range: analysisRange
      ? {
          strike_min: typeof analysisRange.strike_min === "number" ? analysisRange.strike_min : null,
          strike_max: typeof analysisRange.strike_max === "number" ? analysisRange.strike_max : null,
          source: typeof analysisRange.source === "string" ? analysisRange.source : null,
        }
      : null,
  };
}

function normalizeCalibration(value: RawCMEOptionsCalibration | undefined): CMEOptionsCalibration {
  if (!value) return {};
  return {
    calculation_method: typeof value.calculation_method === "string" ? value.calculation_method : null,
    wall_map: typeof value.wall_map === "object" && value.wall_map ? (value.wall_map as Record<string, unknown>) : null,
    wall_score_delta_1d: normalizeNumberMap(value.wall_score_delta_1d),
    wall_score_delta_1w: normalizeNumberMap(value.wall_score_delta_1w),
    oi_change_by_strike: typeof value.oi_change_by_strike === "object" ? (value.oi_change_by_strike as Record<string, number[]>) : null,
    expiry_roll_signal: normalizeRollSignals(value.expiry_roll_signal),
    near_month_vs_next_month: value.near_month_vs_next_month && typeof value.near_month_vs_next_month === "object"
      ? {
          near_total_oi: typeof (value.near_month_vs_next_month as Record<string,unknown>).near_total_oi === "number" ? (value.near_month_vs_next_month as Record<string,unknown>).near_total_oi as number : null,
          near_total_volume: null,
          next_total_oi: typeof (value.near_month_vs_next_month as Record<string,unknown>).next_total_oi === "number" ? (value.near_month_vs_next_month as Record<string,unknown>).next_total_oi as number : null,
          next_total_volume: null,
          oi_ratio: null,
          volume_ratio: null,
        }
      : null,
    calibration_warnings: Array.isArray(value.calibration_warnings) ? value.calibration_warnings.filter((item): item is string => typeof item === "string") : [],
    source_refs: Array.isArray(value.source_refs) ? value.source_refs.filter((item): item is string => typeof item === "string") : [],
  };
}

function normalizeWallScores(value: unknown, legacy = false): CMEOptionsWallScore[] {
  if (!Array.isArray(value)) {
    return [];
  }

  return value.map((item) => {
    const wall = (item ?? {}) as RawCMEOptionsWallScore;
    return {
      strike: asNullableNumber(wall.strike),
      ...(typeof wall.expiry === "string" && wall.expiry.trim() ? { expiry: wall.expiry.trim() } : {}),
      wall_type: normalizeWallType(wall.wall_type, wall.side),
      side: wall.side === "CALL" || wall.side === "PUT" ? wall.side : null,
      oi: asNullableNumber(wall.oi),
      delta_oi:
        typeof wall.oi_change === "number" && Number.isFinite(wall.oi_change)
          ? wall.oi_change
          : typeof wall.delta_oi === "number" && Number.isFinite(wall.delta_oi)
            ? wall.delta_oi
            : null,
      wall_score: asNullableNumber(wall.wall_score),
      pnt: legacy ? null : asNullableNumber(wall.pnt),
      observed_pnt: asNullableNumber(wall.observed_pnt ?? (legacy && wall.pnt ? wall.pnt : null)),
    };
  });
}

function normalizeDataSource(value: RawCMEOptionsDataSource | undefined): CMEOptionsDataSource {
  const phase = bulletinPhase(value?.status);
  const history: Record<string, CMEBulletinPhase | null> = {};
  const hashes: Record<string, string | null> = {};
  for (const item of Array.isArray(value?.source_refs) ? value.source_refs : []) {
    const ref = object(item);
    if (ref.role !== "history" || !isCMETradeDate(ref.trade_date)) continue;
    const prior = bulletinPhase(ref.phase);
    const day = ref.trade_date;
    history[day] = day in history && history[day] !== prior ? null : prior;
    const hash = asString(ref.raw_sha256);
    hashes[day] = /^[a-f0-9]{64}$/.test(hash) && (!(day in hashes) || hashes[day] === hash) ? hash : null;
  }
  return {
    product: asString(value?.product),
    status: phase === "PRELIMINARY" ? "PRELIM" : phase ?? "UNKNOWN",
    history_phases: history,
    history_sha256: hashes,
    raw_sha256: asString(object(value?.input_snapshot_ids).raw_file_sha256),
    feature_version: asString(value?.feature_version),
    feature_revision: asString(value?.feature_revision),
    expiries: asStringArray(value?.expiries),
    row_count: asNullableNumber(value?.row_count),
    report_date: typeof value?.report_date === "string" ? value.report_date : null,
    source_url: typeof value?.source_url === "string" ? value.source_url : null,
    input_snapshot_ids: asStringArray(value?.input_snapshot_ids),
  };
}

function buildFallbackSourceTrace(payload: RawCMEOptionsSnapshot, date?: string): CMEOptionsSourceTraceItem[] {
  const dataSource = payload.data_source;
  const sourceUrl = typeof dataSource?.source_url === "string" ? dataSource.source_url : "";
  const inputSnapshotIds = asStringArray(dataSource?.input_snapshot_ids);

  if (!sourceUrl && inputSnapshotIds.length === 0) {
    return [];
  }

  return [
    {
      name: asString(dataSource?.product, "CME Options"),
      trade_date: asString(payload.trade_date, date ?? ""),
      file: sourceUrl,
      snapshot_id: inputSnapshotIds[0] ?? null,
      source_ref: sourceUrl || `${CME_OPTIONS_SNAPSHOT_PATH}#${date ?? "latest"}`,
      status: "info",
      endpoint: buildSnapshotPath(date),
      latest_raw_time: null,
      latest_parsed_time: null,
      model_version: typeof payload.version === "string" ? payload.version : null,
    },
  ];
}

function createUnavailableResponse(reason: string): CMEOptionsResponse {
  return {
    trade_date: "unavailable",
    data_source: {
      product: "",
      status: "PRELIM",
      expiries: [],
      row_count: null,
    },
    parameters: {
      f_value: 0,
      r_value: 0,
    },
    gex: {
      netgex_aggregate: {
        net_gex: null,
        net_gex_direction: null,
        gamma_zero: {
          price: null,
          method: "",
        },
      },
      by_expiry: {},
    },
    wall_scores: [],
    support_resistance: { resistance: [], support: [] },
    intent: { type: "neutral", confidence: null, score: null, evidence: [] },
    calibration: {},
    source_trace: [],
    has_data: false,
    source: "unavailable",
    error_reason: reason,
    run_id: null,
    snapshot_id: null,
    analysis: null,
  };
}

function cmeReadError(cause: unknown): Error {
  if (!(cause instanceof ApiError)) return new Error("CME 期权服务连接失败，请稍后重试。");
  let reason: unknown;
  try { reason = JSON.parse(cause.responseBody ?? "null")?.detail?.reason; } catch { /* untrusted response */ }
  const messages: Record<number, string> = {
    404: reason === "publication_missing" ? "未找到所选日期的 CME 期权发布结果。" : "CME 期权读取接口不可用（404）。",
    503: "CME 期权预生成结果暂未就绪或数据库不可用，请稍后重试。",
    409: "CME 期权发布结果已被质量、来源或版本屏障阻断。",
  };
  // Public status controls display. Raw responseBody may contain SQL, paths or
  // untrusted text and must never be copied into visible financial prose.
  return new ApiError(messages[cause.status ?? 0] ?? "CME 期权数据读取失败，请稍后重试。",
    { status: cause.status, url: cause.url });
}

export function isCMETradeDate(value: unknown): value is string {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const day = new Date(`${value}T00:00:00Z`);
  return Number.isFinite(day.getTime()) && day.getUTCFullYear() > 0 && day.toISOString().slice(0, 10) === value;
}

export async function fetchCMEOptionsDates(source: "research" | "observation" = "research", init?: RequestInit): Promise<string[]> {
  const path = source === "research" ? CME_OPTIONS_DATES_PATH : "/api/options/observation-dates";
  let payload: RawCMEOptionsDatesResponse;
  try {
    payload = await fetchJson<RawCMEOptionsDatesResponse>(path, init);
  } catch (cause) {
    throw cmeReadError(cause);
  }
  if (!Array.isArray(payload?.dates) || !payload.dates.every(isCMETradeDate)) {
    throw new Error("交易日目录格式无效");
  }
  return sortDatesDesc([...new Set(payload.dates)]);
}

function buildSnapshotPath(date?: string): string {
  if (!date) {
    return CME_OPTIONS_SNAPSHOT_PATH;
  }

  return `${CME_OPTIONS_SNAPSHOT_PATH}?date=${encodeURIComponent(date)}`;
}

function normalizeObservedOpenInterest(value: unknown): CMEOptionsObservedOpenInterestItem[] {
  if (!Array.isArray(value)) return [];
  return value
    .filter((row): row is Record<string, unknown> => Boolean(row) && typeof row === "object")
    .map((row) => ({
      expiry: asString(row.expiry),
      side: asString(row.side),
      contracts: asNullableNumber(row.contracts),
      open_interest: asNullableNumber(row.open_interest),
    }));
}

function normalizeExpirySelection(value: unknown): CMEOptionsExpirySelection | null {
  if (!value || typeof value !== "object") return null;
  const raw = value as Record<string, unknown>;
  const selected = asStringArray(raw.selected_expiries).map((item) => item.trim()).filter(Boolean);
  const allCount = asNullableNumber(raw.all_expiry_count);
  const hiddenCount = asNullableNumber(raw.hidden_expiry_count);
  if (selected.length === 0 && allCount === null && hiddenCount === null) return null;
  return {
    selected_expiries: selected,
    all_expiry_count: allCount !== null ? Math.max(0, Math.trunc(allCount)) : selected.length,
    hidden_expiry_count: hiddenCount !== null ? Math.max(0, Math.trunc(hiddenCount)) : 0,
    ...(typeof raw.policy === "string" && raw.policy.trim() ? { policy: raw.policy.trim() } : {}),
  };
}

function normalizeApiSnapshot(payload: RawCMEOptionsSnapshot, date?: string): CMEOptionsResponse {
  const intent = recordedIntent(payload.intent);
  const wallScores = normalizeWallScores(payload.wall_scores, payload.pnt_activity_method !== PNT_METHOD);
  const sourceTrace = normalizeSourceTrace(payload.source_trace);

  if (!Array.isArray(payload.wall_scores)) {
    throw new ApiError("CME Options API 响应缺少 wall_scores", {
      url: CME_OPTIONS_SNAPSHOT_PATH,
    });
  }

  const activeExpiries = Array.isArray(payload.active_expiries)
    ? asStringArray(payload.active_expiries).map((item) => item.trim()).filter(Boolean)
    : undefined;
  const expirySelection = normalizeExpirySelection(payload.expiry_selection);
  const activeObservedOpenInterest = Array.isArray(payload.active_observed_open_interest)
    ? normalizeObservedOpenInterest(payload.active_observed_open_interest)
    : undefined;
  const aggregate = payload.gex?.netgex_aggregate;
  const netGex = asNullableNumber(aggregate?.net_gex);

  return {
    observation_only: payload.observation_only === true,
    quality_snapshot_id: typeof payload.quality_snapshot_id === "string" ? payload.quality_snapshot_id : null,
    observed_open_interest: normalizeObservedOpenInterest(payload.observed_open_interest),
    ...(activeExpiries !== undefined ? { active_expiries: activeExpiries } : {}),
    ...(expirySelection !== null ? { expiry_selection: expirySelection } : {}),
    ...(activeObservedOpenInterest !== undefined ? { active_observed_open_interest: activeObservedOpenInterest } : {}),
    trade_date: asString(payload.trade_date, "unavailable"),
    run_id: typeof payload.run_id === "string" ? payload.run_id : null,
    snapshot_id: typeof payload.snapshot_id === "string" ? payload.snapshot_id : null,
    data_source: normalizeDataSource(payload.data_source),
    parameters: normalizeParameters(payload.parameters),
    gex: {
      netgex_aggregate: {
        net_gex: netGex,
        net_gex_direction: netGex === null ? null : normalizeNetGEXDirection(aggregate?.net_gex_direction),
        gamma_zero: {
          price: asNullableNumber(payload.gex?.netgex_aggregate?.gamma_zero?.price),
          method: asString(payload.gex?.netgex_aggregate?.gamma_zero?.method),
        },
      },
      by_expiry: normalizeGEXByExpiry(payload.gex?.by_expiry),
    },
    wall_scores: wallScores,
    support_resistance: normalizeSupportResistance(payload.support_resistance),
    intent: {
      type: asString(intent.type, "unavailable"),
      confidence: asNullableNumber(intent.confidence),
      score: asNullableNumber(intent.score),
      evidence: asStringArray(intent.evidence),
    },
    calibration: normalizeCalibration(payload.calibration),
    source_trace: sourceTrace.length > 0 ? sourceTrace : buildFallbackSourceTrace(payload, date),
    has_data: typeof payload.has_data === "boolean" ? payload.has_data : wallScores.length > 0,
    error_reason: typeof payload.error_reason === "string" ? payload.error_reason : undefined,
    source: "api",
    analysis: normalizeAnalysis(payload.analysis),
    exposure: normalizeExposure(payload.exposure),
    presentation: normalizePresentation(payload.presentation),
    roll_signals: normalizeRollSignals(payload.roll_signals),
    normalization: typeof payload.normalization === "object" ? (payload.normalization as Record<string, unknown>) : null,
    data_quality: typeof payload.data_quality === "object" ? payload.data_quality : null,
    audit: typeof payload.audit === "object" ? (payload.audit as Record<string, unknown>) : null,
  };
}

function isMissingAnalysisSnapshot(cause: unknown): boolean {
  if (!(cause instanceof ApiError) || cause.status !== 404 || !cause.responseBody) return false;
  try {
    const path = new URL(cause.url, "http://finance-agent.local").pathname;
    const body = JSON.parse(cause.responseBody);
    return path === CME_OPTIONS_SNAPSHOT_PATH && (body?.detail === "Options snapshot not found" || body?.detail?.reason === "publication_missing");
  } catch {
    return false;
  }
}

export async function fetchCMEOptionsData(
  date?: string,
  includeObservations = false,
  init?: RequestInit,
): Promise<CMEOptionsResponse> {
  if (includeObservations) {
    // Observation identity chooses the date; unpublished research never supplies old values.
    let observation: RawCMEOptionsSnapshot | null = null;
    try {
      observation = await fetchJson<RawCMEOptionsSnapshot>(
        `/api/options/observations${date ? `?date=${encodeURIComponent(date)}` : ""}`,
        init,
      );
    } catch (cause) {
      if (init?.signal?.aborted || (cause instanceof Error && cause.name === "AbortError")) {
        throw cause;
      }
      if (!(cause instanceof ApiError && cause.status === 404)) return createUnavailableResponse(cmeReadError(cause).message);
    }
    if (observation && (!isCMETradeDate(observation.trade_date) || (date && observation.trade_date !== date))) {
      // The independently read research snapshot can still satisfy the requested date.
      const research = await fetchCMEOptionsData(date, false, init);
      return research.has_data ? research : createUnavailableResponse("公告观测的交易日无法与当前选择核对。");
    }
    const selectedDate = date ?? (observation?.trade_date ? String(observation.trade_date) : undefined);
    const research = await fetchCMEOptionsData(selectedDate, false, init);
    // Legacy snapshot endpoints can also return an observation. In that case the
    // registered observation carries the identity used by its quality record.
    if (!observation || (research.has_data && !research.observation_only)) return research;
    const observed = normalizeApiSnapshot(observation, selectedDate);
    return { ...observed, research_unavailable_reason: research.error_reason };
  }
  try {
    const payload = await fetchJson<RawCMEOptionsSnapshot>(buildSnapshotPath(date), init);
    if (date && payload.trade_date !== date) {
      return createUnavailableResponse("研究快照的交易日与当前选择不符。");
    }
    return normalizeApiSnapshot(payload, date);
  } catch (apiCause) {
    if (init?.signal?.aborted || (apiCause instanceof Error && apiCause.name === "AbortError")) {
      throw apiCause;
    }
    let apiError: string;
    if (isMissingAnalysisSnapshot(apiCause)) {
      apiError = date
        ? `未找到所选交易日（${date}）可读取的 CME 期权分析快照。`
        : "当前未找到可读取的 CME 期权分析快照。";
    } else {
      apiError = cmeReadError(apiCause).message;
    }
    // The selected report date is part of the result identity. A failed
    // snapshot must stay unavailable instead of silently borrowing an
    // unrelated bundled example.
    return createUnavailableResponse(apiError);
  }
}

export async function fetchCMEOptionsDecision(date?: string, init?: RequestInit): Promise<CMEOptionsDecisionResponse> {
  try {
    const payload = await fetchJson<unknown>(buildDecisionPath(date), init);
    return normalizeDecisionResponse(payload);
  } catch (cause) {
    if (init?.signal?.aborted || (cause instanceof Error && cause.name === "AbortError")) {
      throw cause;
    }
    throw cmeReadError(cause);
  }
}

function normalizeChainItem(value: unknown): CMEOptionsChainItem | null {
  if (!value || typeof value !== "object") return null;
  const raw = value as Record<string, unknown>;
  const strike = asNullableNumber(raw.strike);
  if (strike === null) return null;
  return {
    expiry: asString(raw.expiry, "—"),
    strike,
    call_oi: asNullableNumber(raw.call_oi),
    put_oi: asNullableNumber(raw.put_oi),
    total_oi: asNullableNumber(raw.total_oi),
    call_delta_oi: asNullableNumber(raw.call_delta_oi),
    put_delta_oi: asNullableNumber(raw.put_delta_oi),
    delta_oi: asNullableNumber(raw.delta_oi),
    call_settlement: asNullableNumber(raw.call_settlement),
    put_settlement: asNullableNumber(raw.put_settlement),
    call_delta: asNullableNumber(raw.call_delta),
    put_delta: asNullableNumber(raw.put_delta),
    volume: asNullableNumber(raw.volume),
    block: asNullableNumber(raw.block),
    pnt: asNullableNumber(raw.pnt),
    call_iv: asNullableNumber(raw.call_iv),
    put_iv: asNullableNumber(raw.put_iv),
    gex: asNullableNumber(raw.gex),
    wall_score: asNullableNumber(raw.wall_score),
    wall_type: typeof raw.wall_type === "string" ? raw.wall_type : null,
  };
}

function buildChainPath(params: CMEOptionsChainParams): string {
  const search = new URLSearchParams();
  if (params.date) search.set("date", params.date);
  if (params.expiry) search.set("expiry", params.expiry);
  if (params.side) search.set("side", params.side);
  if (typeof params.strike_min === "number" && Number.isFinite(params.strike_min)) {
    search.set("strike_min", String(Math.round(params.strike_min)));
  }
  if (typeof params.strike_max === "number" && Number.isFinite(params.strike_max)) {
    search.set("strike_max", String(Math.round(params.strike_max)));
  }
  if (params.sort_by) search.set("sort_by", params.sort_by);
  if (params.sort_dir) search.set("sort_dir", params.sort_dir);
  if (typeof params.page === "number" && Number.isFinite(params.page) && params.page >= 1) {
    search.set("page", String(Math.trunc(params.page)));
  }
  if (typeof params.limit === "number" && Number.isFinite(params.limit) && params.limit >= 1) {
    search.set("limit", String(Math.trunc(params.limit)));
  }
  if (params.includeObservationFallback === true) {
    search.set("include_observation_fallback", "true");
  }
  const qs = search.toString();
  return qs ? `${CME_OPTIONS_CHAIN_PATH}?${qs}` : CME_OPTIONS_CHAIN_PATH;
}

export async function fetchCMEOptionsChain(
  params: CMEOptionsChainParams = {},
  init?: RequestInit,
): Promise<CMEOptionsChainResponse> {
  const path = buildChainPath(params);
  try {
    const payload = await fetchJson<unknown>(path, init);
    if (!payload || typeof payload !== "object" || !Array.isArray((payload as { items?: unknown }).items)) {
      throw new ApiError("CME Options chain API 响应无效", { url: path });
    }
    const raw = payload as Record<string, unknown>;
    if (!isCMETradeDate(raw.trade_date) || (raw.record_kind !== "observation" && raw.record_kind !== "research")) {
      throw new ApiError("公告链缺少有效的交易日或记录类型。", { url: path });
    }
    const bandRaw = raw.strike_band && typeof raw.strike_band === "object" ? raw.strike_band as Record<string, unknown> : null;
    const bandMin = bandRaw ? asNullableNumber(bandRaw.min) : null;
    const bandMax = bandRaw ? asNullableNumber(bandRaw.max) : null;
    const summaries: CMEOptionsChainExpirySummary[] = Array.isArray(raw.expiry_summaries)
      ? raw.expiry_summaries
          .filter((entry): entry is Record<string, unknown> => Boolean(entry) && typeof entry === "object")
          .map((entry) => ({
            expiry: asString(entry.expiry, "—"),
            total_oi: asNullableNumber(entry.total_oi),
            oi_share: asNullableNumber(entry.oi_share),
          }))
      : [];
    return {
      trade_date: raw.trade_date,
      snapshot_id: asString(raw.snapshot_id) || null,
      record_kind: raw.record_kind,
      anchor_price: asNullableNumber(raw.anchor_price),
      anchor_source: typeof raw.anchor_source === "string" ? raw.anchor_source : null,
      strike_band: bandMin !== null && bandMax !== null ? { min: bandMin, max: bandMax } : null,
      selected_expiries: asStringArray(raw.selected_expiries),
      expiry_summaries: summaries,
      total_chain_oi: asNullableNumber(raw.total_chain_oi),
      window_oi: asNullableNumber(raw.window_oi),
      window_oi_share: asNullableNumber(raw.window_oi_share),
      total_rows: Math.max(0, Math.trunc(asNumber(raw.total_rows, 0))),
      page: Math.max(1, Math.trunc(asNumber(raw.page, params.page ?? 1))),
      limit: Math.max(1, Math.trunc(asNumber(raw.limit, params.limit ?? 50))),
      items: (raw.items as unknown[])
        .map(normalizeChainItem)
        .filter((item): item is CMEOptionsChainItem => item !== null),
    };
  } catch (cause) {
    if (init?.signal?.aborted || (cause instanceof Error && cause.name === "AbortError")) {
      throw cause;
    }
    throw cmeReadError(cause);
  }
}

// Never splice another revision into a paginated window or a research row.
export async function fetchCMEChainWindow(
  date: string, expiry: string | undefined, anchor: number, width: number, signal: AbortSignal,
) {
  const params = {
    date, expiry, limit: 200, sort_by: "strike", sort_dir: "asc",
    strike_min: width ? Math.ceil(anchor - width) : undefined,
    strike_max: width ? Math.floor(anchor + width) : undefined,
  } as const;
  const readPage = (page: number) => fetchCMEOptionsChain({ ...params, page }, { signal });
  const first = await readPage(1);
  const items: CMEOptionsChainItem[] = [];
  const seen = new Set<string>();
  const pages = Math.max(1, Math.ceil(first.total_rows / params.limit));
  for (let page = 1; page <= pages; page++) {
    const batch = page === 1 ? first : await readPage(page);
    if (batch.trade_date !== date || batch.record_kind !== "research" || batch.page !== page ||
        batch.snapshot_id !== first.snapshot_id || batch.total_rows !== first.total_rows || batch.window_oi !== first.window_oi ||
        batch.strike_band?.min !== first.strike_band?.min || batch.strike_band?.max !== first.strike_band?.max ||
        batch.anchor_price !== first.anchor_price || batch.selected_expiries.join() !== first.selected_expiries.join() ||
        batch.items.length !== Math.min(params.limit, first.total_rows - items.length)) {
      throw new Error("期权链分页范围或合计不一致。");
    }
    for (const row of batch.items) {
      const key = `${row.expiry}|${row.strike}`;
      if (seen.has(key) || (expiry && row.expiry !== expiry) ||
          (width && Math.abs(row.strike - anchor) > width)) {
        throw new Error("期权链含重复档位或范围外记录。");
      }
      seen.add(key);
      items.push(row);
    }
  }
  return {
    items, expiries: expiry ? [expiry] : first.selected_expiries, anchor: first.anchor_price,
    snapshotId: first.snapshot_id, strikeBand: first.strike_band,
    month: first.expiry_summaries.find(row => row.expiry === expiry), windowOi: first.window_oi,
  };
}
