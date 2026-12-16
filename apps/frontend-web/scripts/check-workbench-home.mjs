import { QueryClient } from '@tanstack/react-query';
import assert from "node:assert/strict";
import fs from "node:fs";
import { loader, React, renderToStaticMarkup, liveRaw, liveModel, hookRunner, deferred, tick } from "./strategy-test-harness.mjs";

const load = loader({
  "react-router-dom": { Link: ({ to, children, ...props }) => React.createElement("a", { href: to, ...props }, children) },
  "@/adapters/apiClient": { fetchJson() { throw new Error("network forbidden"); } },
});
const { normalizeGoldWorkspace } = load("@/adapters/goldWorkspace");
// Keep the existing source/qualification/failure regressions against the actual
// detailed charts. Homepage layout now has its own compact port checks below.
const { WorkbenchEvidenceCharts } = load("@/components/gold-workspace/WorkbenchEvidenceCharts");
const { WorkbenchLiquidity } = load("@/components/gold-workspace/WorkbenchLiquidity");
function DetailedEvidenceRegression({ data, reviewOnly, evidence, workspaceLoading = false, workspaceError = null }) {
  const source = { data: null, isLoading: false, error: null };
  evidence ??= { history: source, fedwatch: { ...source, history: source }, cme: source, calendar: source, refetch() {} };
  const definitions = [['rates-dollar', '利率曲线与美元'], ['policy-inflation', '通胀增长与政策'], ['liquidity', '流动性与信用'], ['flows', '黄金资金与需求'], ['cme', '期货期权结构'], ['events', '事件与下一验证']];
  return React.createElement('section', {},
    !data ? React.createElement('span', {}, workspaceError ? '工作台读取失败 · 证据独立显示' : workspaceLoading ? '工作台读取中 · 证据独立显示' : '工作台待核验 · 证据独立显示') : null,
    definitions.map(([key, label]) => React.createElement('article', { className: 'workbench-topic-card fa-card', 'data-topic': key, key },
      React.createElement('h2', {}, label),
      key === 'liquidity' ? React.createElement(WorkbenchLiquidity, { source: evidence.liquidity, refetch: evidence.refetch }) : React.createElement(WorkbenchEvidenceCharts, { topicKey: key, data, reviewOnly, evidence, workspaceLoading, workspaceError }),
      key === 'policy-inflation' ? React.createElement(WorkbenchEvidenceCharts, { topicKey: 'energy-risk', data, reviewOnly, evidence, workspaceLoading, workspaceError }) : null)));
}
const { WorkbenchMarketTicker } = load("@/components/gold-workspace/WorkbenchMarketTicker");
const { WorkbenchStrategySummary } = load("@/components/gold-workspace/WorkbenchStrategySummary");
const { cmeDeltaComparisonReady, selectCmeOiChanges, cmeGcReferencePrice, cmeNearbyPriceWindow } = load("@/components/gold-workspace/WorkbenchEvidenceCharts");
const { normalizeCmeStatus } = load("@/adapters/cmeOptions");
const panelSource = fs.readFileSync(new URL("../src/components/gold-workspace/GoldWorkspacePanel.tsx", import.meta.url), "utf8");
assert.match(panelSource, /useWorkbenchEvidence\(!frozen, !workspace\.data && workspace\.loading && !workspace\.error\)/, "only the large archive waits for the initial workspace read, including its failure");
assert.doesNotMatch(panelSource, /useWorkbenchEvidence\(!frozen\s*&&\s*!workspaceStale\)/, "workspace polling must not reread large evidence archives");
assert.match(panelSource, /重新读取工作台/);
assert.match(panelSource, /workspace\.refetch\(\{ force: true \}\)/, "workspace 空态失败应有独立重试，不等待七源 evidence");
const raw = {
  schema_version: "gold_workspace.v1", generated_at: "2026-10-20T12:00:00Z", status: "partial",
  price: { key: "XAUUSD", value: 0, unit: "USD/oz", change: -2, change_unit: "USD/oz", change_window: "1d", status: "stale", observed_at: "2026-10-19T12:00:00Z" },
  factors: [
    { key: "US02Y", label: "两年收益率", value: -0.1, unit: "%", change: -2, change_unit: "bp", change_window: "1d", status: "recent", source: "FRED", observed_at: "2026-10-19T12:00:00Z" },
    { key: "US10Y", label: "十年收益率", value: 4.2, unit: "%", change: 0, change_unit: "bp", change_window: "1d", status: "recent", source: "Treasury", observed_at: "2026-10-20T12:00:00Z" },
    { key: "DXY", label: "美元指数", value: null, unit: "index", change: null, status: "unavailable" },
  ],
  research: { status: "unavailable", topics: [] },
  cme_structure: {
    status: "historical", coordinate: "GC futures", trade_date: "2026-10-16", version_type: "PRELIM", basis_status: "unvalidated",
    source_refs: [{ source: "CME", trade_date: "2026-10-16" }],
    levels: [
      { label: "下区间", coordinate: "GC futures", meaning: "测试结构", lower: 2700, upper: 2750, price: null, role: "primary_support", invalidation: [] },
      { label: "上区间", coordinate: "GC futures", meaning: "测试结构", lower: 2800, upper: 2900, price: 2850, role: "primary_resistance", invalidation: [] },
    ],
  },
};
const data = normalizeGoldWorkspace(raw);
const { GoldHoldingsHistory, holdingsPoints } = load("@/components/gold-workspace/GoldHoldingsHistory");
const { WorkbenchIntegratedJudgment } = load("@/components/gold-workspace/WorkbenchIntegratedJudgment");
const officialHoldings = {
  series_sources: { GLD_HOLDINGS: { source: "spdr_gld", symbol: "GLD_gold_holdings_tonnes", unit: "tonnes" } },
  series: [{ date: "2026-10-19", GLD_HOLDINGS: 1058.47 }, { date: "2026-10-20", GLD_HOLDINGS: 1060.18 },
    { date: "2026-10-21", GLD_HOLDINGS: null }, { date: "bad", GLD_HOLDINGS: 999 }],
};
assert.equal(holdingsPoints(officialHoldings).length, 2);
assert.equal(holdingsPoints({ ...officialHoldings, series_sources: {} }).length, 0, "unverified holdings source stays empty");
assert.equal(holdingsPoints({ ...officialHoldings, series_sources: { GLD_HOLDINGS: { ...officialHoldings.series_sources.GLD_HOLDINGS, unit: "shares" } } }).length, 0);
const holdingsHtml = renderToStaticMarkup(React.createElement(GoldHoldingsHistory, { history: { data: officialHoldings, isLoading: false, error: null } }));
assert.match(holdingsHtml, /SPDR 黄金 ETF（GLD）/);
assert.match(holdingsHtml, /1,060.18/);
assert.match(holdingsHtml, /增仓 \+1\.71 吨/);
assert.match(holdingsHtml, /workbench-diverging-bar--holdings/);
assert.match(holdingsHtml, /workbench-holdings-legend/);
assert.match(holdingsHtml, /增减仓明细/);
assert.match(holdingsHtml, /2 个已采集披露点/);
assert.doesNotMatch(holdingsHtml, /polyline|NaN|999/);
assert.match(renderToStaticMarkup(React.createElement(GoldHoldingsHistory, { history: { data: null, isLoading: false, error: new Error("offline") } })), /历史读取失败/);
const candidateData = { ...data, research: { ...data.research, output_mode: "candidate", review_status: "pending", summary: "本报告候选判断。" } };
const candidateHtml = renderToStaticMarkup(React.createElement(WorkbenchIntegratedJudgment, { data: candidateData, reviewOnly: false }));
assert.match(candidateHtml, /研究候选 · 待复核/);
assert.match(candidateHtml, /不授予发布或交易权限/);
const candidateNormalized = normalizeGoldWorkspace({ ...raw, research: { ...raw.research, output_mode: "candidate", review_status: "pending", publish_allowed: true } });
assert.equal(candidateNormalized.research.output_mode, "candidate");
assert.equal(candidateNormalized.research.review_status, "pending");
assert.equal(candidateNormalized.research.publish_allowed, false);
const html = renderToStaticMarkup(React.createElement(DetailedEvidenceRegression, { data, reviewOnly: false }));
assert.equal((html.match(/data-topic=/g) ?? []).length, 6);
assert.doesNotMatch(html, /href="#gold-research-details"/, "六板块不重复展示研究详情入口");
assert.match(html, /同日收益率曲线与宏观分面/);
assert.match(html, /政策概率分布/);
assert.match(html, /重点行权价 OI \/ ΔOI \/ GEX/);
assert.match(html, /ETF \/ CFTC 持仓变化/);
assert.match(html, /宏观与短期影响矩阵/);
assert.match(html, /事件时间轴与实际\/预期/);
assert.match(html, /暂无可绘制证据/);
assert.match(html, /重新读取/);
assert.match(html, /-0\.1/); // Raw detail keeps the backend's finite negative observation.
assert.match(html, /4\.2/);
assert.match(html, /暂无结构化事件时间轴/);
assert.doesNotMatch(html, /<polyline|<path/); // Sparse observations must not become invented trends.
const rateSvg = html.match(/<svg[^>]*aria-label="2年、10年、30年收益率固定期限点图"[\s\S]*?<\/svg>/)?.[0] ?? "";
assert.match(rateSvg, />2Y<\/text>/, "异日读数仍保留 2Y 固定期限位置");
assert.match(rateSvg, />10Y<\/text>/, "异日读数仍保留 10Y 固定期限位置");
assert.match(rateSvg, />30Y<\/text>/, "缺失的 30Y 不应导致横轴挪位");
assert.match(rateSvg, /来源 美国经济数据库/);
assert.match(rateSvg, /来源 美国财政部/);
assert.equal((rateSvg.match(/class="analysis-chart-point"/g) ?? []).length, 2, "异日有限读数应各自绘制点位");
assert.doesNotMatch(rateSvg, /<polyline/, "没有两个同日期限时不连接收益率线段");
const sameDayRaw = {
  ...raw,
  factors: raw.factors.map(factor => factor.key === "US10Y" ? { ...factor, observed_at: "2026-10-19T13:00:00Z" } : factor),
};
const sameDayHtml = renderToStaticMarkup(React.createElement(DetailedEvidenceRegression, { data: normalizeGoldWorkspace(sameDayRaw), reviewOnly: false }));
const sameDayRateSvg = sameDayHtml.match(/<svg[^>]*aria-label="2年、10年、30年收益率固定期限点图"[\s\S]*?<\/svg>/)?.[0] ?? "";
assert.match(sameDayRateSvg, /<polyline/, "至少两个同日期限应连接同日线段");
const singleRateHtml = renderToStaticMarkup(React.createElement(DetailedEvidenceRegression, {
  data: normalizeGoldWorkspace({ ...raw, factors: raw.factors.filter(factor => factor.key !== "US10Y") }),
  reviewOnly: false,
}));
const singleRateSvg = singleRateHtml.match(/<svg[^>]*aria-label="2年、10年、30年收益率固定期限点图"[\s\S]*?<\/svg>/)?.[0] ?? "";
assert.equal((singleRateSvg.match(/class="analysis-chart-point"/g) ?? []).length, 1, "单点读数应保留点位");
assert.doesNotMatch(singleRateSvg, /<polyline/, "单点读数不应连接线段");
const cmeEvidence = {
  loading: false, fetchedAt: null,
  history: { data: null, isLoading: false, error: null },
  fedwatch: { data: null, isLoading: false, error: null, history: { data: null, isLoading: false, error: null } },
  cme: {
    isLoading: false, error: null,
    data: {
      schema_version: "cme_options_decision.v1", status: "partial",
      meta: { current_trade_date: "2026-10-21", previous_trade_date: "2026-10-20", product: "GC", lookback_days: 1, comparison_status: "available" },
      executive_summary: { oi_delta: null, gamma_regime: "unavailable", roll_status: "unavailable", intraday_status: "unavailable" },
      price_context: { report_p0: 2800, report_p0_source: null, report_p0_timestamp: null, live_p0: null, live_p0_source: null, live_p0_timestamp: null, live_price_status: "unavailable", live_price_freshness_seconds: null, live_price_coverage_status: "unavailable", structure_coordinate_space: "GC futures", basis_status: "reference", model_f: {}, price_anchor_rule: null },
      oi_summary: { comparison_status: "available", total: {}, call: {}, put: {} }, oi_by_expiry: [],
      large_oi_levels: [{ expiry: "2026-12", strike: 2800, call_oi: null, put_oi: null, total_oi: 1200, total_oi_change: null, volume: null, distance_pct: null, dominant_side: "unknown" }],
      nearby_large_oi_levels: [], oi_change_rankings: { comparison_status: "unavailable", largest_increases: [], largest_decreases: [] },
      pnt_summary: { status: "unavailable", totals: { call: null, put: null, total: null }, pnt_totals: { call: null, put: null, total: null }, block_totals: { call: null, put: null, total: null }, block_coverage_status: "unavailable", warnings: [], top_activity: [] },
      gamma_summary: { net_gex: null }, gamma_profile: { price_grid: [], net_gex_values: [], scope: "" }, key_levels: [], roll_summary: { status: "unavailable", items: [] }, intent_summary: { type: null, score: null, confidence: null }, structure_summary: { label: null, summary: null, trend_launch_watch: false }, scenario_paths: [], setups: [], strategy: null, source_refs: [], artifact_refs: [], data_quality: {}, warnings: [], pending_review: [], analysis: null,
    },
  },
  calendar: { data: null, isLoading: false, error: null },
  refetch: () => undefined,
};
const cmeHtml = renderToStaticMarkup(React.createElement(DetailedEvidenceRegression, { data, reviewOnly: false, evidence: cmeEvidence }));
assert.match(cmeHtml, /Call —/);
assert.match(cmeHtml, /Put —/);
assert.match(cmeHtml, /总 OI 1,200/);
assert.match(cmeHtml, /坐标：GC futures/);
assert.match(cmeHtml, /交易日：2026-10-21/);
assert.match(cmeHtml, /版本：未提供/);
assert.match(cmeHtml, /基差仅作参考/);
assert.match(cmeHtml, /2026-12 · 未提供/, "OI 未知 dominant_side 应显示用户可读的未提供");
assert.match(cmeHtml, /报告参考价/, "CME 原始依据说明应保留报告参考价上下文");
assert.doesNotMatch(cmeHtml, /"oi_change_rankings":/, "不直接暴露原始 JSON dump");
const unavailableDeltaTab = cmeHtml.match(/<button[^>]*>ΔOI<\/button>/)?.[0] ?? "";
assert.match(unavailableDeltaTab, /disabled/, "缺少可核验交易日比较时应禁用 ΔOI 视图");
assert.equal(cmeDeltaComparisonReady(cmeEvidence.cme.data), false);
const readyCmeData = {
  ...cmeEvidence.cme.data,
  meta: { ...cmeEvidence.cme.data.meta, comparison_status: "available" },
  oi_change_rankings: {
    comparison_status: "available",
    largest_increases: [{ expiry: "2026-12", strike: 2800, option_type: "call", current_oi: 1200, previous_oi: 1000, delta: 200, volume: null, block: null, pnt: null }],
    largest_decreases: [],
  },
};
assert.equal(cmeDeltaComparisonReady(readyCmeData), true);
const changeRow = (index, delta, optionType = "CALL", expiry = "2026-12") => ({
  expiry, strike: 2800 + index, option_type: optionType, current_oi: 1200 + delta, previous_oi: 1200,
  delta, volume: null, block: null, pnt: null,
});
const tenEachWithOverlap = {
  ...readyCmeData,
  oi_change_rankings: {
    comparison_status: "available",
    largest_increases: Array.from({ length: 10 }, (_, index) => changeRow(index, 100 + index)),
    largest_decreases: [changeRow(0, -500, "call"), ...Array.from({ length: 10 }, (_, index) => changeRow(20 + index, -100 - index, "PUT"))],
  },
};
const tenEachSelection = selectCmeOiChanges(tenEachWithOverlap);
assert.equal(tenEachSelection.increases.length, 10, "10个增仓应各自保留");
assert.equal(tenEachSelection.decreases.length, 10, "10个减仓不应被增仓榜单整体截掉");
assert.equal(tenEachSelection.availableCount, 20, "重叠合约按 expiry/strike/option_type 去重");
assert.equal(tenEachSelection.omittedCount, 0);
assert.ok(tenEachSelection.decreases.some(row => (row.delta ?? 0) < 0));
assert.deepEqual(Array.from(tenEachSelection.increases, row => row.delta), [109, 108, 107, 106, 105, 104, 103, 102, 101, 100]);
assert.deepEqual(Array.from(tenEachSelection.decreases, row => row.delta), [-109, -108, -107, -106, -105, -104, -103, -102, -101, -100]);
const renderedKeys = [...tenEachSelection.increases, ...tenEachSelection.decreases].map(row => `${row.expiry}|${row.strike}|${row.option_type.toUpperCase()}`);
assert.equal(new Set(renderedKeys).size, renderedKeys.length, "两侧展示不得重复同一合约");
const smallOverlappingSelection = selectCmeOiChanges({
  ...readyCmeData,
  oi_change_rankings: {
    comparison_status: "available",
    largest_increases: [changeRow(1, 20), changeRow(1, 15), changeRow(2, 10)],
    largest_decreases: [changeRow(1, -30, "call"), changeRow(3, -5, "put")],
  },
});
assert.equal(smallOverlappingSelection.increases.length, 2, "小样本同侧重复应去重");
assert.equal(smallOverlappingSelection.decreases.length, 1, "跨榜单重叠合约应只显示一次");
assert.equal(smallOverlappingSelection.availableCount, 3);
const singleSideSelection = selectCmeOiChanges({
  ...readyCmeData,
  oi_change_rankings: { comparison_status: "available", largest_increases: [changeRow(8, 12)], largest_decreases: [] },
});
assert.equal(singleSideSelection.increases.length, 1);
assert.equal(singleSideSelection.decreases.length, 0, "单侧榜单不应补造另一侧");
assert.equal(singleSideSelection.omittedCount, 0);
const negativeOverlapSelection = selectCmeOiChanges({
  ...readyCmeData,
  oi_change_rankings: {
    comparison_status: "available",
    largest_increases: [changeRow(40, -300)],
    largest_decreases: [changeRow(40, -300)],
  },
});
assert.equal(negativeOverlapSelection.increases.length, 0, "榜名不能把负值当作增仓");
assert.equal(negativeOverlapSelection.decreases.length, 1, "两榜相同负值应合并后保留减仓");
assert.equal(negativeOverlapSelection.decreases[0].delta, -300);
const positiveOverlapSelection = selectCmeOiChanges({
  ...readyCmeData,
  oi_change_rankings: {
    comparison_status: "available",
    largest_increases: [changeRow(41, 300)],
    largest_decreases: [changeRow(41, 300)],
  },
});
assert.equal(positiveOverlapSelection.increases.length, 1, "两榜相同正值应合并后保留增仓");
assert.equal(positiveOverlapSelection.decreases.length, 0);
const neutralSelection = selectCmeOiChanges({
  ...readyCmeData,
  oi_change_rankings: {
    comparison_status: "available",
    largest_increases: [changeRow(42, 0)],
    largest_decreases: [],
  },
});
assert.equal(neutralSelection.increases.length, 0);
assert.equal(neutralSelection.decreases.length, 0);
assert.equal(neutralSelection.neutral.length, 1, "零变化应保留为中性而不是归入增减");
assert.equal(neutralSelection.displayedCount, 1);

// P1-1: cmeGcReferencePrice GC equivalence validation tests
assert.equal(cmeGcReferencePrice(null), null);
assert.equal(cmeGcReferencePrice({ price_context: { report_p0: 2750.5, live_p0: 2740 } }), 2750.5, "report_p0 作为期货结算锚点优先使用");
assert.equal(cmeGcReferencePrice({ price_context: { report_p0: null, live_p0: 2740, basis_status: "unvalidated" } }), null, "未验证基差的现货 live_p0 不能作为 GC 筛选中心");
assert.equal(cmeGcReferencePrice({ price_context: { report_p0: null, live_p0: 2740, basis_status: "reference" } }), null, "仅供参考的基差不能驱动 GC 筛选");
assert.equal(cmeGcReferencePrice({ price_context: { report_p0: null, live_p0: 2740, basis_status: "validated", live_price_status: "fresh", gc_equivalent_p0: 2748.2 } }), 2748.2, "基差已验证且新鲜时使用 gc_equivalent_p0");
assert.equal(cmeGcReferencePrice({ price_context: { report_p0: null, live_p0: 2740, basis_status: "validated", live_price_status: "stale", gc_equivalent_p0: 2748.2 } }), null, "过期报价不作为 GC 筛选中心");

// P1-2: expiryFilter strictly excludes records with missing expiry
const mixedExpiryData = {
  ...readyCmeData,
  oi_change_rankings: {
    comparison_status: "available",
    largest_increases: [
      { expiry: "DEC26", strike: 2800, option_type: "call", current_oi: 1200, previous_oi: 1000, delta: 200, volume: null, block: null, pnt: null },
      { expiry: null, strike: 2820, option_type: "call", current_oi: 800, previous_oi: 700, delta: 100, volume: null, block: null, pnt: null },
      { expiry: undefined, strike: 2840, option_type: "put", current_oi: 600, previous_oi: 550, delta: 50, volume: null, block: null, pnt: null },
      { expiry: "NOV26", strike: 2780, option_type: "call", current_oi: 500, previous_oi: 460, delta: 40, volume: null, block: null, pnt: null },
    ],
    largest_decreases: [],
  },
};
const filteredByDec26 = selectCmeOiChanges(mixedExpiryData, 10, "DEC26");
assert.equal(filteredByDec26.increases.length, 1, "指定 DEC26 时必须严格排除缺少 expiry 的记录与其它月份记录");
assert.equal(filteredByDec26.increases[0].expiry, "DEC26");
const filteredByNov26 = selectCmeOiChanges(mixedExpiryData, 10, "NOV26");
assert.equal(filteredByNov26.increases.length, 1);
assert.equal(filteredByNov26.increases[0].expiry, "NOV26");

assert.equal(normalizeCmeStatus(" FINAL "), "FINAL");
assert.equal(JSON.stringify(normalizeCmeStatus([" FINAL ", "PRELIM", "FINAL"])), JSON.stringify(["FINAL", "PRELIM"]));
assert.equal(normalizeCmeStatus(""), null);
assert.equal(normalizeCmeStatus([]), null);
assert.equal(normalizeCmeStatus(null), null);
const readyCmeHtml = renderToStaticMarkup(React.createElement(DetailedEvidenceRegression, {
  data,
  reviewOnly: false,
  evidence: { ...cmeEvidence, cme: { ...cmeEvidence.cme, data: readyCmeData } },
}));
const readyDeltaTab = readyCmeHtml.match(/<button[^>]*>ΔOI<\/button>/)?.[0] ?? "";
assert.doesNotMatch(readyDeltaTab, /disabled/, "前后交易日不同且比较可用时应开放 ΔOI 视图");
const coherentCmeData = {
  ...readyCmeData,
  data_quality: { cme_status: "FINAL", warnings: [] },
  source_refs: [{ name: "CME decision response", trade_date: "2026-10-21", file: "decision.json", snapshot_id: "snapshot-2026-10-21", source_ref: "cme-decision-2026-10-21", status: "ok" }],
  price_context: { ...readyCmeData.price_context, structure_coordinate_space: "GC futures", live_coordinate_space: "XAUUSD spot", basis_status: "reference" },
};
const coherentCmeHtml = renderToStaticMarkup(React.createElement(DetailedEvidenceRegression, {
  data,
  reviewOnly: false,
  evidence: { ...cmeEvidence, cme: { ...cmeEvidence.cme, data: coherentCmeData } },
}));
assert.match(coherentCmeHtml, /交易日：2026-10-21/);
assert.match(coherentCmeHtml, /版本：FINAL/);
assert.match(coherentCmeHtml, /CME decision response/);
assert.match(coherentCmeHtml, /坐标：GC futures/);
assert.doesNotMatch(coherentCmeHtml, /版本：PRELIM/, "CME 版本不得从冲突 workspace 快照补入");
const missingStructureCmeHtml = renderToStaticMarkup(React.createElement(DetailedEvidenceRegression, {
  data,
  reviewOnly: false,
  evidence: { ...cmeEvidence, cme: { ...cmeEvidence.cme, data: { ...coherentCmeData, price_context: { ...coherentCmeData.price_context, structure_coordinate_space: null, live_coordinate_space: "XAUUSD spot" } } } },
}));
assert.match(missingStructureCmeHtml, /坐标：未提供/);
assert.doesNotMatch(missingStructureCmeHtml, /坐标：XAUUSD spot/, "现货报价坐标不得替代 GC 结构坐标");
const retainedErrorHtml = renderToStaticMarkup(React.createElement(DetailedEvidenceRegression, {
  data,
  reviewOnly: false,
  evidence: { ...cmeEvidence, cme: { ...cmeEvidence.cme, data: coherentCmeData, error: new Error("refresh failed") } },
}));
assert.match(retainedErrorHtml, /刷新失败 · 使用上次结构/);
assert.match(retainedErrorHtml, /版本：FINAL/);
assert.match(retainedErrorHtml, /交易日：2026-10-21/);
const singleFlowData = normalizeGoldWorkspace({
  ...raw,
  factors: [...raw.factors, {
    key: "GLD_HOLDINGS", label: "GLD 持仓", value: 100, unit: "tonnes", change: 5, change_unit: "tonnes",
    change_window: "1w", status: "recent", source: "GLD", observed_at: "2026-10-20T12:00:00Z",
  }],
});
const singleFlowHtml = renderToStaticMarkup(React.createElement(DetailedEvidenceRegression, { data: singleFlowData, reviewOnly: false }));
const flowCard = singleFlowHtml.match(/<article class="workbench-topic-card fa-card" data-topic="flows"[\s\S]*?<\/article>/)?.[0] ?? "";
assert.match(flowCard, /单次披露 · 方向与数值/);
assert.match(flowCard, /增加 · 周变动 \+5\.00 吨/);
assert.match(flowCard, /增仓/);
assert.match(flowCard, /单次披露，暂无连续历史/);
assert.doesNotMatch(flowCard, /workbench-diverging-bar__fill/, "单次资金披露不应绘制无量程的自归一满条");
const ticker = renderToStaticMarkup(React.createElement(WorkbenchMarketTicker, { data, reviewOnly: false }));
assert.match(ticker, /0\.00/);
assert.doesNotMatch(ticker, /-2\.00%/);
assert.match(ticker, /美元\/盎司/);
const changedTickerData = normalizeGoldWorkspace({ ...raw,
  price: { key: 'XAUUSD', value: 110, unit: 'USD/oz', change: 10, change_unit: '%', change_window: '1d',
    change_abs: 10, change_pct: 10, comparison_date: '2026-10-19', comparison_value: 100,
    comparison_basis: 'provider_utc_daily_close', market_open: false, status: 'fresh',
    observed_at: '2026-10-20T12:00:00Z', source: 'twelvedata_xauusd_5m' },
  factors: [{ key: 'US10Y', value: 4.2, unit: '%', change: -4, change_unit: 'bp',
    comparison_date: '2026-10-19', status: 'recent', observed_at: '2026-10-20', source: 'treasury' }],
});
const changedTicker = renderToStaticMarkup(React.createElement(WorkbenchMarketTicker, { data: changedTickerData, reviewOnly: false }));
assert.match(changedTicker, /\+10\.00 \$\/oz \(\+10\.00%\)/);
assert.match(changedTicker, /-4\.00 bp/);
assert.match(changedTicker, /较 2026-10-19 UTC 日收盘/);
assert.match(changedTicker, /休市参考/);
assert.match(changedTicker, /2026-10-20 20:00/);
assert.match(changedTicker, /观测：2026-10-20 20:00:00 北京时间/);
assert.doesNotMatch(changedTicker, /-4\.00%/);
const empty = renderToStaticMarkup(React.createElement(DetailedEvidenceRegression, { data: normalizeGoldWorkspace({ ...raw, factors: [], cme_structure: {} }), reviewOnly: false }));
assert.match(empty, /暂无可绘制证据/);
assert.doesNotMatch(empty, /left:/);

// P1-A: this SSR fixture is the equivalent pending state: workspace data is
// absent while independent evidence has returned. It does not measure a
// 20-second delay; the browser fixture owns that timing check.
const policyMeeting = {
  meeting_date: "2026-12-16",
  expected_rate_pct: 3.5,
  expected_change_bp: 0,
  cut_probability: null,
  hold_probability: 0.7,
  hike_probability: null,
  prob_below_current_target: 0.2,
  prob_at_current_target: 0.7,
  prob_above_current_target: 0.1,
  comparisons: {},
  bins: [{ target_low: 3.5, target_high: 3.75, probability: 0.7 }],
};
const independentEvidence = {
  loading: true,
  fetchedAt: null,
  history: {
    isLoading: false,
    error: null,
    data: {
      generated_at: "2026-10-21T01:02:03Z",
      timeframe: "1M",
      series: [
        { date: "2026-10-20", DXY: 101.2, REAL_10Y: 1.7, T10YIE: 2.3 },
        { date: "2026-10-21", DXY: 101.4, REAL_10Y: 1.8, T10YIE: 2.2 },
      ],
      available_points: 2,
      available_fields: ["DXY", "REAL_10Y", "T10YIE"],
      degraded: false,
      message: null,
    },
  },
  fedwatch: {
    data: {
      snapshot_id: "fed-2026-10-21",
      as_of: "2026-10-21T01:04:05Z",
      status: "available",
      source_health: { status: "fresh" },
      next_meeting: policyMeeting,
      year_end: policyMeeting,
      meetings: [policyMeeting],
      current_target_range: { lower: 3.5, upper: 3.75, midpoint: 3.625, effective_at: null, published_at: null },
      repricing: null,
    },
    isLoading: false,
    error: null,
    history: { data: null, isLoading: false, error: new Error("FedWatch archive unavailable") },
  },
  cme: { data: cmeEvidence.cme.data, isLoading: false, error: null },
  calendar: {
    isLoading: false,
    error: null,
    data: {
      generated_at: "2026-10-21T01:03:04Z",
      status: "available",
      freshness: null,
      events: [{
        title: "CPI",
        pub_time: "2026-10-22T12:30:00Z",
        event_date: "2026-10-22",
        star: 3,
        actual: null,
        consensus: "2.8",
        previous: "2.7",
        affect_txt: "通胀数据",
        release_state: "upcoming",
        is_high_impact: true,
      }],
    },
  },
  refetch: () => undefined,
};
const pendingWorkspaceHtml = renderToStaticMarkup(React.createElement(DetailedEvidenceRegression, {
  data: null,
  reviewOnly: false,
  workspaceLoading: true,
  evidence: independentEvidence,
}));
const pendingRatesCard = pendingWorkspaceHtml.match(/<article class="workbench-topic-card fa-card" data-topic="rates-dollar"[^>]*>[\s\S]*?<\/article>/)?.[0] ?? "";
assert.equal((pendingWorkspaceHtml.match(/data-topic=/g) ?? []).length, 6, "workspace pending 等价状态仍渲染六张证据卡");
assert.ok((pendingWorkspaceHtml.match(/class="workbench-analysis-svg"/g) ?? []).length > 0, "宏观历史返回后应有真实 SVG 图节点");
assert.match(pendingWorkspaceHtml, /class="workbench-policy-stack"/, "FedWatch 当前快照返回后应有真实概率堆叠节点");
assert.match(pendingWorkspaceHtml, /class="workbench-option-row"/, "CME 返回后应有真实 OI 行节点");
assert.match(pendingWorkspaceHtml, /class="workbench-event-timeline"/, "日历返回后应有真实事件时间轴节点");
assert.match(pendingWorkspaceHtml, /历史概率读取失败/, "单一 FedWatch 历史失败应局部降级");
assert.match(pendingWorkspaceHtml, /工作台读取中 · 证据独立显示/);
assert.match(pendingWorkspaceHtml, /等待工作台因子返回；不补造 ETF 或 CFTC 数值/);
assert.match(pendingWorkspaceHtml, /工作台因子读取中/);
assert.match(pendingRatesCard, /工作台利率读取中/, "workspace pending 时利率区域应显示工作台读取状态");
assert.doesNotMatch(pendingRatesCard, /US02Y、US10Y、US30Y 暂无有效读数/, "workspace pending 不应把利率因子缺失误报为空数据");
assert.doesNotMatch(pendingRatesCard, />重新读取</, "workspace pending 利率区域不应重试独立证据接口");
assert.doesNotMatch(pendingWorkspaceHtml, /当前研究判断/);
assert.doesNotMatch(pendingWorkspaceHtml, /完整研究详情 ↓/);

const blockedStrategyRaw = liveRaw();
blockedStrategyRaw.active_scenario = "long";
blockedStrategyRaw.setups = [liveRaw().setups[0]];
const blockedStrategy = await liveModel(blockedStrategyRaw);
const blockedSummary = renderToStaticMarkup(React.createElement(WorkbenchStrategySummary, {
  workspace: data,
  frozen: false,
  workspaceStale: true,
  live: blockedStrategy,
  isLoading: false,
  error: new Error("refresh failed"),
  now: Date.now(),
}));
assert.match(blockedSummary, /历史路径：做多/);
assert.doesNotMatch(blockedSummary, /当前路径：做多/);
assert.match(blockedSummary, /策略研究截止/);
assert.match(blockedSummary, /综合研究截止/);

const strategyRaw = liveRaw();
strategyRaw.active_scenario = "no_trade";
strategyRaw.setups = [];
strategyRaw.no_trade.waiting_conditions = ["fresh_canonical_5m_required"];
strategyRaw.no_trade.reasons = [];
strategyRaw.update_reason.message = "fresh_canonical_5m_required";
const strategy = await liveModel(strategyRaw);
const summary = renderToStaticMarkup(React.createElement(WorkbenchStrategySummary, {
  workspace: data,
  frozen: false,
  workspaceStale: false,
  live: strategy,
  isLoading: false,
  error: null,
  now: Date.now(),
}));
assert.match(summary, /等待新的现货黄金 5 分钟 K 线/);
assert.doesNotMatch(summary, /fresh_canonical_5m_required/);

const unknownStrategyRaw = liveRaw();
unknownStrategyRaw.active_scenario = "no_trade";
unknownStrategyRaw.setups = [];
unknownStrategyRaw.no_trade.waiting_conditions = ["unknown_machine_gate"];
unknownStrategyRaw.no_trade.reasons = [];
unknownStrategyRaw.update_reason.message = "unknown_machine_gate";
const unknownStrategy = await liveModel(unknownStrategyRaw);
const unknownSummary = renderToStaticMarkup(React.createElement(WorkbenchStrategySummary, {
  workspace: data,
  frozen: false,
  workspaceStale: false,
  live: unknownStrategy,
  isLoading: false,
  error: null,
  now: Date.now(),
}));
assert.match(unknownSummary, /当前动作待核验/);
assert.doesNotMatch(unknownSummary, /unknown_machine_gate/);
// Exercise the mounted chart's state transitions, not just selector source text.
const expiryData = {
  ...readyCmeData,
  price_context: { ...readyCmeData.price_context, report_p0: 2800 },
  oi_by_expiry: [{ expiry: "JAN27", total: {}, call: {}, put: {} }, { expiry: "FEB27", total: {}, call: {}, put: {} }],
  large_oi_levels: [{ ...readyCmeData.large_oi_levels[0], expiry: "JAN27" }],
  oi_change_rankings: {
    comparison_status: "available",
    largest_increases: [changeRow(0, 3, "CALL", "JAN27"), changeRow(500, 7, "PUT", "JAN27"), changeRow(1, 4, "CALL", null)],
    largest_decreases: [changeRow(2, -2, "PUT", "FEB27")],
  },
};
assert.equal(selectCmeOiChanges(expiryData, 10, "JAN27").availableCount, 2, "strict month match excludes unknown months and retains backend ranks outside arbitrary frontend price bands");
const chart = hookRunner("@/components/gold-workspace/WorkbenchEvidenceCharts", "OptionsChart", {
  "react-router-dom": { Link: ({ to, children }) => React.createElement("a", { href: to }, children) },
  "@/adapters/apiClient": { fetchJson() { throw new Error("network forbidden"); } },
});
let chartProps = { data: expiryData, loading: false, error: null, reviewOnly: false, topics: [] };
let chartTree = chart.render(chartProps);
function visitNodes(node, predicate) {
  if (!node || typeof node !== "object") return null;
  if (Array.isArray(node)) return node.map(child => visitNodes(child, predicate)).find(Boolean) ?? null;
  return predicate(node) ? node : visitNodes(node.props?.children, predicate);
}
function clickChart(label) {
  const button = visitNodes(chartTree, node => node.type === "button" && node.props.children === label);
  assert.ok(button, `chart button ${label} exists`);
  button.props.onClick();
  chartTree = chart.render(chartProps);
  return renderToStaticMarkup(chartTree);
}
assert.doesNotMatch(renderToStaticMarkup(chartTree), /主力|近月合约|DEC26/, "month roles must not be inferred from calendar constants");
let selectedHtml = clickChart("FEB27");
assert.doesNotMatch(selectedHtml, /class="workbench-option-row"/, "missing selected-month OI cannot show another month under the selected heading");
assert.match(selectedHtml, /尚无重点行权价 OI/);
selectedHtml = clickChart("ΔOI");
assert.match(selectedHtml, /-2 手/);
assert.doesNotMatch(selectedHtml, /全链|展开完整/);
selectedHtml = clickChart("JAN27");
assert.match(selectedHtml, /\+3 手/);
assert.doesNotMatch(selectedHtml, /\+7 手/, "homepage excludes supplied ranks outside the nearby window");
assert.doesNotMatch(selectedHtml, /\+4 手/, "unknown-month rank must not leak into selected month");
chartProps = { ...chartProps, data: { ...expiryData, oi_by_expiry: [], large_oi_levels: [], oi_change_rankings: { comparison_status: "available", largest_increases: [], largest_decreases: [] } } };
chartTree = chart.render(chartProps);
assert.match(renderToStaticMarkup(chartTree), /尚无可比 ΔOI 排名/);
assert.doesNotMatch(renderToStaticMarkup(chartTree), /JAN27 合约/, "stale selected month is cleared when refreshed data no longer supplies it");

// Nearby display must not leak distant strikes through fallback, caps or tabs.
assert.equal(cmeGcReferencePrice({ price_context: { report_p0: 2800, basis_status: "validated", live_price_status: "fresh", gc_equivalent_p0: 4000 } }), 4000, "fresh verified GC equivalent takes precedence over report price");
assert.equal(cmeGcReferencePrice({ price_context: { report_p0: 2800, basis_status: "validated", live_price_status: "stale", gc_equivalent_p0: 4000 } }), 2800);
for (const report_p0 of [0, -1, NaN, Infinity]) assert.equal(cmeGcReferencePrice({ price_context: { report_p0 } }), null);
const nearData = {
  ...expiryData,
  price_context: { ...expiryData.price_context, report_p0: 4000 },
  nearby_large_oi_levels: [],
  large_oi_levels: [20000, 15000, 5500, 3760, 4000, 4240, 4241].map(strike => ({ ...expiryData.large_oi_levels[0], strike })),
  oi_change_rankings: { comparison_status: "available",
    largest_increases: [20000, 15000, 5500, 3760, 4000, 4240, 4241].map((strike, index) => ({ ...changeRow(index, 20-index, "CALL", "JAN27"), strike })),
    largest_decreases: [] },
  gamma_profile: { price_grid: [2000, 3760, 4000, 4240, 6000], net_gex_values: [-999, -2, 0, 3, 999] },
};
const window = cmeNearbyPriceWindow(nearData);
assert.deepEqual({ ...window }, { center: 4000, lower: 3760, upper: 4240 });
assert.deepEqual(Array.from(selectCmeOiChanges(nearData, 10, "JAN27", window).increases, row => row.strike), [3760, 4000, 4240]);
assert.equal(selectCmeOiChanges(nearData, 10, "JAN27", null).availableCount, 0);
const originalNear = JSON.stringify(nearData);
chartProps = { ...chartProps, data: nearData }; chartTree = chart.render(chartProps);
let nearHtml = clickChart("OI");
const oiContent = nearHtml.match(/<div class="workbench-option-chart">([\s\S]*?)<\/svg>|<div class="workbench-option-chart">([\s\S]*?)<small>显示当前月份/)?.[0] ?? "";
assert.match(oiContent, /3,760\.00/); assert.match(oiContent, /4,240\.00/);
assert.doesNotMatch(oiContent, /20,000|15,000|5,500|4,241/);
nearHtml = clickChart("ΔOI");
assert.match(nearHtml, /增仓 Top 3/);
assert.doesNotMatch(nearHtml, /workbench-option-strike">(?:20,000|15,000|5,500|4,241)/);
nearHtml = clickChart("GEX");
let gex = nearHtml.match(/<svg[^>]*aria-label="GEX profile模型分布"[\s\S]*?<\/svg>/)?.[0] ?? "";
assert.match(gex, /3,760\.00 USD\/oz/); assert.match(gex, /4,240\.00 USD\/oz/);
assert.doesNotMatch(gex, /2,000|6,000|999/);
assert.equal(JSON.stringify(nearData), originalNear, "display filtering does not mutate financial payloads");
chartProps = { ...chartProps, data: { ...nearData, gamma_profile: { price_grid: [2000, 4000, 6000], net_gex_values: [-9, 0, 9] } } };
chartTree = chart.render(chartProps);
const isolatedGex = renderToStaticMarkup(chartTree);
assert.match(isolatedGex, /data-gex-point="1"/, "单个附近 GEX 网格点应保留为孤立观测");
assert.match(isolatedGex, /4,000\.00 USD\/oz/, "孤立 GEX 点应保留其原始价格坐标");
assert.doesNotMatch(isolatedGex, /data-gex-segment/, "单点 GEX 不得绘制误导性的连接线");
assert.doesNotMatch(isolatedGex, /2,000\.00|6,000\.00/, "GEX 不能扩展到价格窗口外的远端点");
chartProps = { ...chartProps, data: { ...nearData, large_oi_levels: nearData.large_oi_levels.slice(0, 3) } };
chartTree = chart.render(chartProps); nearHtml = clickChart("OI");
assert.match(nearHtml, /没有已提供的持仓数据/);
assert.doesNotMatch(nearHtml, /class="workbench-option-row"/);
chartProps = { ...chartProps, data: { ...nearData, price_context: { ...nearData.price_context, report_p0: null, live_p0: 4000, live_price_status: "fresh", basis_status: "unvalidated" } } };
chartTree = chart.render(chartProps);
for (const tab of ["OI", "ΔOI", "GEX"]) {
  const html = clickChart(tab);
  assert.match(html, /价格基准缺失/);
  assert.doesNotMatch(html, /class="workbench-option-row"|aria-label="GEX profile模型分布"/);
}
chartProps = { ...chartProps, data: { ...nearData, price_context: { ...nearData.price_context, basis_status: "validated", live_price_status: "fresh", gc_equivalent_p0: 4100 } } };
chartTree = chart.render(chartProps); assert.match(renderToStaticMarkup(chartTree), /实时 GC 等价值 4,100\.00/);
assert.doesNotMatch(renderToStaticMarkup(chartTree), /非实时价格/);
chartProps = { ...chartProps, data: { ...nearData, price_context: { ...nearData.price_context, basis_status: "validated", live_price_status: "stale", gc_equivalent_p0: 4100 } } };
chartTree = chart.render(chartProps); assert.match(renderToStaticMarkup(chartTree), /报告参考价 4,000\.00/);
assert.match(renderToStaticMarkup(chartTree), /非实时价格/);

console.log("Workbench homepage: nearby CME ±6% display, finite verified anchors, missing-anchor isolation, month isolation, boundary inclusion, GEX slicing and existing evidence checks passed.");

// Detailed-chart regressions retained separately from the new compact homepage.
for (const label of ['利率曲线与美元', '通胀增长与政策', '流动性与信用', '黄金资金与需求', '期货期权结构', '事件与下一验证']) assert.ok(html.includes(label), label);
assert.ok(html.indexOf('宏观与短期影响矩阵') > html.indexOf('通胀增长与政策'));
assert.ok(html.indexOf('宏观与短期影响矩阵') < html.indexOf('流动性与信用'), 'energy stays inside macro zone');
assert.match(html, /数量、融资价格与信用分别阅读/);
console.log('Detailed evidence regressions PASS: source labels, energy within macro, all prior chart families retained.');

// Impossible calendar days cannot establish same-day curves or history points.
const impossibleRates = normalizeGoldWorkspace({ ...raw, factors: raw.factors.map(f => ({ ...f, observed_at: '2026-02-30T12:00:00Z' })) });
const impossibleHtml = renderToStaticMarkup(React.createElement(DetailedEvidenceRegression, { data: impossibleRates, reviewOnly: false }));
const impossibleRateSvg = impossibleHtml.match(/<svg[^>]*aria-label="2年、10年、30年收益率固定期限点图"[\s\S]*?<\/svg>/)?.[0] ?? '';
assert.ok(!impossibleRateSvg.includes('<polyline'), 'invalid dates never form a same-day yield curve');
assert.ok(impossibleHtml.includes('时间待核验'));
const historyWithInvalidDate = { series_sources: { GLD_HOLDINGS: { source: 'spdr_gld', symbol: 'GLD_gold_holdings_tonnes', unit: 'tonnes' } }, series: [{ date: '2026-02-30', GLD_HOLDINGS: 1234 }, { date: '2026-02-28', GLD_HOLDINGS: 1000 }] };
assert.equal(holdingsPoints(historyWithInvalidDate).length, 1);
assert.equal(holdingsPoints(historyWithInvalidDate)[0].date, '2026-02-28');
const whitespaceTimeData = { ...data, research: { ...data.research, topics: [{ key: 'real_rates', status: 'available', judgment: '工程研究时点', sections: [], pending: [], as_of: ' 2026-01-01T12:00:00Z', basis: 'verified_report_topics' }] } };
const whitespaceTimeHtml = renderToStaticMarkup(React.createElement(DetailedEvidenceRegression, { data: whitespaceTimeData, reviewOnly: false }));
assert.ok(whitespaceTimeHtml.includes('研究截止：时间待核验'), 'chart time context must not silently trim invalid timestamps');
console.log('Homepage strict dates PASS: impossible days excluded from curve/history and shown as unverified timestamps.');

// Exercise the real homepage selection + read hook against Core's HTTP capture.
// All data is isolated/synthetic; no server or production storage is contacted.
const capture = JSON.parse(fs.readFileSync(new URL('./fixtures/research-workbench/key-pages.actual-http.synthetic.json', import.meta.url), 'utf8'));
const workbenchAdapter = load('@/adapters/researchWorkbench');
const homeWorkspace = { ...data, research: { ...data.research, status: 'historical', latest_status: 'available',
  snapshot_id: capture.selection.snapshot_id, run_id: capture.selection.run_id,
  research_identity: capture.frozen.body.identity.research_identity } };
const selectHome = workbenchAdapter.homeWorkbenchSelection;
const homeSelection = selectHome(homeWorkspace, new URLSearchParams());
assert.equal(homeSelection.mode, 'frozen_research');
assert.equal(homeSelection.snapshotId, capture.selection.snapshot_id);
assert.equal(homeSelection.runId, capture.selection.run_id);
assert.equal(homeSelection.researchVersion, undefined, 'home report alias is not the saved workbench research version');
const partialSaved = structuredClone(capture.frozen.body);
partialSaved.identity.research_identity = null;
partialSaved.evidence_projection = null;
assert.equal(workbenchAdapter.normalizeResearchWorkbench(partialSaved, homeSelection).identity.run_id, homeSelection.runId);
for (const field of ['snapshot_id', 'run_id']) {
  const wrong = structuredClone(partialSaved); wrong.identity[field] = 'different';
  assert.throws(() => workbenchAdapter.normalizeResearchWorkbench(wrong, homeSelection), /不同/);
}
const explicitVersion = selectHome(homeWorkspace, new URLSearchParams(`snapshot_id=${encodeURIComponent(homeSelection.snapshotId)}&run_id=${encodeURIComponent(homeSelection.runId)}&research_version=explicit-version`));
assert.equal(explicitVersion.researchVersion, 'explicit-version');
assert.throws(() => workbenchAdapter.normalizeResearchWorkbench(partialSaved, explicitVersion), /不同/);
for (const patch of [{ snapshot_id: null }, { run_id: null }, { run_id: ' trimmed ' }, { status: 'unavailable' },
  { research_identity: { ...homeWorkspace.research.research_identity, snapshot_id: 'another' } },
  { research_identity: { ...homeWorkspace.research.research_identity, binding: { status: 'mismatched', reason_codes: [] } } },
  { research_identity: { ...homeWorkspace.research.research_identity, research_version: ' version ' } }]) {
  assert.equal(selectHome({ ...homeWorkspace, research: { ...homeWorkspace.research, ...patch } }, null).mode, 'observation');
}
assert.equal(selectHome({ ...homeWorkspace, read_status: { research: 'timeout' } }, null).mode, 'observation');
assert.equal(selectHome(null, null).mode, 'observation');
assert.equal(selectHome({ ...homeWorkspace, research: { ...homeWorkspace.research, latest_status: 'unavailable' } }, null).mode, 'observation', 'a failed latest run must not silently select a historical report');
assert.equal(selectHome(homeWorkspace, new URLSearchParams('snapshot_id=external&run_id=external-run')).snapshotId, 'external');
assert.equal(selectHome(homeWorkspace, new URLSearchParams('mode=frozen_research')).snapshotId, undefined, 'malformed frozen entry never falls back to latest');
assert.equal(selectHome(null, null, homeWorkspace.research).snapshotId, homeSelection.snapshotId, 'frozenReading takes precedence over observation');

let currentWorkspace = homeWorkspace;
let nextReply = null;
const homeSearch = '?horizon=long&filter=a%20b&filter=c';
const homeWindow = { location: { search: homeSearch }, setTimeout: () => 1, clearTimeout() {}, cancelAnimationFrame() {} };
const readCalls = [], enabledReads = [], refreshes = [];
const homeRunner = hookRunner('@/components/gold-workspace/GoldWorkspacePanel', 'GoldWorkspacePanel', {
  'react-router-dom': { Link: ({ to, children, ...props }) => React.createElement('a', { href: to, ...props }, children) },
  '@/adapters/apiClient': { async fetchJson(url, init) {
    readCalls.push({ url, init });
    if (nextReply) { const reply = nextReply; nextReply = null; return reply.promise; }
    const query = new URL(url, 'http://localhost').searchParams;
    if (query.get('mode') === 'observation') return structuredClone(capture.observation.body);
    if (query.get('snapshot_id') === capture.selection.snapshot_id) return structuredClone(capture.frozen.body);
    return { ...structuredClone(capture.frozen.body), status: 'unavailable', identity: null };
  } },
  '@/hooks/useGoldWorkspace': { useGoldWorkspace(enabled) {
    enabledReads.push(['workspace', enabled]);
    return { data: enabled ? currentWorkspace : null, loading: false, enriching: false, error: null,
      refetch: async options => { refreshes.push(['workspace', options]); return currentWorkspace; } };
  } },
  '@/hooks/useWorkbenchEvidence': {
    useWorkbenchEvidence(enabled) { enabledReads.push(['evidence', enabled]); return { ...independentEvidence, refetch: () => refreshes.push(['evidence']) }; },
    useWorkbenchLiquidity(enabled) { enabledReads.push(['liquidity', enabled]); return { data: null, isLoading: false, error: null, refetch: () => refreshes.push(['liquidity']) }; },
  },
  '@/hooks/useLiveStrategy': { useLiveStrategy(asset) { enabledReads.push(['strategy', asset]); return { data: null, isLoading: false, error: null, now: 0, forceRefetch: () => refreshes.push(['strategy']) }; } },
  '@/hooks/useGoldAnalysisRefresh': { useGoldAnalysisRefresh(_callback, enabled) { enabledReads.push(['analysis', enabled]); return { busy: false, phase: 'idle', message: null }; } },
  '@/hooks/useSpotQuote': { useSpotQuote() {
    return { data: null, error: null, loading: false, status: 'unavailable', label: '暂无报价', price: null, ageSeconds: null };
  } },
}, { window: homeWindow }, new QueryClient());
const homeNodes = n => !n || typeof n !== 'object' ? [] : Array.isArray(n) ? n.flatMap(homeNodes) : [n, ...homeNodes(n.props?.children)];
const homeFocus = tree => homeNodes(tree).find(n => n.type?.name === 'WorkbenchFocus');
let homeTree = homeRunner.render({}); homeRunner.flush(); await tick(); homeTree = homeRunner.flush();
const selectedFocus = homeFocus(homeTree);
assert.equal(selectedFocus.props.selection.snapshotId, homeSelection.snapshotId);
assert.equal(selectedFocus.props.read.data.factors.find(f => f.id === 'real').impact_label, 'bullish');
assert.equal(selectedFocus.props.read.data.factors.find(f => f.id === 'gld').impact_label, 'bearish');
const homeMarkup = renderToStaticMarkup(homeTree);
assert.match(homeMarkup, /本版研究与每日重点/);
assert.equal(selectedFocus.props.compact, true);
assert.doesNotMatch(homeMarkup, /research-focus-table|data-focus-factor=|重点依据与缺项/, 'homepage links to full evidence instead of nesting another analysis page');
assert.match(homeMarkup, /依据与风险 →/);
const compactHref = new URL(homeMarkup.match(/href="([^"]+#research-factors)"/)[1].replaceAll('&amp;', '&'), 'http://localhost');
assert.equal(compactHref.searchParams.get('snapshot_id'), homeSelection.snapshotId);
assert.equal(compactHref.searchParams.get('run_id'), homeSelection.runId);
assert.equal((homeMarkup.match(/data-topic=/g) ?? []).length, 1);
assert.doesNotMatch(homeMarkup, /workbench-executive-grid|workbench-zone-heading/);
assert.ok(homeMarkup.indexOf('workbench-edition') < homeMarkup.indexOf('workbench-topics'));
assert.match(homeMarkup, /home-strategy-status/);
assert.doesNotMatch(homeMarkup, /workbench-strategy-disclosure/);
assert.equal(selectedFocus.props.read.data.factors.find(f => f.id === 'real').consumption_status, 'mirror');
assert.match(homeMarkup, /不代表执行许可|非执行许可/);
assert.match(homeMarkup, /snapshot_id=research%3A/); assert.match(homeMarkup, /run_id=/);
assert.ok(!readCalls.some(call => call.url.includes('mode=observation')), 'known home research must read exact stored focus immediately');
for (const name of ['workspace', 'evidence', 'liquidity', 'analysis']) assert.ok(enabledReads.some(([key, enabled]) => key === name && enabled === true));
await homeNodes(homeTree).find(n => n.props?.title?.startsWith('读取行情')).props.onClick();
homeRunner.flush(); await tick(); homeRunner.flush();
for (const name of ['workspace', 'evidence', 'liquidity', 'strategy']) assert.ok(refreshes.some(([key]) => key === name), `${name} stays independently refreshable`);
assert.equal(refreshes.find(([key]) => key === 'workspace')[1].force, true);

const rejectedBinding = deferred(); nextReply = rejectedBinding;
homeFocus(homeTree).props.read.refetch(); homeRunner.flush();
rejectedBinding.reject(Object.assign(new Error('synthetic binding conflict'), { status: 409 }));
await tick(); homeTree = homeRunner.flush();
assert.equal(homeFocus(homeTree).props.read.closed, true);
assert.equal(homeFocus(homeTree).props.read.data, null);
const bindingFailureMarkup = renderToStaticMarkup(homeTree);
assert.match(bindingFailureMarkup, /版本对不上 · 已关闭/, 'compact navigation keeps failed research identity visible');
assert.match(bindingFailureMarkup, /美债收益率曲线/, 'independent market chart remains accessible when the research binding fails');
assert.equal((bindingFailureMarkup.match(/data-topic=/g) ?? []).length, 1, 'focus binding failure preserves independent evidence');
assert.equal((bindingFailureMarkup.match(/data-focus-factor=/g) ?? []).length, 0);
assert.ok(!readCalls.some(call => call.url.includes('mode=observation')), 'exact identity failure never falls back to independent focus');
homeFocus(homeTree).props.read.refetch(); homeRunner.flush(); await tick(); homeTree = homeRunner.flush();
assert.equal(homeFocus(homeTree).props.read.closed, false);

const pendingOld = deferred(); nextReply = pendingOld;
currentWorkspace = { ...homeWorkspace, research: { ...homeWorkspace.research, snapshot_id: 'new-snapshot', run_id: 'new-run', research_identity: null } };
homeTree = homeRunner.render({});
assert.equal(homeFocus(homeTree).props.read.data, null, 'new identity clears previous focus before effects');
homeRunner.flush();
currentWorkspace = { ...currentWorkspace, research: { ...currentWorkspace.research, snapshot_id: null, run_id: null } };
homeRunner.render({}); homeRunner.flush(); await tick(); homeTree = homeRunner.flush();
assert.equal(homeFocus(homeTree).props.selection.mode, 'observation');
assert.equal(homeFocus(homeTree).props.read.data.focus_factor_ids.length, 0);
pendingOld.resolve(capture.frozen.body); await tick(); homeTree = homeRunner.flush();
assert.equal(homeFocus(homeTree).props.read.data.mode, 'observation', 'late frozen response cannot leak old research into a new homepage identity');

const beforePinned = readCalls.length;
homeWindow.location.search = `?snapshot_id=${encodeURIComponent(homeSelection.snapshotId)}&run_id=${homeSelection.runId}`;
enabledReads.length = 0;
homeRunner.render({}); homeRunner.flush(); await tick(); homeTree = homeRunner.flush();
assert.ok(readCalls.slice(beforePinned).every(call => call.url.includes('mode=frozen_research')));
for (const name of ['workspace', 'evidence', 'liquidity', 'analysis']) assert.ok(enabledReads.every(([key, enabled]) => key !== name || enabled === false));
assert.ok(enabledReads.every(([key, asset]) => key !== 'strategy' || asset === null));
assert.ok(!homeNodes(homeTree).some(n => n.props?.title?.startsWith('读取行情')), 'pinned URL reload cannot read latest');
homeRunner.unmount();
console.log('Homepage edition PASS: actual HTTP capture supplies exact stored focus; six zones preserved; latest observations remain independently refreshable; identity changes, late responses and pinned reload fail closed. Offline component/hook regression, not browser acceptance.');

// Click the real focus ReadingLink, then inspect the destination page's return
// link. This checks route state as well as the URL that survives a reload.
const routeCalls = [];
const readingContext = { workspace: homeWorkspace, scrollTop: 412, expandedSections: ['saved-detail'], topicGroup: 'macro', focusLabel: '10Y 实际利率 →', locationSearch: homeSearch };
const routedPanels = loader({
  '@/adapters/apiClient': { fetchJson() { throw new Error('navigation test forbids network'); } },
  'react-router-dom': { Link: () => null, useNavigate: () => (...args) => routeCalls.push(args) },
  './goldReadingNavigation': { captureGoldReadingContext: () => readingContext },
}, { window: { location: { search: homeSearch } } })('@/components/gold-workspace/ResearchWorkbenchPanels');
const focusedRead = { ...selectedFocus.props.read, data: workbenchAdapter.normalizeResearchWorkbench(capture.frozen.body, homeSelection) };
const focusTree = routedPanels.WorkbenchFocus({ read: focusedRead, workspace: homeWorkspace, selection: homeSelection, search: homeSearch });
const factorLink = homeNodes(focusTree).find(n => n.type?.name === 'ReadingLink' && n.props.href.endsWith('#factor-real'));
const anchor = factorLink.type(factorLink.props);
let prevented = false;
anchor.props.onClick({ button: 0, preventDefault: () => { prevented = true; }, currentTarget: { textContent: readingContext.focusLabel } });
assert.equal(prevented, true);
assert.equal(routeCalls[0][0], `/dashboard${homeSearch}`);
assert.equal(routeCalls[0][1].replace, true);
assert.equal(routeCalls[0][1].state.goldWorkspaceResult, readingContext);
const target = new URL(routeCalls[1][0], 'http://localhost');
assert.equal(target.pathname, '/dashboard/analysis'); assert.equal(target.hash, '#factor-real');
assert.equal(target.searchParams.get('factor'), 'real');
assert.equal(target.searchParams.get('snapshot_id'), homeSelection.snapshotId);
assert.equal(target.searchParams.get('run_id'), homeSelection.runId);
assert.equal(target.searchParams.get('research_version'), null);
assert.deepEqual(target.searchParams.getAll('filter'), ['a b', 'c']);
assert.equal(routeCalls[1][1].state.workbenchReturn.search, homeSearch);
assert.equal(routeCalls[1][1].state.workbenchReturn.context, readingContext);
// Native new-tab/modifier navigation must preserve this same exact URL.
anchor.props.onClick({ button: 0, ctrlKey: true, preventDefault: () => assert.fail('native navigation intercepted') });
assert.equal(routeCalls.length, 2);
const completeUrl = routedPanels.workbenchReadingHref(`${homeSearch}&factor=old-factor`, homeSelection);
assert.equal(new URL(completeUrl, 'http://localhost').searchParams.has('factor'), false);

let readingLocation = { pathname: target.pathname, search: target.search, hash: target.hash, state: routeCalls[1][1].state };
let readingWorkspaceEnabled;
const readingRunner = hookRunner('@/components/gold-workspace/GoldWorkspaceResearchPage', 'GoldWorkspaceResearchPage', {
  'react-router-dom': { Link: () => null, useNavigate: () => () => {}, useLocation: () => readingLocation },
  '@/adapters/apiClient': { fetchJson() { throw new Error('unexpected live read'); } },
  '@/hooks/useGoldWorkspace': { useGoldWorkspace(enabled) { readingWorkspaceEnabled = enabled; return { data: null, loading: false, error: null }; } },
  '@/hooks/useResearchWorkbench': { useResearchWorkbench(selection) {
    assert.equal(selection.snapshotId, homeSelection.snapshotId); assert.equal(selection.runId, homeSelection.runId);
    return focusedRead;
  } },
});
const readingTree = readingRunner.render({ frozenReading: null });
const returnLink = homeNodes(readingTree).find(n => n.props?.children === '返回首页');
assert.equal(readingWorkspaceEnabled, false);
assert.equal(returnLink.props.to, `/dashboard${homeSearch}`);
assert.equal(returnLink.props.state.goldWorkspaceResult, readingContext);
readingLocation = { ...readingLocation, state: null };
const reloadedReading = readingRunner.render({ frozenReading: null });
assert.equal(readingWorkspaceEnabled, false, 'analysis reload continues exact frozen reads');
const reloadedReturn = new URL(homeNodes(reloadedReading).find(n => n.props?.children === '返回首页').props.to, 'http://localhost');
assert.equal(reloadedReturn.searchParams.get('snapshot_id'), homeSelection.snapshotId, 'reload without router state remains pinned');
readingRunner.unmount();
console.log('Homepage focus navigation PASS: actual click carries exact snapshot/run/version, original repeated search and reading context; return restores context, native links survive and reload remains pinned.');

// Observation-only navigation must restore reading position without pinning
// an unavailable research identity or disabling future observations.
routeCalls.length = 0;
const observationWorkspace = { ...homeWorkspace, research: { ...homeWorkspace.research, status: 'unavailable', snapshot_id: null, run_id: null, research_identity: null } };
const observationFocus = routedPanels.WorkbenchFocus({ read: { ...focusedRead, data: null }, workspace: observationWorkspace, selection: { mode: 'observation' }, search: homeSearch });
const observationLink = homeNodes(observationFocus).find(n => n.type?.name === 'ReadingLink');
observationLink.type(observationLink.props).props.onClick({ button: 0, preventDefault() {}, currentTarget: { textContent: '查看完整 23 因素' } });
assert.equal(routeCalls[0][1].state.goldWorkspaceResult, undefined);
assert.equal(routeCalls[0][1].state.workbenchObservationReturn, readingContext);
assert.equal(routeCalls[1][1].state.workbenchReturn.context, null);
assert.equal(routeCalls[1][1].state.workbenchReturn.observationContext, readingContext);
const observationTarget = new URL(routeCalls[1][0], 'http://localhost');
const observationReading = hookRunner('@/components/gold-workspace/GoldWorkspaceResearchPage', 'GoldWorkspaceResearchPage', {
  'react-router-dom': { Link: () => null, useNavigate: () => () => {}, useLocation: () => ({ pathname: observationTarget.pathname, search: observationTarget.search, hash: observationTarget.hash, state: routeCalls[1][1].state }) },
  '@/adapters/apiClient': { fetchJson() { throw new Error('unexpected live read'); } },
  '@/hooks/useGoldWorkspace': { useGoldWorkspace(enabled) { assert.equal(enabled, false); return { data: observationWorkspace, loading: false, error: null }; } },
  '@/hooks/useResearchWorkbench': { useResearchWorkbench(selection) { assert.equal(selection.mode, 'observation'); return { ...focusedRead, data: null }; } },
});
const observationReadingTree = observationReading.render({ frozenReading: null });
const observationReturnLink = homeNodes(observationReadingTree).find(n => n.props?.children === '返回首页');
assert.equal(observationReturnLink.props.to, `/dashboard${homeSearch}`);
assert.equal(observationReturnLink.props.state.goldWorkspaceResult, undefined);
assert.equal(observationReturnLink.props.state.workbenchObservationReturn, readingContext);
observationReading.unmount();
console.log('Observation navigation PASS: missing research identity returns to live observation, preserves reading context separately, never creates a frozen workspace.');

await import("./check-home-prototype.mjs");
