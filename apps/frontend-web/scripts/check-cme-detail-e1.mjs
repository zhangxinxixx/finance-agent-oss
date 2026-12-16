import assert from "node:assert/strict";
import { QueryClient } from "@tanstack/react-query";
import { readFileSync } from "node:fs";
import { loader, React, renderToStaticMarkup, deferred, tick, hookRunner } from "./strategy-test-harness.mjs";

const page = readFileSync(new URL("../src/pages/CMEOptionsPage.tsx", import.meta.url), "utf8");
const evidence = readFileSync(new URL("../src/components/cme-options/CMEOptionsEvidenceCharts.tsx", import.meta.url), "utf8");
const snapshotHook = readFileSync(new URL("../src/hooks/useCMEOptions.ts", import.meta.url), "utf8");
const decisionHook = readFileSync(new URL("../src/hooks/useCMEOptionsDecision.ts", import.meta.url), "utf8");

assert.match(page, /workbench-cme-detail\.css/, "CME 页面应加载局部 E1 样式");
assert.match(page, /isError && !snapshot/, "同日期快照刷新失败应保留旧快照页面");
assert.match(page, /decisionState\.isRefreshing \|\| isRefreshing/, "决策和快照刷新状态应合并传入工作区");
assert.match(page, /CME_V338_CHAIN_TABS/, "v3.3.8 专业 tabs 必须保留");
for (const source of [snapshotHook, decisionHook]) {
  assert.match(source, /@tanstack\/react-query/, "CME 数据 hook 应接入共享 TanStack Query");
  assert.match(source, /isRefreshing/, "CME 数据 hook 应暴露局部刷新状态");
  assert.match(source, /date \?\? "__latest__"/, "CME 数据 hook 应按交易日身份隔离缓存键");
}
for (const label of ["OI 分布", "双侧 ΔOI", "GEX 曲线", "关键结构位", "gc_futures", "xauusd_spot", "nearby_large_oi_levels", "oi_change_rankings", "gamma_profile"]) {
  assert.match(evidence, new RegExp(label.replace(/[.*+?^${}()|[\\]\\]/g, "\\$&")), `E1 图表应包含 ${label}`);
}
assert.match(evidence, /pairedFiniteSegments\(prices, values\)/, "GEX 应按原始下标分段，长度不一致或缺口不得连接虚假曲线");
assert.match(evidence, /level\.band\.lower.*level\.band\.upper/, "关键位区间应保留后端上下界");

function decisionFixture(date = "2026-10-13") {
  return {
    schema_version: "cme_options_decision.v1",
    status: "available",
    meta: { current_trade_date: date, previous_trade_date: "2026-10-10", product: "GC", lookback_days: 1, comparison_status: "available" },
    executive_summary: { oi_delta: 120, gamma_regime: "negative_gamma", roll_status: "available", intraday_status: "partial" },
    price_context: {
      report_p0: 4000, report_p0_source: "CME settlement", report_p0_timestamp: `${date}T22:00:00Z`,
      live_p0: 3992, live_p0_source: "XAUUSD quote", live_p0_timestamp: `${date}T23:00:00Z`,
      live_price_status: "fresh", live_price_freshness_seconds: 30, live_price_coverage_status: "complete",
      live_coordinate_space: "xauusd_spot", basis_status: "validated", basis_reason: "后端提供明确基差字段",
      gc_equivalent_p0: null, live_price_unavailable_reason: null, structure_coordinate_space: "gc_futures",
      model_f: {}, price_anchor_rule: "report_settlement",
    },
    oi_summary: { comparison_status: "available", total: { current: 1000, previous: 880, delta: 120, pct_change: 13.6 }, call: { current: 600, previous: 560, delta: 40, pct_change: 7.1 }, put: { current: 400, previous: 320, delta: 80, pct_change: 25 } },
    oi_by_expiry: [],
    large_oi_levels: [
      { expiry: "OCT26", strike: 3990, call_oi: 180, put_oi: 120, total_oi: 300, total_oi_change: null, volume: null, distance_pct: null, dominant_side: "CALL" },
    ],
    nearby_large_oi_levels: [],
    oi_change_rankings: {
      comparison_status: "available",
      largest_increases: [{ expiry: "OCT26", strike: 4000, option_type: "CALL", current_oi: 220, previous_oi: 160, delta: 60, volume: null, block: null, pnt: null }],
      largest_decreases: [{ expiry: "OCT26", strike: 3950, option_type: "PUT", current_oi: 50, previous_oi: 90, delta: -40, volume: null, block: null, pnt: null }],
    },
    pnt_summary: { status: "partial", totals: { call: null, put: null, total: null }, pnt_totals: { call: null, put: null, total: null }, block_totals: { call: null, put: null, total: null }, block_coverage_status: "unavailable", warnings: [], top_activity: [] },
    gamma_summary: { regime: "negative_gamma", net_gex: -120, gamma_zero: 3980, method: "backend", flip_band: null, live_price: 3992, coordinate_space: "gc_futures" },
    gamma_profile: { price_grid: [3900, 3980, 4050], net_gex_values: [-180, 0, 140], scope: "aggregate" },
    key_levels: [
      { strike: 3900, band: null, role: "primary_support", strength: 1, trend: null, evidence: ["OI"], invalidation: [], expiry_scope: "aggregate", coordinate_space: "gc_futures", distance_pct: null, structural_role_at_report: "primary_support", current_relation: "below_price", dynamic_role: "primary_support" },
      { strike: null, band: { lower: 4040, upper: 4060, step: 10 }, role: "primary_resistance", strength: 1, trend: null, evidence: ["GEX"], invalidation: [], expiry_scope: "aggregate", coordinate_space: "gc_futures", distance_pct: null, structural_role_at_report: "primary_resistance", current_relation: "above_price", dynamic_role: "primary_resistance" },
      { strike: 3992, band: null, role: "spot_reference", strength: null, trend: null, evidence: [], invalidation: [], expiry_scope: "aggregate", coordinate_space: "xauusd_spot", distance_pct: null, structural_role_at_report: "spot_reference", current_relation: "at_price", dynamic_role: "spot_reference" },
    ],
    roll_summary: { status: "unavailable", reason: "未提供", items: [] },
    intent_summary: { type: "balanced", score: null, confidence: null, wording: null, scores: {}, evidence: [] },
    structure_summary: { state: "range", label: "区间", summary: "后端结构摘要", reference_price: 4000, reference_price_source: "CME settlement", reference_coordinate_space: "gc_futures", gamma_zero: 3980, below_gamma_zero: false, gamma_zero_relation: "above", net_gex: -120, net_gex_change: null, repair_detected: false, trend_launch_watch: false, trend_confirmed: false, execution_scope: null, execution_note: null },
    scenario_paths: [],
    intraday_strategy: { status: "partial", reason: "待确认", risk_notes: [] },
    swing_strategy: { status: "partial", reason: "待确认", risk_notes: [] },
    data_quality: { cme_status: "FINAL", warnings: [] },
    source_refs: [{ name: "CME decision response", trade_date: date, file: "decision.json", snapshot_id: `snapshot-${date}`, source_ref: `cme-${date}`, status: "ok", model_version: "decision-v1" }],
    artifact_refs: [],
  };
}

const load = loader();
const { CMEOptionsEvidenceCharts } = load("@/components/cme-options/CMEOptionsEvidenceCharts");
const renderEvidence = (decision, props = {}) => renderToStaticMarkup(React.createElement(CMEOptionsEvidenceCharts, { decision, ...props }));

const completeHtml = renderEvidence(decisionFixture());
for (const label of ["OI 分布", "双侧 ΔOI", "GEX 曲线", "关键结构位", "GC 期货报告锚点", "XAUUSD 现货观测", "交易日 2026-10-13", "来源", "CME decision response"]) {
  assert.match(completeHtml, new RegExp(label.replace(/[.*+?^${}()|[\\]\\]/g, "\\$&")), `SSR 应显示 ${label}`);
}
assert.match(completeHtml, /4,040\.0–4,060\.0/, "GC 区间应展示上下界");
assert.doesNotMatch(completeHtml, /NaN|Infinity|undefined/, "完整数据图表不得输出无效数字");
assert.doesNotMatch(completeHtml, /spot_reference：3,992/, "XAUUSD 价位不得混入 GC 关键位图轴");

const missingComparison = decisionFixture();
missingComparison.oi_change_rankings = { comparison_status: "unavailable", largest_increases: [], largest_decreases: [] };
const emptyHtml = renderEvidence(missingComparison);
assert.match(emptyHtml, /缺少可核验的前后交易日比较/);
const mismatch = decisionFixture();
mismatch.gamma_profile.net_gex_values = [-180, 0];
assert.match(renderEvidence(mismatch), /GEX 价格网格与数值对不上/);
const refreshHtml = renderEvidence(decisionFixture(), { isRefreshing: true });
assert.match(refreshHtml, /正在刷新 CME 决策结果/);
assert.match(refreshHtml, /图表仍显示上次结果/);
const refreshErrorHtml = renderEvidence(decisionFixture(), { error: new Error("网络暂不可用") });
assert.match(refreshErrorHtml, /CME 决策刷新失败/);
assert.match(refreshErrorHtml, /网络暂不可用/);

function apiSnapshot(date, marker, source = "api") {
  return { date, marker, source, error_reason: source === "unavailable" ? "隔离读取失败" : null };
}

async function verifySnapshotHook() {
  const client = new QueryClient();
  const requests = [];
  const runner = hookRunner("@/hooks/useCMEOptions", "useCMEOptions", {
    "@/adapters/cmeOptions": {
      fetchCMEOptionsData(date, includeObservations, init) {
        const request = deferred();
        requests.push({ ...request, date, includeObservations, signal: init?.signal });
        return request.promise;
      },
    },
  }, {}, client);
  const select = (date, enabled = true) => {
    runner.render(date, enabled);
    runner.flush();
    return runner.render(date, enabled);
  };

  let state = select("2026-10-13", false);
  assert.equal(state.data, null);
  assert.equal(state.isLoading, false);
  assert.equal(requests.length, 0, "disabled snapshot hook must not fetch");

  state = select("2026-10-13", true);
  assert.equal(requests.length, 1);
  assert.equal(requests[0].includeObservations, true);
  assert.ok(requests[0].signal, "snapshot hook must forward AbortSignal");
  requests[0].resolve(apiSnapshot("2026-10-13", "first"));
  await tick();
  state = select("2026-10-13", true);
  const first = state.data;
  assert.equal(first.marker, "first");

  state.refetch();
  state = select("2026-10-13", true);
  assert.equal(requests.length, 2);
  assert.equal(state.isRefreshing, true);
  assert.equal(state.data, first, "同日期刷新期间应继续展示旧快照");
  requests[1].resolve(apiSnapshot("2026-10-13", "failed", "unavailable"));
  await tick();
  state = select("2026-10-13", true);
  assert.equal(state.data, first, "不可用刷新响应不得覆盖旧快照");
  assert.equal(state.isRefreshing, false);
  assert.equal(state.isError, true);

  state.refetch();
  state = select("2026-10-13", true);
  assert.equal(requests.length, 3);
  assert.equal(state.isRefreshing, true);
  state.refetch();
  state = select("2026-10-13", true);
  assert.equal(requests.length, 4);
  assert.equal(requests[2].signal.aborted, true, "重复刷新应中止前一次未完成快照请求");
  requests[3].resolve(apiSnapshot("2026-10-13", "recovered"));
  await tick();
  state = select("2026-10-13", true);
  assert.equal(state.data.marker, "recovered");
  assert.equal(state.isError, false);

  state = select("2026-10-14", true);
  assert.equal(requests.length, 5);
  assert.equal(state.data, null, "切换日期期间不得展示上一个日期结果");
  assert.equal(state.isLoading, true);
  requests[4].resolve(apiSnapshot("2026-10-14", "missing", "unavailable"));
  await tick();
  state = select("2026-10-14", true);
  assert.equal(state.data.source, "unavailable");

  // Returning to fresh valid date reuses cached snapshot without re-fetching.
  state = select("2026-10-13", true);
  assert.equal(state.data.marker, "recovered");
  assert.equal(requests.length, 5, "新鲜期内切回有效日期应复用缓存快照");

  // Returning to an unavailable date retries immediately (staleTime = 0).
  state = select("2026-10-14", true);
  assert.equal(requests.length, 6, "不可用快照不得作为新鲜缓存复用");
  requests[5].resolve(apiSnapshot("2026-10-14", "new-date"));
  await tick();
  state = select("2026-10-14", true);
  assert.equal(state.data.marker, "new-date");
  runner.unmount();
  client.clear();
}

async function verifyDecisionHook() {
  const client = new QueryClient();
  const requests = [];
  const runner = hookRunner("@/hooks/useCMEOptionsDecision", "useCMEOptionsDecision", {
    "@/adapters/cmeOptions": {
      fetchCMEOptionsDecision(date, init) {
        const request = deferred();
        requests.push({ ...request, date, signal: init?.signal });
        return request.promise;
      },
    },
  }, {}, client);
  const select = (date, enabled = true) => {
    runner.render(date, enabled);
    runner.flush();
    return runner.render(date, enabled);
  };

  let state = select("2026-10-13", false);
  assert.equal(state.data, null);
  assert.equal(requests.length, 0, "disabled decision hook must not fetch");

  state = select("2026-10-13", true);
  assert.equal(requests.length, 1);
  assert.ok(requests[0].signal, "decision hook must forward AbortSignal");
  requests[0].resolve({ ...decisionFixture("2026-10-13"), marker: "first" });
  await tick();
  state = select("2026-10-13", true);
  const first = state.data;
  state.refetch();
  state = select("2026-10-13", true);
  assert.equal(state.isRefreshing, true);
  assert.equal(state.data, first, "决策同日期刷新期间应保留旧结果");
  requests[1].reject(new Error("决策读取失败"));
  await tick();
  state = select("2026-10-13", true);
  assert.equal(state.data, first);
  assert.equal(state.isError, true);
  state.refetch();
  state = select("2026-10-13", true);
  requests[2].resolve({ ...decisionFixture("2026-10-13"), marker: "recovered" });
  await tick();
  state = select("2026-10-13", true);
  assert.equal(state.data.marker, "recovered");
  assert.equal(state.isError, false);

  state = select("2026-10-14", true);
  assert.equal(requests.length, 4);
  assert.equal(state.data, null, "切换日期期间不得保留上一个日期的决策结果");
  assert.equal(state.isLoading, true);
  requests[3].resolve({ ...decisionFixture("2026-10-14"), marker: "next-day" });
  await tick();
  state = select("2026-10-14", true);
  assert.equal(state.data.marker, "next-day");

  state = select("2026-10-13", true);
  assert.equal(state.data.marker, "recovered");
  assert.equal(requests.length, 4, "新鲜期内切回已缓存决策日期应复用缓存");
  runner.unmount();
  client.clear();
}

async function verifyAdapterAbortForwarding() {
  class ApiError extends Error { constructor(message, data) { super(message); Object.assign(this, data); } }
  const controller = new AbortController();
  controller.abort("cancelled-by-query");
  const abortError = new ApiError("请求已取消", { url: "/api/options/snapshot" });
  const cmeAdapter = loader({
    "@/adapters/apiClient": {
      ApiError,
      fetchJson: async (_url, init) => {
        assert.equal(init?.signal, controller.signal);
        throw abortError;
      },
    },
  })("@/adapters/cmeOptions");
  await assert.rejects(
    cmeAdapter.fetchCMEOptionsData("2026-10-13", true, { signal: controller.signal }),
    (err) => err === abortError,
    "已中止的快照请求必须原样抛出，不得伪装成 unavailable 快照",
  );
  await assert.rejects(
    cmeAdapter.fetchCMEOptionsDecision("2026-10-13", { signal: controller.signal }),
    (err) => err === abortError,
    "已中止的决策请求必须原样抛出，不得转换为连接错误",
  );
}

async function verifyChainQuery() {
  const client = new QueryClient();
  const requests = [];
  const runner = hookRunner("@/hooks/useCMEOptionsChain", "useCMEOptionsChain", {
    "@/adapters/cmeOptions": {
      fetchCMEOptionsChain(params, { signal }) {
        const request = deferred();
        requests.push({ ...request, params, signal });
        return request.promise;
      },
    },
  }, {}, client);
  const params = { date: "2026-10-13", expiry: "DEC26", page: 1 };
  const select = (filters, enabled = true) => {
    runner.render(filters, enabled);
    runner.flush();
    return runner.render(filters, enabled);
  };
  assert.equal(select(params, false).chainData, null);
  assert.equal(requests.length, 0);
  assert.equal(select(params).chainLoading, true);
  const rows = { items: [{ strike: 4000 }] };
  requests[0].resolve(rows);
  await tick();
  assert.equal(select(params).chainData, rows);

  assert.equal(select({ ...params, page: 2 }).chainData, null);
  const observation = { ...params, includeObservationFallback: true };
  assert.equal(select(observation).chainData, null);
  assert.equal(requests[1].signal.aborted, true);
  requests[1].resolve({ items: [{ strike: 4100 }] });
  requests[2].reject(new Error("observation unavailable"));
  await tick();
  const failed = select(observation);
  assert.equal(failed.chainData, null);
  assert.equal(failed.chainLoading, false);
  assert.equal(select({ ...params }).chainData, rows);
  assert.equal(requests.length, 3, "Returning to the fresh research page should reuse its own rows");
  assert.equal(select(params, false).chainData, null);
  runner.unmount();
  client.clear();
}

await verifyChainQuery();
await verifySnapshotHook();
await verifyDecisionHook();
await verifyAdapterAbortForwarding();

async function verifyExpiryScopingAndObservationMode() {
  const uiLoad = loader({
    "@/adapters/apiClient": {
      ApiError: class ApiError extends Error {},
      fetchJson: async () => {
        throw new Error("network forbidden");
      },
    },
  });
  const { resolveCMEActiveExpiryScope, aggregateObservedOpenInterest } = uiLoad("@/components/cme-options/cmeExpiryScope");
  const {
    CMEV338StructureTab,
    CMEV338ContractsTab,
    CMEV338SmileTab,
    CMEV338VolatilityTab,
    CMEV338GexTab,
  } = uiLoad("@/components/cme-options/CMEV338ChainTabs");
  const { IVSkewTable } = uiLoad("@/components/cme-options/CMEOptionsGammaTables");

  const seventeenExpiries = [
    "DEC26", "JAN27", "FEB27", "MAR27", "APR27", "MAY27", "JUN27", "JUL27",
    "AUG27", "SEP27", "OCT27", "NOV27", "DEC27", "FEB28", "APR28", "JUN28", "DEC28",
  ];
  const oiWeights = {
    DEC26: { put: 12000, call: 18000 },
    JAN27: { put: 3000, call: 4000 },
    FEB27: { put: 14000, call: 16000 },
    APR27: { put: 1500, call: 2000 },
  };
  const observedRows = seventeenExpiries.flatMap((expiry) => {
    const w = oiWeights[expiry] ?? { put: 4, call: 6 };
    return [
      { expiry, side: "PUT", contracts: 50, open_interest: w.put },
      { expiry, side: "CALL", contracts: 60, open_interest: w.call },
    ];
  });

  const legacyObservationSnapshot = {
    observation_only: true,
    observed_open_interest: observedRows,
    trade_date: "2026-11-23",
    data_source: { product: "OG", status: "PRELIM", expiries: seventeenExpiries, row_count: 1500 },
    parameters: { f_value: null, r_value: null },
    gex: {
      netgex_aggregate: { net_gex: null, net_gex_direction: null, gamma_zero: { price: null, method: "" } },
      by_expiry: Object.fromEntries(
        seventeenExpiries.map((exp, idx) => [
          exp,
          {
            gex_top: [],
            summary: { forward_price: 4100 + idx * 5, net_gex: -1000000 + idx * 1000, total_gex: 2000000, atm_iv: 0.22 + idx * 0.002, time_to_expiry: (idx + 1) / 12 },
            iv_skew: { atm_iv: 0.22 + idx * 0.002, put_25d_iv: 0.24, call_25d_iv: 0.21, skew_25d: 0.03, put_10d_iv: 0.26, call_10d_iv: 0.20, skew_10d: 0.06 },
          },
        ]),
      ),
    },
    wall_scores: [],
    support_resistance: { resistance: [], support: [] },
    intent: { type: "neutral", confidence: null, score: null, evidence: [] },
    calibration: {},
    source_trace: [],
    has_data: true,
    source: "api",
  };

  // 1. Legacy response fallback: nearest-two (DEC26, JAN27) + >=10% OI (FEB27) = 3 active, 14 hidden
  const legacyScope = resolveCMEActiveExpiryScope(legacyObservationSnapshot, null);
  assert.deepEqual(Array.from(legacyScope.activeExpiries), ["DEC26", "JAN27", "FEB27"]);
  assert.equal(legacyScope.totalCount, 17);
  assert.equal(legacyScope.hiddenCount, 14);
  assert.equal(legacyScope.fromBackend, false);

  // 2. Backend-supplied active_expiries / expiry_selection take precedence
  const backendSnapshot = {
    ...legacyObservationSnapshot,
    active_expiries: ["DEC26", "FEB27", "APR27"],
    expiry_selection: { selected_expiries: ["DEC26", "FEB27", "APR27"], all_expiry_count: 17, hidden_expiry_count: 14, policy: "nearest_two_plus_10pct_oi" },
    active_observed_open_interest: observedRows.filter((r) => ["DEC26", "FEB27", "APR27"].includes(r.expiry)),
  };
  const backendScope = resolveCMEActiveExpiryScope(backendSnapshot, null);
  assert.deepEqual(Array.from(backendScope.activeExpiries), ["DEC26", "FEB27", "APR27"]);
  assert.equal(backendScope.hiddenCount, 14);
  assert.equal(backendScope.fromBackend, true);

  assert.equal(aggregateObservedOpenInterest(observedRows).length, 17);

  // 3. Structure tab in observation mode: 3 active expiries in bar, real KPI OI, no fabricated delta, collapsed 3-row table
  const sharedProps = {
    snapshot: legacyObservationSnapshot,
    decision: null,
    selectedExpiry: undefined,
    onSelectExpiry() {},
    onNavigateTab() {},
  };
  const structureHtml = renderToStaticMarkup(React.createElement(CMEV338StructureTab, sharedProps));
  assert.match(structureHtml, /DEC26 \/ JAN27 \/ FEB27 · 公告共 17 个到期月/, "Structure tab must annotate active vs total bulletin expiries");
  assert.match(structureHtml, /主力合并 · 3 个到期月/, "Structure tab switcher must show active expiry count");
  assert.match(structureHtml, /29,000/, "Structure tab Put OI KPI must aggregate active observed OI (12000+3000+14000)");
  assert.match(structureHtml, /38,000/, "Structure tab Call OI KPI must aggregate active observed OI (18000+4000+16000)");
  assert.match(structureHtml, /0\.763/, "Structure tab OI PCR KPI must compute ratio from observed OI");
  assert.match(structureHtml, /预览观测汇总 · ΔOI —/, "Observation KPIs must clearly mark preview aggregation and never fabricate ΔOI");
  assert.match(structureHtml, /展开全部 14 个远月/, "Observed OI table must provide expand toggle for hidden far months");
  assert.doesNotMatch(structureHtml, /DEC28/, "Far illiquid expiry DEC28 must stay hidden by default in Structure tab");

  // 4. Contracts tab in observation mode: aggregates observed OI, KPI shows 3 (not 17), hides 14 far months by default
  const contractsHtml = renderToStaticMarkup(React.createElement(CMEV338ContractsTab, sharedProps));
  assert.match(contractsHtml, /<span>活跃到期月<\/span><strong>3<\/strong>/, "Contracts tab KPI must show active expiry count (3), never 17");
  assert.match(contractsHtml, /共 17 个公告月 · 已隐藏 14 个低流动性远月/, "Contracts tab KPI subtitle must report hidden far months");
  assert.match(contractsHtml, /显示全部 17 个到期月/, "Contracts tab must offer expand toggle for all 17 expiries");
  assert.match(contractsHtml, /2026年12月合约（DEC26）/, "Contracts tab must render active observed months");
  assert.doesNotMatch(contractsHtml, /DEC28/, "Contracts tab must hide DEC28 by default");

  // 5. Smile / Volatility / GEX / IVSkewTable default to active expiries and offer expand toggle
  for (const [name, Component] of [
    ["Smile", CMEV338SmileTab],
    ["Volatility", CMEV338VolatilityTab],
    ["Gex", CMEV338GexTab],
  ]) {
    const html = renderToStaticMarkup(React.createElement(Component, sharedProps));
    assert.match(html, /展开全部远月 \(17\)/, `${name} tab must offer expand toggle for far expiries`);
    assert.doesNotMatch(html, /DEC28/, `${name} tab must hide far expiry DEC28 by default`);
  }
  const skewTableHtml = renderToStaticMarkup(React.createElement(IVSkewTable, { snapshot: legacyObservationSnapshot }));
  assert.match(skewTableHtml, /展开全部 17 个到期月/, "IVSkewTable must offer expand toggle when >3 expiries exist");
  assert.doesNotMatch(skewTableHtml, /DEC28/, "IVSkewTable must hide far expiry DEC28 by default");

  // 6. Adapter preserves new backend fields & serializes include_observation_fallback=true on chain query
  const requestedUrls = [];
  const cmeAdapter = loader({
    "@/adapters/apiClient": {
      ApiError: class ApiError extends Error {},
      fetchJson: async (url) => {
        requestedUrls.push(url);
        if (url.startsWith("/api/options/chain")) {
          return {
            trade_date: "2026-11-23",
            record_kind: "observation",
            anchor_price: null,
            anchor_source: null,
            strike_band: null,
            selected_expiries: ["DEC26", "JAN27", "FEB27"],
            expiry_summaries: [],
            total_chain_oi: 67000,
            window_oi: 67000,
            window_oi_share: 1,
            total_rows: 1,
            page: 1,
            limit: 25,
            items: [{ expiry: "DEC26", strike: 4100, call_oi: 500, put_oi: 400, total_oi: 900 }],
          };
        }
        return backendSnapshot;
      },
    },
  })("@/adapters/cmeOptions");

  const normSnap = await cmeAdapter.fetchCMEOptionsData("2026-11-23");
  assert.deepEqual(Array.from(normSnap.active_expiries), ["DEC26", "FEB27", "APR27"]);
  assert.equal(normSnap.expiry_selection?.all_expiry_count, 17);
  assert.equal(normSnap.expiry_selection?.hidden_expiry_count, 14);
  assert.equal(normSnap.active_observed_open_interest?.length, 6);

  const chainRes = await cmeAdapter.fetchCMEOptionsChain({
    date: "2026-11-23",
    includeObservationFallback: true,
  });
  assert.equal(chainRes.record_kind, "observation");
  assert.match(requestedUrls.at(-1), /include_observation_fallback=true/, "fetchCMEOptionsChain must serialize include_observation_fallback=true");

  const chainTabsSource = readFileSync(new URL("../src/components/cme-options/CMEV338ChainTabs.tsx", import.meta.url), "utf8");
  assert.match(chainTabsSource, /includeObservationFallback:\s*snapshot\.observation_only === true \? true : undefined/, "CMEV338ChainTab must pass includeObservationFallback in observation_only mode");
}

await verifyExpiryScopingAndObservationMode();
console.log("CME detail E1 checks passed: four backend-bound evidence charts, GC/XAUUSD coordinate separation, truthful empty/mismatch states, same-date refresh retention/error/retry, date identity isolation, active expiry scoping, observation OI fallback, and chain observation query; real network calls = 0.");
