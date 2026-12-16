import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { loader, React, renderToStaticMarkup } from "./strategy-test-harness.mjs";

const root = dirname(fileURLToPath(import.meta.url));
const read = (relativePath) => readFileSync(join(root, "..", relativePath), "utf8");

const load = loader();
const { factorFreshnessCensus } = load("@/features/dashboard/factorFreshness");
const { reportEditionStamp } = load("@/components/reports/reportListMeta");
const { knowledgeCatalogEmpty } = load("@/components/knowledge/knowledgeEmptyState");
const { readEventEvidenceCounts } = load("@/components/event-flow/eventEvidenceCounts");

const census = factorFreshnessCensus([
  { value: 2.8, status: "stale" },
  { value: 4.93, status: "fresh" },
  { value: null, status: "unavailable" },
]);
assert.equal(census.valued, 2);
assert.equal(census.fresh, 1);
assert.equal(census.stale, 1);
assert.equal(census.total, 3);

const stamped = reportEditionStamp({
  analysis_cutoff: "2026-12-11T16:32:34Z",
  generated_at: "2026-12-11T16:40:01Z",
  bulletin_phase: "FINAL",
});
assert.match(stamped, /^终版 · 截止 /);
assert.match(stamped, / · 生成 /);
assert.equal(stamped.includes("16:32") || stamped.includes("00:32"), true);
assert.equal(reportEditionStamp({ generated_at: "2026-12-11T16:40:01Z" }).startsWith("生成 "), true);
assert.equal(reportEditionStamp({}), "版次时点待核");

assert.equal(knowledgeCatalogEmpty({ status: "unavailable", hasData: false, visibleCount: 0, filtersActive: true, archiveFilePresent: false }), "archive-missing");
assert.equal(knowledgeCatalogEmpty({ status: "available", hasData: false, visibleCount: 0, filtersActive: false, archiveFilePresent: true }), "archive-empty");
assert.equal(knowledgeCatalogEmpty({ status: "unavailable", hasData: false, visibleCount: 0, filtersActive: false, archiveFilePresent: true }), "archive-unavailable");
assert.equal(knowledgeCatalogEmpty({ status: "available", hasData: true, visibleCount: 0, filtersActive: true }), "filter-empty");

const hormuz = readEventEvidenceCounts({ independent_source_count: 1, reference_count: 28, republication_count: null });
assert.equal(hormuz.independentLabel, "1");
assert.equal(hormuz.referenceLabel, "28");
assert.equal(hormuz.republicationLabel, "未知");
assert.equal(readEventEvidenceCounts({}).independentLabel, "待核");
assert.equal(readEventEvidenceCounts({}).referenceLabel, null);

const dashboard = read("src/features/dashboard/DashboardOverview.tsx");
const reportsPage = read("src/pages/ReportsPage.tsx");
const timeline = read("src/components/event-flow/EventFlowTimelinePanel.tsx");
const eventPage = read("src/pages/EventFlowPage.tsx");
const home = loader({
  "react-router-dom": { Link: ({ children }) => children },
  "@/adapters/apiClient": { fetchJson() { throw new Error("Homepage rendering must stay offline"); } },
});
const { FactorAnalysis } = home("@/components/research/FactorAnalysis");
const { normalizeGoldWorkspace } = home("@/adapters/goldWorkspace");
const { DashboardConclusion } = home("@/features/dashboard/DashboardResearch");
const factor = (key, label, value) => ({ key, label, value, unit: "%", source: "treasury_rates", status: "recent", observed_at: "2026-12-10", impact: "neutral" });
const { factors } = normalizeGoldWorkspace({
  schema_version: "gold_workspace.v1", generated_at: "2026-12-11T00:00:00Z", price: { key: "XAUUSD", status: "unavailable" },
  factors: [factor("US10Y", "10Y 名义收益率", 4.93), factor("REAL10Y", "10Y 实际利率", 2.8)],
});
const comparison = renderToStaticMarkup(React.createElement(FactorAnalysis, { factors }));
const cells = Array.from(comparison.matchAll(/<tr>(.*?)<\/tr>/gs), match => match[1].replace(/<[^>]+>/g, ""));
assert.ok(cells.some(line => line.includes("10Y 实际利率") && line.includes("2.80%") && !line.includes("4.93%")));
assert.ok(cells.some(line => line.includes("10Y 名义收益率") && line.includes("4.93%") && !line.includes("2.80%")));
assert.match(comparison, /日变动[\s\S]*周变动[\s\S]*月变动[\s\S]*转多 \/ 转空观察阈值/);
assert.doesNotMatch(comparison, /日周月对比/);
assert.match(dashboard, /新鲜或近期 \{freshness\.fresh\} · 陈旧 \{freshness\.stale\}/);
const noResearch = renderToStaticMarkup(React.createElement(DashboardConclusion, {
  current: { status: "unavailable" }, report: null, archive: {}, failed: false, warnings: [],
}));
assert.match(noResearch, /当期没有可读研究/);
assert.match(noResearch, /历史报告/);
assert.doesNotMatch(noResearch, /暂无可读报告|实时研究快照/);
assert.match(reportsPage, /reportsReturnTo: `\/reports\$\{location\.search\}`, reportSelection: item/);
assert.doesNotMatch(timeline, /Math\.max\(\s*(event|row)\.source_refs/);
assert.match(timeline, /EventEvidenceCounts/);
assert.match(timeline, /最初关联/);
assert.match(read("src/components/event-flow/EventEvidenceCounts.tsx"), /独立来源/);
assert.match(read("src/components/event-flow/EventEvidenceCounts.tsx"), /引用/);
assert.match(read("src/components/event-flow/EventEvidenceCounts.tsx"), /转载/);
assert.match(read("src/adapters/eventFlow.ts"), /independent_source_count: asOptionalCount/);
assert.match(read("src/adapters/eventFlow.ts"), /source_event_id: asString\(item\.source_event_id\)/);
assert.doesNotMatch(eventPage, /authoritativeCitationLabel/);
