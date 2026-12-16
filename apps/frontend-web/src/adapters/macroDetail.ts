import { sameResearchInstant } from "@/adapters/researchWorkbench";
import { fetchJson } from "@/adapters/apiClient";
import { fetchMarketMonitorHistory, type MarketMonitorHistoryResponse } from "@/adapters/marketMonitor";
import type { FedWatchMeeting, FedWatchView } from "@/hooks/useFedWatch";
import type { WorkbenchFedWatchLatest, WorkbenchFedWatchSnapshot } from "@/hooks/useWorkbenchEvidence";
import type {
  MacroGrowthMetricView,
  MacroGrowthView,
  MacroIndicatorView,
  MacroInflationSeriesView,
  MacroInflationView,
  MacroLatestHeader,
  MacroLatestResponse,
  LiquidityGroupView,
  LiquidityMetricView,
  LiquidityReadModel,
} from "@/types/market-monitor";

const object = (value: unknown): Record<string, unknown> => (
  value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {}
);
const text = (value: unknown): string | null => typeof value === "string" && value.trim() ? value : null;
const number = (value: unknown): number | null => typeof value === "number" && Number.isFinite(value) ? value : null;
const numeric = (value: unknown): number | null => {
  const direct = number(value);
  if (direct !== null) return direct;
  if (typeof value !== "string" || !value.trim()) return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
};
const boolean = (value: unknown): boolean | null => typeof value === "boolean" ? value : null;

export function macroPublicationSourceLabel(source: unknown): string | null {
  if (source === "registered_research_snapshot") return "已登记研究结果";
  if (source === "registered_macro_feature_snapshot") return "市场宏观观察";
  return null;
}

function records(value: unknown): Array<Record<string, unknown>> {
  return Array.isArray(value) ? value.map(object).filter(item => Object.keys(item).length > 0) : [];
}

function stringList(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string" && item.trim().length > 0) : [];
}

function sourceRefs(value: unknown): Array<Record<string, unknown>> {
  if (Array.isArray(value)) return records(value);
  if (value && typeof value === "object") return records(Object.values(value));
  return [];
}

function normalizeMacroIndicator(key: string, value: unknown): MacroIndicatorView {
  const raw = object(value);
  const components = records(raw.components).map(component => ({
    source_symbol: text(component.source_symbol) ?? "",
    date: text(component.date),
    value: number(component.value),
  })).filter(component => component.source_symbol.length > 0);
  return {
    symbol: text(raw.symbol) ?? key,
    date: text(raw.date),
    value: number(raw.value),
    daily_change: number(raw.daily_change),
    weekly_change: number(raw.weekly_change),
    monthly_change: number(raw.monthly_change),
    unit: text(raw.unit) ?? "",
    label: text(raw.label) ?? key,
    direction_note: text(raw.direction_note) ?? "",
    derivation_version: text(raw.derivation_version),
    previous_date: text(raw.previous_date),
    previous_value: number(raw.previous_value),
    weekly_anchor_date: text(raw.weekly_anchor_date),
    weekly_anchor_value: number(raw.weekly_anchor_value),
    monthly_anchor_date: text(raw.monthly_anchor_date),
    monthly_anchor_value: number(raw.monthly_anchor_value),
    components,
    status: text(raw.status),
    reason: text(raw.reason),
    source_refs: sourceRefs(raw.source_refs),
  };
}

function normalizeMacroInflationSeries(key: string, value: unknown): MacroInflationSeriesView {
  const raw = object(value);
  return {
    series_key: text(raw.series_key) ?? key,
    status: text(raw.status) ?? "unknown",
    reason: text(raw.reason),
    symbol: text(raw.symbol),
    observation_date: text(raw.observation_date),
    level: number(raw.level),
    adjustment: text(raw.adjustment),
    mom_pct: number(raw.mom_pct),
    yoy_pct: number(raw.yoy_pct),
    yoy_basis: text(raw.yoy_basis),
    saar_3m_pct: number(raw.saar_3m_pct),
    saar_6m_pct: number(raw.saar_6m_pct),
    previous_saar_3m_pct: number(raw.previous_saar_3m_pct),
    momentum: text(raw.momentum),
    formula: text(raw.formula),
  };
}

function normalizeMacroInflation(value: unknown): MacroInflationView | null {
  if (value === null || value === undefined) return null;
  const raw = object(value);
  const seriesRaw = object(raw.series);
  const series = Object.fromEntries(Object.entries(seriesRaw).map(([key, row]) => [key, normalizeMacroInflationSeries(key, row)]));
  const assessmentsRaw = object(raw.assessments);
  for (const key of ["surprise", "ppi_pce_mapping"]) {
    if (!Object.keys(object(assessmentsRaw[key])).length && Object.keys(object(raw[key])).length) {
      assessmentsRaw[key] = raw[key];
    }
  }
  const assessments = Object.fromEntries(Object.entries(assessmentsRaw).map(([key, row]) => {
    const assessment = object(row);
    return [key, { status: text(assessment.status) ?? "unknown", reason: text(assessment.reason) }];
  }));
  return {
    schema_version: text(raw.schema_version),
    as_of: text(raw.as_of),
    inflation_type: text(raw.inflation_type),
    series,
    assessments,
    limitations: stringList(raw.limitations),
  };
}

function normalizeMacroGrowthMetric(key: string, value: unknown): MacroGrowthMetricView {
  const raw = object(value);
  return {
    symbol: text(raw.symbol) ?? key,
    label: text(raw.label) ?? key,
    status: text(raw.status) ?? "unknown",
    reason: text(raw.reason),
    value: number(raw.value),
    unit: text(raw.unit) ?? "",
    observation_date: text(raw.observation_date),
    reference_period: text(raw.reference_period),
    previous_reference_period: text(raw.previous_reference_period),
    previous_value: number(raw.previous_value),
    change: number(raw.change),
    release_date: text(raw.release_date),
    release_time: text(raw.release_time),
    release_time_precision: text(raw.release_time_precision),
    source_key: text(raw.source_key),
    collector_status: text(raw.collector_status),
    source_staleness: text(raw.source_staleness),
    expected_freshness: text(raw.expected_freshness),
    expected_release_date: text(raw.expected_release_date),
    expected_release_time: text(raw.expected_release_time),
    expected_release_timezone: text(raw.expected_release_timezone),
    actual_latest_date: text(raw.actual_latest_date),
    official_latest_date: text(raw.official_latest_date),
    source: text(raw.source),
    source_url: text(raw.source_url),
    source_retrieved_at: text(raw.source_retrieved_at),
  };
}

function normalizeMacroGrowth(value: unknown): MacroGrowthView | null {
  if (value === null || value === undefined) return null;
  const raw = object(value);
  const metricsRaw = object(raw.metrics);
  return {
    as_of: text(raw.as_of),
    status: text(raw.status) ?? "unknown",
    unavailable_symbols: stringList(raw.unavailable_symbols),
    warnings: stringList(raw.warnings),
    metrics: Object.fromEntries(Object.entries(metricsRaw).map(([key, row]) => [key, normalizeMacroGrowthMetric(key, row)])),
  };
}

function normalizeMacroHeader(value: unknown, flat: Record<string, unknown> = {}): MacroLatestHeader {
  const raw = object(value);
  const dataVersion = object(flat.data_version);
  const pickText = (...keys: string[]): string | null => {
    for (const key of keys) {
      const internal = text(raw[key]);
      if (internal) return internal;
      const topLevel = text(flat[key]);
      if (topLevel) return topLevel;
    }
    return null;
  };
  const pickVersion = (key: string): string | null => text(raw[key]) ?? text(flat[key]) ?? text(dataVersion[key]);
  return {
    asset: pickText("asset"),
    trade_date: pickText("trade_date"),
    analysis_cutoff: pickText("analysis_cutoff"),
    schema_version: pickVersion("schema_version"),
    rule_version: pickVersion("rule_version"),
    status: pickText("status", "result_status"),
    quality_status: pickText("quality_status"),
    quality_reason: pickText("quality_reason"),
    input_known_at: pickText("input_known_at"),
    computed_at: pickText("computed_at"),
    persisted_at: pickText("persisted_at"),
    input_set_hash: pickVersion("input_set_hash"),
    input_identity_status: pickText("input_identity_status"),
    publishable: boolean(raw.publishable) ?? boolean(flat.publishable),
  };
}

function normalizeMacroDataVersion(value: unknown): MacroLatestResponse["data_version"] {
  const raw = object(value);
  if (!Object.keys(raw).length) return null;
  return {
    schema_version: text(raw.schema_version),
    rule_version: text(raw.rule_version),
    input_set_hash: text(raw.input_set_hash),
    content_hash: text(raw.content_hash),
  };
}

export function normalizeMacroLatest(value: unknown): MacroLatestResponse {
  const raw = object(value);
  const indicatorsRaw = object(raw.indicators);
  const headerRaw = object(raw.header);
  const compatibilityRaw = object(raw.compatibility);
  const explicitCompatibility = Object.keys(compatibilityRaw).length
    ? compatibilityRaw
    : object(raw.compatibility_metadata);
  const compatibility = Object.fromEntries([
    "employment", "official_etf", "cot", "cot_reports",
  ].filter(key => raw[key] !== undefined || explicitCompatibility[key] !== undefined).map(key => [
    key,
    explicitCompatibility[key] !== undefined ? explicitCompatibility[key] : raw[key],
  ]));
  return {
    header: normalizeMacroHeader(headerRaw, raw),
    indicators: Object.fromEntries(Object.entries(indicatorsRaw).map(([key, row]) => [key, normalizeMacroIndicator(key, row)])),
    inflation: normalizeMacroInflation(raw.inflation),
    growth: normalizeMacroGrowth(raw.growth),
    conclusion: Object.keys(object(raw.conclusion)).length ? object(raw.conclusion) : null,
    inputs: records(raw.inputs),
    compatibility,
    aliases: records(raw.aliases),
    as_of: text(raw.as_of) ?? text(raw.header && object(raw.header).analysis_cutoff),
    trade_date: text(raw.trade_date) ?? text(raw.header && object(raw.header).trade_date),
    run_id: text(raw.run_id),
    snapshot_id: text(raw.snapshot_id),
    source: text(raw.source),
    status: text(raw.status) ?? text(raw.header && object(raw.header).status),
    result_id: text(raw.result_id) ?? text(headerRaw.result_id),
    data_version: normalizeMacroDataVersion(raw.data_version),
    quality_status: text(raw.quality_status) ?? text(raw.header && object(raw.header).quality_status),
    input_identity_status: text(raw.input_identity_status) ?? text(raw.header && object(raw.header).input_identity_status),
    publication_status: text(raw.publication_status),
    facts_status: text(raw.facts_status),
    research_status: text(raw.research_status),
    source_refs: sourceRefs(raw.source_refs),
  };
}

function normalizeLiquidityComparison(value: unknown): { date: string | null; value: number | null } {
  const raw = object(value);
  return { date: text(raw.date), value: numeric(raw.value) };
}

function normalizeLiquidityMetric(key: string, value: unknown): LiquidityMetricView {
  const raw = object(value);
  const comparison = object(raw.comparison);
  const quality = object(raw.quality);
  const interpretation = object(raw.interpretation);
  return {
    symbol: text(raw.symbol) ?? key,
    date: text(raw.date),
    value: numeric(raw.value),
    daily_change: numeric(raw.daily_change),
    weekly_change: numeric(raw.weekly_change),
    monthly_change: numeric(raw.monthly_change),
    unit: text(raw.unit) ?? "",
    label: text(raw.label) ?? key,
    direction_note: text(raw.direction_note) ?? "",
    derivation_version: text(raw.derivation_version),
    previous_date: text(raw.previous_date),
    previous_value: numeric(raw.previous_value),
    weekly_anchor_date: text(raw.weekly_anchor_date),
    weekly_anchor_value: numeric(raw.weekly_anchor_value),
    monthly_anchor_date: text(raw.monthly_anchor_date),
    monthly_anchor_value: numeric(raw.monthly_anchor_value),
    components: records(raw.components).map(component => ({
      source_symbol: text(component.source_symbol) ?? "",
      date: text(component.date),
      value: numeric(component.value),
    })).filter(component => component.source_symbol.length > 0),
    comparison: {
      previous: normalizeLiquidityComparison(comparison.previous),
      weekly: normalizeLiquidityComparison(comparison.weekly),
      monthly: normalizeLiquidityComparison(comparison.monthly),
    },
    status: text(raw.status) ?? "unavailable",
    quality: {
      status: text(quality.status) ?? "unknown",
      gaps: stringList(quality.gaps),
      reason: text(quality.reason),
    },
    source_refs: sourceRefs(raw.source_refs),
    interpretation: { status: text(interpretation.status) ?? "unknown", reason: text(interpretation.reason) },
  };
}

function normalizeLiquidityGroup(key: string, value: unknown): LiquidityGroupView {
  const raw = object(value);
  const metricsRaw = object(raw.metrics);
  const metrics = Array.isArray(raw.metrics)
    ? raw.metrics.map((row, index) => normalizeLiquidityMetric(String(index), row))
    : Object.entries(metricsRaw).map(([metricKey, row]) => normalizeLiquidityMetric(metricKey, row));
  return {
    key: text(raw.key) ?? key,
    label: text(raw.label) ?? key,
    status: text(raw.status) ?? "unavailable",
    metrics,
  };
}

export function normalizeLiquidityReadModel(value: unknown): LiquidityReadModel {
  const raw = object(value);
  const parent = object(raw.parent);
  const quality = object(raw.quality);
  const interpretation = object(raw.interpretation);
  const dataVersion = object(raw.data_version);
  const groupsRaw = object(raw.groups);
  const groups = Object.fromEntries(Object.entries(groupsRaw).map(([key, row]) => [key, normalizeLiquidityGroup(key, row)]));
  return {
    schema_version: text(raw.schema_version),
    view_version: text(raw.view_version),
    view_kind: text(raw.view_kind),
    result_id: text(raw.result_id),
    macro_result_id: text(raw.macro_result_id),
    status: text(raw.status) ?? "unavailable",
    reason: text(raw.reason),
    channel: text(raw.channel),
    research_first: raw.research_first === true,
    asset: text(raw.asset),
    trade_date: text(raw.trade_date),
    run_id: text(raw.run_id),
    requested_at: text(raw.requested_at),
    analysis_cutoff: text(raw.analysis_cutoff),
    publication_status: text(raw.publication_status),
    publication_id: text(raw.publication_id),
    snapshot_id: text(raw.snapshot_id),
    research_snapshot_id: text(raw.research_snapshot_id),
    feature_snapshot_id: text(raw.feature_snapshot_id),
    result_status: text(raw.result_status),
    result_quality_status: text(raw.result_quality_status),
    result_quality_reason: text(raw.result_quality_reason),
    input_identity_status: text(raw.input_identity_status),
    data_version: Object.keys(dataVersion).length ? {
      schema_version: text(dataVersion.schema_version),
      rule_version: text(dataVersion.rule_version),
      input_set_hash: text(dataVersion.input_set_hash),
      content_hash: text(dataVersion.content_hash),
    } : null,
    parent,
    quality: {
      status: text(quality.status) ?? "unknown",
      gaps: stringList(quality.gaps),
      reason: text(quality.reason),
    },
    groups,
    source_refs: sourceRefs(raw.source_refs),
    interpretation: { status: text(interpretation.status) ?? "unknown", reason: text(interpretation.reason) },
    page_layer: text(raw.page_layer),
  };
}

function meeting(value: unknown): FedWatchMeeting | null {
  const raw = object(value);
  const meetingDate = text(raw.meeting_date) ?? text(raw.date);
  if (!meetingDate) return null;
  const bins = Array.isArray(raw.bins)
    ? raw.bins.map(item => {
      const row = object(item);
      const targetLow = number(row.target_low);
      const targetHigh = number(row.target_high);
      const probability = number(row.probability);
      return targetLow !== null && targetHigh !== null && probability !== null && probability >= 0 && probability <= 1
        ? { target_low: targetLow, target_high: targetHigh, probability }
        : null;
    }).filter((item): item is { target_low: number; target_high: number; probability: number } => item !== null)
    : [];
  const comparisonRaw = object(raw.comparisons);
  const comparisons = Object.fromEntries(["1d", "1w", "1m"].map(window => {
    const comparison = object(comparisonRaw[window]);
    return [window, { expected_rate_delta_bp: number(comparison.expected_rate_delta_bp) }];
  }));
  return {
    meeting_date: meetingDate,
    expected_rate_pct: number(raw.expected_rate_pct),
    expected_change_bp: number(raw.expected_change_bp),
    cut_probability: number(raw.cut_probability),
    hold_probability: number(raw.hold_probability),
    hike_probability: number(raw.hike_probability),
    prob_below_current_target: number(raw.prob_below_current_target),
    prob_at_current_target: number(raw.prob_at_current_target),
    prob_above_current_target: number(raw.prob_above_current_target),
    comparisons,
    bins,
  };
}

function meetings(value: unknown): FedWatchMeeting[] {
  return Array.isArray(value)
    ? value.map(meeting).filter((item): item is FedWatchMeeting => item !== null)
    : [];
}

function targetRange(value: unknown): WorkbenchFedWatchSnapshot["current_target_range"] {
  const raw = object(value);
  if (!Object.keys(raw).length) return null;
  return {
    lower: number(raw.lower ?? raw.target_low),
    upper: number(raw.upper ?? raw.target_high),
    midpoint: number(raw.midpoint ?? raw.current_target_midpoint),
    effective_at: text(raw.effective_at),
    published_at: text(raw.published_at),
  };
}

function snapshot(value: unknown): WorkbenchFedWatchSnapshot {
  const raw = object(value);
  return {
    snapshot_id: text(raw.snapshot_id),
    result_as_of: text(raw.as_of),
    source_as_of: text(raw.source_as_of),
    as_of: text(raw.as_of),
    status: text(raw.status),
    meetings: meetings(raw.meetings),
    current_target_range: targetRange(raw.official_policy ?? raw.current_target_range),
  };
}

export function normalizeMacroFedWatchLatest(value: unknown): WorkbenchFedWatchLatest {
  const raw = object(value);
  const factor = object(raw.factor);
  const path = object(factor.market_implied_path);
  const listedMeetings = meetings(path.meetings);
  const nextMeeting = meeting(raw.next_meeting) ?? meeting(path.next_meeting) ?? listedMeetings[0] ?? null;
  const yearEnd = meeting(raw.year_end) ?? meeting(path.year_end) ?? null;
  const health = object(raw.source_health);
  const repricing = object(raw.repricing ?? factor.repricing);
  return {
    ...snapshot({
      snapshot_id: raw.snapshot_id,
      as_of: raw.as_of,
      status: raw.status ?? factor.status,
      meetings: listedMeetings,
      official_policy: raw.official_policy ?? factor.official_policy ?? path.current_target_range,
    }),
    result_as_of: text(factor.as_of),
    source_as_of: text(raw.as_of),
    source_health: { status: text(health.status) ?? "missing", reason: text(health.reason) },
    next_meeting: nextMeeting,
    year_end: yearEnd,
    meetings: listedMeetings,
    current_target_range: targetRange(raw.official_policy ?? factor.official_policy ?? path.current_target_range),
    repricing: Object.keys(repricing).length
      ? { direction: text(repricing.direction), strength: text(repricing.strength) }
      : null,
  };
}

export function normalizeMacroFedWatchHistory(value: unknown): WorkbenchFedWatchSnapshot[] {
  const raw = object(value);
  const rows = Array.isArray(raw.items) ? raw.items : Array.isArray(value) ? value : [];
  return rows.map(snapshot).filter(row => row.meetings.length > 0 || row.as_of !== null);
}

export function fetchMacroFedWatchLatest(signal?: AbortSignal) {
  return fetchJson<FedWatchView>("/api/market/fedwatch/latest", { signal });
}

export function fetchMacroFedWatchHistory(limit = 30, signal?: AbortSignal) {
  return fetchJson<unknown>(`/api/market/fedwatch/history?limit=${limit}`, { signal });
}

/** Read the result visible at the saved evaluation time, then verify the returned archive row. */
export async function fetchSavedFedWatch(snapshotId: string, resultAsOf: string, signal?: AbortSignal) {
  const params = new URLSearchParams({ limit: "30", as_of: resultAsOf });
  const raw = await fetchJson<unknown>(`/api/market/fedwatch/history?${params}`, { signal });
  const matches = normalizeMacroFedWatchHistory(raw).filter(row => row.snapshot_id === snapshotId && sameResearchInstant(row.result_as_of, resultAsOf));
  return matches.length === 1 ? matches[0] : null;
}

export async function fetchMacroHistory(signal?: AbortSignal): Promise<MarketMonitorHistoryResponse> {
  return fetchMarketMonitorHistory("1M", 30, { signal });
}

export async function fetchMarketMacroLatest(signal?: AbortSignal): Promise<MacroLatestResponse> {
  return normalizeMacroLatest(await fetchJson<unknown>("/api/market/macro/latest", { signal }));
}

export async function fetchMarketLiquidityLatest(signal?: AbortSignal): Promise<LiquidityReadModel> {
  return normalizeLiquidityReadModel(await fetchJson<unknown>("/api/market/macro/liquidity/latest", { signal }));
}
