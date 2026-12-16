import { loader } from "./strategy-test-harness.mjs";
import assert from "node:assert/strict";
import { existsSync, readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = dirname(fileURLToPath(import.meta.url));

function source(relativePath) {
  return readFileSync(join(__dirname, "..", relativePath), "utf8");
}

function exists(relativePath) {
  return existsSync(join(__dirname, "..", relativePath));
}

function assertIncludes(text, needle, message) {
  assert.ok(text.includes(needle), message);
}

function assertNotIncludes(text, needle, message) {
  assert.ok(!text.includes(needle), message);
}

const dashboardPage = source("src/components/dashboard/DashboardPage.tsx");
const dashboardOverview = source("src/features/dashboard/DashboardOverview.tsx");
const goldWorkspacePanel = source("src/components/gold-workspace/GoldWorkspacePanel.tsx");
const workspaceAdapter = source("src/adapters/goldWorkspace.ts");
const routes = source("src/main.tsx");
const analysisPage = source("src/pages/DashboardAnalysisPage.tsx");
const researchPage = source("src/components/gold-workspace/GoldWorkspaceResearchPage.tsx");
const { mergedWorkspaceDestination } = loader()("@/components/workbenchNavigation");
const strategyPage = source("src/pages/StrategyPage.tsx");
const reportsPage = source("src/pages/ReportsPage.tsx");
const eventTrace = source("src/components/event-flow/EventGoldMainlineTrace.tsx");

for (const componentPath of [
  "src/features/dashboard/DashboardOverview.tsx",
  "src/components/gold-workspace/GoldWorkspacePanel.tsx",
  "src/components/gold-workspace/GoldResearchNarrative.tsx",
  "src/components/gold-workspace/GoldResearchTopics.tsx",
  "src/components/gold-workspace/GoldReadingEvidence.tsx",
  "src/components/event-flow/MainlineTagGroup.tsx",
  "src/components/event-flow/TransmissionChainTagGroup.tsx",
  "src/components/event-flow/MixedDriverSplitCard.tsx",
  "src/components/event-flow/ProcessingTraceLink.tsx",
]) {
  assert.ok(exists(componentPath), `missing Gold v3.3.8 page component ${componentPath}`);
}

assert.match(dashboardPage, /<GoldWorkspacePanel(?:\s|\/)/, "Dashboard must retain the current backend-driven Gold workspace");
assert.match(dashboardPage, /<DashboardOverview(?:\s|\/)/, "Dashboard must render the v3.3.8 DashboardOverview");
assertIncludes(workspaceAdapter, "normalizeResearchIdentity(r.research_identity)", "Gold workspace must preserve backend research identity");
for (const forbidden of ["useGoldMainlines", "fetchGoldMainlines", "mainlineCoverageRows(", "topicRankings("]) {
  assertNotIncludes(dashboardPage, forbidden, `DashboardPage must not recalculate or refetch mainline data: ${forbidden}`);
  assertNotIncludes(dashboardOverview, forbidden, `DashboardOverview must not recalculate or refetch mainline data: ${forbidden}`);
  assertNotIncludes(goldWorkspacePanel, forbidden, `GoldWorkspacePanel must not recalculate or refetch mainline data: ${forbidden}`);
}

for (const [path, anchor] of [["/gold-mainlines", "#research-overview"], ["/oil-geopolitics", "#topic-oil"]]) {
  assertIncludes(routes, `path="${path}" element={<MergedWorkspaceRedirect />}`, `Missing redirect for ${path}`);
  const target = mergedWorkspaceDestination({ pathname: path, search: "?report_id=stored", hash: "" });
  assert.equal(target.pathname, "/dashboard/analysis");
  assert.equal(target.hash, anchor);
  assert.equal(new URLSearchParams(target.search).get("report_id"), "stored");
}
assertIncludes(routes, "<Navigate to={mergedWorkspaceDestination(location)} state={location.state} replace", "Redirect must carry navigation state");
assertIncludes(routes, 'path="/dashboard/analysis" element={lazyPage(<DashboardAnalysisPage />)}', "Merged research target must be registered");
assertIncludes(analysisPage, "<GoldWorkspaceResearchPage", "Merged target must open the research workspace");
for (const required of ["useGoldWorkspace", "<ResearchOverview", "<GoldResearchNarrative", "<GoldReadingEvidence", "<ResearchReportFactors report={report}"]) {
  assertIncludes(researchPage, required, `Merged research must read the stored report and selected topic: ${required}`);
}
for (const forbidden of ["useGoldMainlines", "MainlineRankingTable", "MainlineDetailDrawer", "MainlineEvidenceList"]) {
  assertNotIncludes(researchPage, forbidden, `Generated mainline scaffolding must not substitute for analysis: ${forbidden}`);
}

for (const forbidden of ["useGoldMainlines", "theme_rankings", "war_oil_rate_chain", "driver_conflict"]) {
  assertNotIncludes(strategyPage, forbidden, `StrategyPage must stay on strategy read model and not consume Gold mainline fields: ${forbidden}`);
  assertNotIncludes(reportsPage, forbidden, `ReportsPage must stay render/index focused and not consume Gold mainline fields: ${forbidden}`);
}
for (const forbidden of ["related_news_items", "article_briefs", "useEventFlow", "fetchEventFlow"]) {
  assertNotIncludes(strategyPage, forbidden, `StrategyPage must not directly consume news/EventFlow inputs: ${forbidden}`);
}

for (const required of [
  "<MainlineTagGroup",
  "<TransmissionChainTagGroup",
  "<MixedDriverSplitCard",
  "<ProcessingTraceLink",
]) {
  assertIncludes(eventTrace, required, `EventFlow trace must render ${required}`);
}

console.log("Gold v3 page binding contract OK");
