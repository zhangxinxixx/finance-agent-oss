import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { loader, React, renderToStaticMarkup } from "./strategy-test-harness.mjs";
import { cmeFixture, cmeOverviewFixture } from "./cme-options-test-fixtures.mjs";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const source = (relativePath) => readFileSync(join(root, relativePath), "utf8");
const adapter = source("src/adapters/cmeOptions.ts");
const hook = source("src/hooks/useCMEOptionsDecision.ts");
const page = source("src/pages/CMEOptionsPage.tsx");
const workspace = source("src/components/cme-options/CMEOptionsDecisionWorkspace.tsx");
const chainTabs = source("src/components/cme-options/CMEV338ChainTabs.tsx");
const validationTabs = source("src/components/cme-options/CMEV338ValidationTabs.tsx");
const sections = source("src/components/cme-options/CMEOptionsPageSections.tsx");
const overview = source("src/components/cme-options/CMEOptionsOverviewGrid.tsx");
const chart = source("src/components/cme-options/CMEOptionsStructureChartPanel.tsx");
const pageData = source("src/hooks/useCMEOptionsPageData.ts");
const rightColumn = source("src/components/cme-options/CMEOptionsRightColumn.tsx");
const format = source("src/components/cme-options/cmeOptionsFormat.ts");

assert.match(adapter, /CME_OPTIONS_DECISION_PATH = "\/api\/options\/decision"/, "decision adapter must use the stable API endpoint");
assert.match(adapter, /schema_version !== "cme_options_decision\.v1"/, "decision adapter must validate the schema version");
assert.match(adapter, /fetchCMEOptionsDecision/, "decision adapter must export a dedicated fetcher");
assert.doesNotMatch(adapter, /loadMockCMEOptions\(\).*decision/s, "decision request must not fall back to snapshot mock data");
assert.match(hook, /fetchCMEOptionsDecision\(date\b/, "decision hook must be date-driven");
assert.match(pageData, /refreshDecision\(\)/, "page refresh must also refresh decision data");
assert.match(page, /CMEV338StructureTab/, "v3.3.8 CME page must render the full-chain structure workspace");
assert.doesNotMatch(page, /Snapshot Deep Analysis/, "overview must not append the legacy snapshot overview after the decision workspace");
assert.match(page, /CME_V338_CHAIN_TABS/, "v3.3.8 CME page must expose the dual-group full-chain navigation tabs");
assert.match(sections, /activeTab === "overview" \|\| activeTab === "snapshot-overview"/, "snapshot overview tab must render the complete legacy overview grid");
assert.match(sections, /cme-options-tab-grid--left-rail/, "detail tabs must use the shared responsive layout");
assert.match(workspace, /oi_by_expiry/, "decision workspace must render OI expiry data");
assert.match(workspace, /key_levels/, "decision workspace must render backend key levels");
assert.match(workspace, /gamma_profile/, "decision workspace must render the backend Gamma Profile");
assert.match(workspace, /intraday_strategy/, "decision workspace must render backend intraday strategy");
assert.match(workspace, /swing_strategy/, "decision workspace must render backend swing strategy");
assert.match(workspace, /translateDecisionText/, "decision workspace must localize backend decision prose");
assert.doesNotMatch(workspace, />Call\s*</, "decision workspace must not expose English Call labels");
assert.doesNotMatch(workspace, />Put\s*</, "decision workspace must not expose English Put labels");
assert.match(chainTabs, /decision\?\.gamma_summary/, "v3.3.8 CME chain/GEX tabs must fall back to the decision read model gamma summary");
assert.match(chainTabs, /formatCompactNumber\(netGex/, "v3.3.8 CME net GEX must use a readable compact scale");
assert.match(validationTabs, /snapshot\.source_trace \?\? decision\?\.source_refs/, "v3.3.8 quality verification tab must surface backend source trace records");
assert.match(overview, /decision\.presentation\?\.overview/, "overview must consume the stored decision variant projection");
assert.doesNotMatch(overview, /summarizeDecision|buildAnalystReadout|buildValueRows|buildCMEReportHighlights/, "overview must not infer business explanations in the browser");
assert.match(rightColumn, /summarizeDecision\(decision\)/, "detail rail must fall back to the backend decision read model");
assert.match(format, /export function formatCompactNumber/, "options metrics must share unit-aware compact formatting");
assert.doesNotMatch(page, /wallScores\.length === 0/, "missing wall rows must degrade the wall tab instead of blanking the whole page");
assert.match(chart, /持仓集中区 \(OI\)/, "snapshot overview must place the Call/Put OI concentration butterfly chart on the first screen");
assert.match(chart, /增减仓结构 \(ΔOI\)/, "snapshot overview must provide an independent ΔOI toggle");
assert.match(chart, /cme-oi-butterfly-track/, "snapshot overview butterfly bars must use dedicated 100%-width tracks");
assert.match(overview, /结构读盘结论/, "snapshot overview must condense analyst readout into a first-screen summary line");
assert.equal((sections.match(/<PriceLadder/g) ?? []).length, 1, "PriceLadder must appear exclusively in the wall-map tab without duplicating in gex-gamma");
assert.ok(
  sections.indexOf("<StructureDecisionPanel decision={decision} />") < sections.indexOf("<IVSkewTable snapshot={snapshot}"),
  "scenario tab must place 3-path decision scenarios ahead of IV Skew supporting evidence",
);
assert.doesNotMatch(sections, /<ResearchDetails[^>]*>\s*<SourceTracePanel/, "data-trace tab must render SourceTracePanel directly on the first screen");

const load = loader();
const snapshot = await loader({
  "@/adapters/apiClient": { fetchJson: async () => structuredClone(cmeFixture(true)) },
})("@/adapters/cmeOptions").fetchCMEOptionsData();
const decisionFixture = await loader({
  "@/adapters/apiClient": {
    fetchJson: async () => ({
      schema_version: "cme_options_decision.v1",
      presentation: { version: "cme-presentation.v2", overview: cmeOverviewFixture("合成预生成决策解释") },
      status: "available",
      meta: {
        current_trade_date: "2026-10-13",
        previous_trade_date: "2026-10-12",
        product: "OG",
        lookback_days: 1,
        comparison_status: "available",
      },
      price_context: {
        report_p0: 4000,
        live_p0: 4005,
        basis_status: "unvalidated",
        live_price_status: "available",
        live_price_freshness_seconds: 15,
      },
      gamma_summary: {
        regime: "negative_gamma",
        gamma_zero: 4000,
        net_gex: -150000000,
        method: "linear_interpolation",
        flip_band: { lower: 3990, upper: 4010, step: 5 },
      },
      oi_summary: {
        total: { current: 200, delta: 3, pct_change: 1.5 },
        call: { current: 120, delta: -12, pct_change: -9.1 },
        put: { current: 80, delta: 15, pct_change: 23.0 },
      },
      oi_by_expiry: [
        {
          expiry: "OCT26",
          total: { current: 200, delta: 3, pct_change: 1.5 },
          call: { current: 120, delta: -12, pct_change: -9.1 },
          put: { current: 80, delta: 15, pct_change: 23.0 },
        },
      ],
      nearby_large_oi_levels: [
        {
          expiry: "OCT26",
          strike: 4100,
          call_oi: 120,
          put_oi: 20,
          total_oi: 140,
          total_oi_change: -12,
          dominant_side: "CALL",
        },
        {
          expiry: "OCT26",
          strike: 3900,
          call_oi: 10,
          put_oi: 80,
          total_oi: 90,
          total_oi_change: 15,
          dominant_side: "PUT",
        },
      ],
      large_oi_levels: [],
      oi_change_rankings: {
        largest_increases: [{ expiry: "OCT26", strike: 3900, option_type: "PUT", current_oi: 80, delta: 15 }],
        largest_decreases: [{ expiry: "OCT26", strike: 4100, option_type: "CALL", current_oi: 120, delta: -12 }],
      },
      pnt_summary: {
        pnt_totals: { call: 0, put: 2, total: 2 },
        block_totals: { call: 0, put: 0, total: 0 },
        totals: { call: 0, put: 2, total: 2 },
        block_coverage_status: "observed",
      },
      roll_summary: { status: "available", items: [] },
      structure_summary: {
        label: "负伽马观察",
        summary: "隔离测试结构摘要",
        gamma_zero_relation: "at",
        net_gex_change: 1000000,
        repair_detected: true,
        trend_confirmed: false,
        trend_launch_watch: true,
        execution_scope: "gc_report_only",
      },
      intent_summary: { type: "defensive_hedge", wording: "防守对冲", confidence: 0.65 },
      scenario_paths: [
        { path_id: "main", label: "主路径", status: "active", triggers: ["站稳 4000"], targets: [4050, 4100], invalidation: ["跌破 3900"], execution_scope: "gc_report_only" },
        { path_id: "alt", label: "备选路径", status: "watch", triggers: ["受阻 4050"], targets: [3950], invalidation: ["突破 4100"], execution_scope: "gc_report_only" },
        { path_id: "fail", label: "失败路径", status: "watch", triggers: ["失守 3900"], targets: [3850], invalidation: ["收回 3950"], execution_scope: "gc_report_only" },
      ],
      intraday_strategy: {
        status: "available",
        summary: "等待 4000 锚点确认",
        risk_notes: ["基差未验证"],
        long_setup: { triggers: ["突破 4010"], targets: [4050], invalidation: ["跌破 3990"] },
        short_setup: { triggers: ["跌破 3990"], targets: [3900], invalidation: ["站回 4010"] },
      },
      swing_strategy: {
        status: "partial",
        summary: "中期区间震荡",
        risk_notes: ["需连续样本校准"],
      },
      gamma_profile: { scope: "OCT26", price_grid: [3900, 4000, 4100], net_gex_values: [-80, 0, 130] },
      key_levels: [
        { role: "primary_resistance", dynamic_role: "primary_resistance", structural_role_at_report: "primary_resistance", strike: 4100, strength: 2.5, distance_pct: 2.5, evidence: ["看涨墙"], invalidation: ["放量突破 4100"] },
      ],
      data_quality: { cme_status: ["FINAL"], warnings: ["隔离合成决策提示"] },
      source_refs: [{ name: "合成源", trade_date: "2026-10-13", snapshot_id: "synthetic-2026-10-13", status: "ok" }],
    }),
  },
})("@/adapters/cmeOptions").fetchCMEOptionsDecision("2026-10-13");

const { CMEOptionsDecisionWorkspace } = load("@/components/cme-options/CMEOptionsDecisionWorkspace");
const { renderCMEOptionsTabContent } = load("@/components/cme-options/CMEOptionsPageSections");

const decisionHtml = renderToStaticMarkup(
  React.createElement(CMEOptionsDecisionWorkspace, { decision: decisionFixture, isLoading: false, error: null }),
);
assert.match(decisionHtml, /结构修复、机构意图与三路径/, "overview must render 3-path structure panel on first screen");
assert.match(decisionHtml, /主路径[\s\S]*备选路径[\s\S]*失败路径/, "all 3 paths (main/alt/fail) and their invalidation conditions must be visible on first screen");
assert.match(decisionHtml, /关键 OI 战区/, "key OI warzone must be visible on first screen in overview");
assert.match(decisionHtml, /cme-decision-oi-split/, "key OI warzone must include inline Call/Put proportion bars");
assert.doesNotMatch(decisionHtml, /<span class="cme-options-surface-title">近期最大增减仓<\/span>/, "secondary OI rankings table must stay collapsed by default");

const structureHtml = renderToStaticMarkup(
  renderCMEOptionsTabContent({ snapshot, activeTab: "snapshot-overview", wallScores: snapshot.wall_scores, selectedExpiry: undefined, decision: decisionFixture }),
);
assert.match(structureHtml, /持仓集中区 \(OI\)/, "snapshot-overview must render OI butterfly chart on first screen");
assert.match(structureHtml, /增减仓结构 \(ΔOI\)/, "snapshot-overview must render ΔOI switch on first screen");
assert.match(structureHtml, /结构读盘结论/, "snapshot-overview must render 1-line analyst readout summary on first screen");
assert.match(structureHtml, /风险提示（全部）/, "snapshot-overview must keep all risk and quality warnings visible on first screen");

const gammaHtml = renderToStaticMarkup(
  renderCMEOptionsTabContent({ snapshot, activeTab: "gex-gamma", wallScores: snapshot.wall_scores, selectedExpiry: undefined, decision: decisionFixture }),
);
assert.match(gammaHtml, /模型净伽马敞口曲线（NetGEX Profile）/, "gex-gamma must render NetGEX profile on first screen");
assert.doesNotMatch(gammaHtml, /价格层级/, "gex-gamma must not duplicate PriceLadder from wall-map");

const wallHtml = renderToStaticMarkup(
  renderCMEOptionsTabContent({ snapshot, activeTab: "wall-map", wallScores: snapshot.wall_scores, selectedExpiry: undefined, decision: decisionFixture }),
);
assert.match(wallHtml, /价格层级/, "wall-map must render PriceLadder on first screen");

const scenarioHtml = renderToStaticMarkup(
  renderCMEOptionsTabContent({ snapshot, activeTab: "scenario", wallScores: snapshot.wall_scores, selectedExpiry: undefined, decision: decisionFixture }),
);
assert.ok(
  scenarioHtml.indexOf("结构修复、机构意图与三路径") < scenarioHtml.indexOf("波动率偏斜 / 尾部风险"),
  "scenario tab must render 3-path decision scenarios above IV Skew supporting evidence",
);

const traceHtml = renderToStaticMarkup(
  renderCMEOptionsTabContent({ snapshot, activeTab: "data-trace", wallScores: snapshot.wall_scores, selectedExpiry: undefined, decision: decisionFixture }),
);
assert.match(traceHtml, /数据溯源与质量对账核验/, "data-trace tab must render trace & reconciliation summary on first screen");
assert.match(traceHtml, /synthetic-only/, "data-trace tab must render SourceTracePanel records directly on first screen without being hidden inside closed ResearchDetails");

console.log("CME Options decision frontend contract OK (all 6 tabs verified)");
