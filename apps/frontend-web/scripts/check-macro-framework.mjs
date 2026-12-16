import assert from "node:assert/strict";
import fs from "node:fs";
import { QueryClient } from "@tanstack/react-query";
import { deferred, hookRunner, tick, loader } from "./strategy-test-harness.mjs";

// These fixtures mirror the persisted macro/fedwatch read-model keys. Values
// are synthetic test inputs and never represent live market observations.
const macroFixture = {
  header: {
    asset: "XAUUSD",
    trade_date: "2026-10-30",
    analysis_cutoff: "2026-10-30T12:02:00Z",
    schema_version: "macro_result.v1",
    rule_version: "macro-rules.test",
    status: "ready",
    quality_status: "pass",
    quality_reason: null,
    input_known_at: "2026-10-30T11:55:00Z",
    computed_at: "2026-10-30T12:02:00Z",
    persisted_at: "2026-10-30T12:03:00Z",
    input_set_hash: "input-hash",
    input_identity_status: "proven",
    publishable: false,
  },
  indicators: {
    REAL10Y: { symbol: "REAL10Y", date: "2026-10-29", value: 2.63, daily_change: -0.04, weekly_change: null, monthly_change: null, unit: "%", label: "10Y TIPS real yield", direction_note: "", derivation_version: null, components: [] },
    REAL_10Y: { symbol: "REAL_10Y", date: "2026-10-29", value: 2.61, daily_change: -0.03, weekly_change: null, monthly_change: null, unit: "%", label: "legacy estimated real yield", direction_note: "", derivation_version: "real10y_components.v1", components: [{ source_symbol: "US10Y", date: "2026-10-29", value: 4.98 }, { source_symbol: "T10YIE", date: "2026-10-29", value: 2.37 }] },
    YIELD_SPREAD_10Y_2Y: { symbol: "YIELD_SPREAD_10Y_2Y", date: "2026-10-29", value: 0.37, daily_change: null, weekly_change: null, monthly_change: null, unit: "%", label: "10Y-2Y spread", direction_note: "", components: [] },
  },
  inflation: {
    schema_version: "inflation_momentum.v4",
    as_of: "2026-10-29T20:30:00Z",
    inflation_type: "official_series",
    series: { core_pce: { series_key: "core_pce", status: "available", reason: null, symbol: "PCEPILFE", observation_date: "2026-09-01", level: 3.1, adjustment: "SA", mom_pct: 0.3, yoy_pct: 3.1, yoy_basis: "year_over_year", saar_3m_pct: null, saar_6m_pct: null, previous_saar_3m_pct: null, momentum: null, formula: null } },
    assessments: { surprise: { status: "unavailable", reason: "no_consensus" } },
    limitations: ["没有同窗共识，不计算预期差"],
  },
  growth: {
    as_of: "2026-10-29",
    status: "partial",
    unavailable_symbols: ["ECI"],
    warnings: ["工资数据未提供"],
    metrics: { GDP_NOW: { symbol: "GDP_NOW", label: "GDPNow", status: "available", reason: null, value: 3.4, unit: "% q/q saar", observation_date: "2026-10-29", reference_period: "2026Q3", previous_reference_period: null, previous_value: null, change: null, release_date: "2026-10-29", release_time: "20:30", release_time_precision: "minute", source_key: "bea", collector_status: "ok", source_staleness: null, expected_freshness: null, expected_release_date: null, expected_release_time: null, expected_release_timezone: null, actual_latest_date: "2026-10-29", official_latest_date: "2026-10-29", source: "BEA", source_url: null, source_retrieved_at: "2026-10-29T21:00:00Z" } },
  },
  conclusion: null,
  inputs: [],
  compatibility: {},
  aliases: [],
  as_of: "2026-10-30T12:02:00Z",
  trade_date: "2026-10-30",
  run_id: "run-macro-fixture",
  snapshot_id: "snapshot-macro-fixture",
  source: "registered_macro_feature_snapshot",
  status: "ready",
  result_id: "result-macro-fixture",
  data_version: { schema_version: "macro_result.v1", rule_version: "macro-rules.test", input_set_hash: "input-hash", content_hash: "content-hash" },
  quality_status: "pass",
  input_identity_status: "proven",
  publication_status: "not_published",
  facts_status: "available",
  research_status: "historical",
  source_refs: [],
};

const macroAdapter = loader({ "@/adapters/apiClient": { fetchJson() { throw new Error("network forbidden"); } }, "@/adapters/marketMonitor": { fetchMarketMonitorHistory() { throw new Error("network forbidden"); } } })("@/adapters/macroDetail");
const normalized = macroAdapter.normalizeMacroLatest(macroFixture);
assert.equal(macroAdapter.macroPublicationSourceLabel("registered_macro_feature_snapshot"), "市场宏观观察");
assert.equal(macroAdapter.macroPublicationSourceLabel("registered_research_snapshot"), "已登记研究结果");
assert.equal(macroAdapter.macroPublicationSourceLabel("unregistered_research_candidate"), null);
assert.equal(normalized.indicators.REAL10Y.value, 2.63);
assert.equal(normalized.indicators.REAL_10Y.derivation_version, "real10y_components.v1");
assert.equal(normalized.data_version.content_hash, "content-hash");
assert.equal(normalized.inflation.series.core_pce.yoy_pct, 3.1);
assert.equal(normalized.growth.metrics.GDP_NOW.reference_period, "2026Q3");

const liquidityFixture = {
  schema_version: "liquidity_read_model.v1",
  view_version: "liquidity_view.v1",
  view_kind: "background_liquidity_observation",
  result_id: "result-liquidity-fixture",
  macro_result_id: "result-liquidity-fixture",
  status: "partial",
  channel: "research",
  research_first: true,
  trade_date: "2026-10-30",
  quality: { status: "partial", gaps: ["result_quality_unknown"], reason: "result_quality_unknown" },
  groups: {
    funding: {
      key: "funding",
      label: "资金价格与走廊",
      status: "partial",
      metrics: [{
        symbol: "SOFR", date: "2026-10-29", value: "4.830000000000", daily_change: null,
        weekly_change: "0.020000000000", monthly_change: null, unit: "%", label: "SOFR",
        direction_note: "", derivation_version: null, previous_date: null, previous_value: null,
        weekly_anchor_date: "2026-10-22", weekly_anchor_value: "4.810000000000",
        monthly_anchor_date: null, monthly_anchor_value: null, components: [],
        comparison: { previous: { date: null, value: null }, weekly: { date: "2026-10-22", value: "4.810000000000" }, monthly: { date: null, value: null } },
        status: "partial", quality: { status: "partial", gaps: ["input_identity_unproven"], reason: "input_identity_unproven" },
        source_refs: [], interpretation: { status: "unknown", reason: "liquidity_observation_only" },
      }],
    },
  },
  source_refs: [],
  interpretation: { status: "unknown", reason: "framework_observation_only_no_direction_or_strategy_permission" },
};
const liquidity = macroAdapter.normalizeLiquidityReadModel(liquidityFixture);
assert.equal(liquidity.status, "partial");
assert.equal(liquidity.groups.funding.metrics[0].value, 4.83);
assert.equal(liquidity.groups.funding.metrics[0].comparison.weekly.value, 4.81);
assert.equal(liquidity.interpretation.status, "unknown");
const macroDetailSource = fs.readFileSync(new URL("../src/adapters/macroDetail.ts", import.meta.url), "utf8");
assert.match(macroDetailSource, /\/api\/market\/macro\/latest/);
assert.match(macroDetailSource, /\/api\/market\/macro\/liquidity\/latest/);

const flatMacroFixture = {
  asset: "XAUUSD",
  result_status: "partial",
  analysis_cutoff: "2026-10-30T12:02:00Z",
  computed_at: "2026-10-30T12:02:00Z",
  quality_status: "pass",
  input_identity_status: "proven",
  result_id: "result-flat-fixture",
  data_version: macroFixture.data_version,
  indicators: macroFixture.indicators,
  inflation: {
    ...macroFixture.inflation,
    assessments: undefined,
    surprise: { status: "unavailable", reason: "no_consensus" },
    ppi_pce_mapping: { status: "unavailable", reason: "not_available" },
  },
  growth: macroFixture.growth,
  employment: { status: "unavailable", value: null },
  official_etf: { status: "not_collected" },
  cot_reports: { futures_only: { status: "partial", net: 0 } },
  source_refs: [{ source: "fred", symbol: "DGS10" }],
};
const flatNormalized = macroAdapter.normalizeMacroLatest(flatMacroFixture);
assert.equal(flatNormalized.header.asset, "XAUUSD");
assert.equal(flatNormalized.header.status, "partial");
assert.equal(flatNormalized.header.analysis_cutoff, "2026-10-30T12:02:00Z");
assert.equal(flatNormalized.header.quality_status, "pass");
assert.equal(flatNormalized.header.input_identity_status, "proven");
assert.equal(flatNormalized.result_id, "result-flat-fixture");
assert.equal(flatNormalized.compatibility.employment.status, "unavailable");
assert.equal(flatNormalized.inflation.assessments.surprise.status, "unavailable");

const marketMonitorSource = fs.readFileSync(new URL("../src/adapters/marketMonitor.ts", import.meta.url), "utf8");
assert.match(marketMonitorSource, /"\/api\/market\/monitor"/);
assert.doesNotMatch(marketMonitorSource, /\/api\/market\/macro\/latest/);
assert.doesNotMatch(marketMonitorSource, /\/api\/macro\/latest/);

const monitorAdapter = loader({ "@/adapters/apiClient": { fetchJson() { throw new Error("network forbidden"); } } })("@/adapters/marketMonitor");
const history = monitorAdapter.normalizeMarketMonitorHistory({
  generated_at: "2026-10-30T12:03:00Z",
  timeframe: "1M",
  source_timeframe: "1d",
  series: [{ date: "2026-10-29", US10Y: 4.98, REAL_10Y: 2.63, DXY: null }],
  available_points: 1,
  available_fields: ["US10Y", "REAL_10Y", "DXY"],
  field_coverage: { US10Y: 1, REAL_10Y: 1, DXY: 0 },
  series_metadata: { REAL_10Y: { field: "REAL_10Y", unit: "%", native_frequency: "daily", valid_points: 1, observed_points: 1, actual_start: "2026-10-29", actual_end: "2026-10-29", line_eligible: false, expected_calendar_known: false, gap_reason: "calendar_unavailable", observations: [{ date: "2026-10-29", value: 2.63, qualified: true, quality_status: "accepted", reason: null, unit: "%", frequency: "daily", source: "fred", symbol: "DFII10" }] } },
  degraded: true,
  message: "synthetic fixture",
});
assert.equal(history.series[0].REAL_10Y, 2.63);
assert.equal(history.series_metadata.REAL_10Y.observations[0].symbol, "DFII10");

function source(data = null, isLoading = false, error = null) { return { data, isLoading, error }; }
const queues = { history: deferred(), macro: deferred(), liquidity: deferred(), latest: deferred(), archive: deferred() };
const calls = { history: 0, macro: 0, liquidity: 0, latest: 0, archive: 0 };
const signals = [];
const browser = {
  window: { setInterval() { return 1; }, clearInterval() {}, addEventListener() {}, removeEventListener() {} },
  document: { visibilityState: "hidden", addEventListener() {}, removeEventListener() {} },
};
const macroQueryClient = new QueryClient();
const hook = hookRunner("@/hooks/useMacroDetailEvidence", "useMacroDetailEvidence", {
  "@/adapters/macroDetail": {
    fetchMacroHistory(signal) { calls.history += 1; signals.push(signal); return queues.history.promise; },
    fetchMarketMacroLatest(signal) { calls.macro += 1; signals.push(signal); return queues.macro.promise; },
    fetchMarketLiquidityLatest(signal) { calls.liquidity += 1; signals.push(signal); return queues.liquidity.promise; },
    fetchMacroFedWatchLatest(signal) { calls.latest += 1; signals.push(signal); return queues.latest.promise; },
    fetchMacroFedWatchHistory(_limit, signal) { calls.archive += 1; signals.push(signal); return queues.archive.promise; },
  },
}, browser, macroQueryClient);
let state = hook.render(true);
hook.flush();
assert.deepEqual(calls, { history: 1, macro: 1, liquidity: 1, latest: 1, archive: 1 });
queues.macro.resolve(normalized);
queues.history.resolve(history);
queues.liquidity.resolve(liquidity);
queues.latest.resolve({ snapshot_id: "fed-fixture", as_of: "2026-10-30T12:00:00Z", source_health: { status: "fresh" }, status: "available", meetings: [], current_target_range: null, next_meeting: null, year_end: null, repricing: null });
queues.archive.resolve([]);
await tick();
hook.flush();
state = hook.render();
assert.equal(state.macro.data.snapshot_id, "snapshot-macro-fixture");
assert.equal(state.macro.data.indicators.REAL10Y.value, 2.63);
assert.equal(state.liquidity.data.groups.funding.metrics[0].value, 4.83);
hook.unmount();
macroQueryClient.clear();

const pageSource = fs.readFileSync(new URL("../src/pages/RatesDollarPage.tsx", import.meta.url), "utf8");
for (const label of ["收益率与实际利率", "通胀", "增长与就业", "流动性背景观察", "FedWatch", "REAL10Y", "REAL_10Y", "质量检查通过", "宏观观察", "北京时间", "市场数据 ·"]) assert.match(pageSource, new RegExp(label));
assert.match(pageSource, /<dt>输入状态<\/dt>/);
assert.match(pageSource, /<dt>发布状态<\/dt>/);
assert.doesNotMatch(pageSource, /<dt>schema_version<\/dt>/);
assert.match(pageSource, /时间待核验/);
assert.match(pageSource, /label=\{macroIndicatorLabel\(key, metric\)\}/, "缺失指标仍使用固定业务标签，不显示空标题");
for (const label of ["2年名义收益率", "2Y−3M 期限利差", "10Y−2Y 期限利差"]) assert.match(pageSource, new RegExp(label));
assert.match(pageSource, /<MacroIdentityStrip macro=\{macro\} evidence=\{evidence\} archived=\{savedSource\}/);
// A curve can use a common start and end only. A discrepant tenor stays in the
// table as a gap, including when its backend has an unrelated saved change.
const product = loader({ "@/adapters/apiClient": {}, "@/adapters/marketMonitor": {} });
const { comparison, reading, base } = product("@/components/rates/ratesModel");
const point = {
  symbol: "US10Y", date: "2026-10-29", value: 4.8, unit: "%", status: "available",
  daily_change: 0, previous_date: "2026-10-28", previous_value: 4.8,
  weekly_change: -0.15, weekly_anchor_date: "2026-10-21", weekly_anchor_value: 4.95,
};
const sample = { US10Y: point, US05Y: { ...point, date: "2026-10-28" }, US02Y: { ...point, previous_date: "2026-10-27" } };
const day = comparison(sample, "day");
assert.equal(day.rows.find(t => t.key === "US10Y").bp, 0);
assert.equal(day.rows.find(t => t.key === "US05Y").current, null, "异日期限不连线");
assert.equal(day.rows.find(t => t.key === "US02Y").previous, null, "基准日不同的端点不参与同窗比较");
assert.equal(comparison(sample, "week").rows.find(t => t.key === "US10Y").bp, -15);
assert.equal(comparison(sample, "month").start, null);
assert.equal(reading({ ...point, status: "rejected" }), null);
assert.equal(base({ ...point, previous_value: null }, "day"), null);

const { rateSections } = product("@/components/rates/RatesTermStructure");
assert.deepEqual(Array.from(rateSections, s => s.key), ["curve","turning","real","transmission","policy","inflation","liquidity","quantity"]);
const { ratesSection } = product("@/pages/RatesDollarPage");
assert.equal(ratesSection("linkage"), "curve");
assert.equal(ratesSection("research"), "research");

const meetings = [{ meeting_date: "2026-12-09", expected_rate_pct: 3.76, bins: [] }];
const original = { snapshot_id:"prior", as_of:"2026-10-20T09:00:00Z", result_as_of:"2026-10-20T09:02:00Z", meetings };
const future = { snapshot_id:"future", as_of:"2026-10-21T09:00:00Z", meetings };
const policyModule = hookRunner("@/components/rates/RatesMacroSections", "PolicyPricing", { "@/adapters/apiClient": {} });
const policy = policyModule.render({ fedwatch:{data:future,history:{data:[future, original]}}, ms:sample, macroAsOf:future.as_of, availableAt:future.as_of,
  snapshots:[future,original], current:original, onSelect(){} });
const nodes = n => !n || typeof n !== "object" ? [] : Array.isArray(n) ? n.flatMap(nodes) : [n, ...nodes(n.props?.children)];
const policyNodes = nodes(policy);
const historyChart = policyNodes.find(n=>n.props?.label === "同会议历史定价");
assert.equal(historyChart.props.names.length,1);
assert.match(historyChart.props.names[0], /2026-10-20/);
assert.equal(policyNodes.find(n => n.props?.label === "FedWatch 时点与政策").props.items[3].value, "—");
const distributionLink = new URL(policyNodes.find(n => n.props?.to?.startsWith('/market-monitor?policy_at=')).props.to, 'http://localhost');
assert.equal(distributionLink.searchParams.get('policy_at'), 'prior');
assert.equal(distributionLink.searchParams.get('policy_result_at'), original.result_as_of);
assert.equal(distributionLink.searchParams.get('meeting'), meetings[0].meeting_date);
assert.equal(distributionLink.hash, '#market-policy');
policyModule.unmount();
console.log("Macro framework PASS: identity, independent data source failures, eight routed sections, two-date curves, saved zeros and chronological policy replay. Synthetic fixtures only.");
