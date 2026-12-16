import assert from "node:assert/strict";
import { hookRunner, loader, React, renderToStaticMarkup, tick } from "./strategy-test-harness.mjs";

const load = loader({
  "react-router-dom": { Link: ({ to, children }) => React.createElement("a", { href: to }, children) },
  "@/adapters/apiClient": { fetchJson() { throw new Error("network forbidden"); } },
});
const { MarketOddsSummary } = load("@/components/market-monitor/MarketOddsSummary");
const { oddsAgeDays, oddsSnapshotDate, topOddsItems, oddsSourceLabel } = load("@/components/market-monitor/marketOddsQuality");
const { MarketOddsMatrix } = load("@/components/reports/ReportMarketOddsMatrix");
const comparisonProof = ["same_underlying", "same_event_type", "same_predicate", "same_target_value", "same_target_unit", "same_probability_semantics", "same_horizon_start", "same_horizon_end", "observation_time_within_limit"];

const item = (id, probability, over = {}) => ({
  item_id: id, panel_id: "p", asset: "XAU", outcome_label: `事件${id}`, predicate: "touch_above", probability,
  probability_raw: "", probability_semantics: "ever_touch_before_horizon", horizon_end: "2026-12-31", extraction_status: "accepted",
  page_no: 1, figure_id: "figure-1", ocr_text: "工程样本原图读数", source_refs: [], evidence_refs: [],
  analysis_eligible: true, freshness_status: "fresh", ...over,
});
const evidence = (over = {}) => ({
  article_id: "sample-article", report_id: "sample-report", trade_date: "2026-07-30", as_of: "2026-07-30T00:00:00Z", source_role: "supplemental_source",
  source_verification_status: "single_source", extraction_status: "accepted", panel_count: 2,
  groups: [{ group_key: "a", label: "A", items: [item("1", 0.2), item("2", 0.9), item("3", 0.5, { extraction_status: "needs_review" })] },
           { group_key: "b", label: "B", items: [item("4", 0.6), item("5", 0.1), item("6", 0.3), item("7", 0.4), item("8", 0.7)] }],
  interpretation: {}, internal_comparisons: [], evidence_items: [], parser_version: "v", feature_schema_version: "v", ...over,
});

const top = topOddsItems(evidence());
assert.deepEqual(Array.from(top, i => i.item_id), ["2", "8", "4", "7", "6"], "前 5 项按概率降序且排除待复核");
assert.ok(!top.some(i => i.extraction_status === "needs_review"));

const now = Date.parse("2026-10-25T00:00:00Z");
assert.equal(oddsAgeDays(evidence(), now), 87);
const stale = renderToStaticMarkup(React.createElement(MarketOddsSummary, { evidence: evidence(), now }));
assert.match(stale, /data-testid="odds-stale"/);
assert.match(stale, /外部事件赔率 · 历史快照/);
assert.doesNotMatch(stale, /当前在定价什么/);
assert.match(stale, /距今 87 天，仅作历史参考/);
assert.match(stale, /暂无同事件、同定义的系统观点对照/);
assert.match(stale, /不显示“变化”/);
assert.equal((stale.match(/data-testid="odds-top-item"/g) ?? []).length, 5);
assert.match(stale, /不可相加或合成方向/);
assert.match(stale, /不可相互比较胜算/);
assert.match(stale, /单一来源 · 未独立交叉核验/);
assert.match(stale, /XAU/);
assert.match(stale, /截至 2026-12-31/);
assert.match(stale, /后端未返回已验收的结构解读/);
assert.doesNotMatch(stale, /应涨|应跌|建议入场/);

const zeroProbability = renderToStaticMarkup(React.createElement(MarketOddsSummary, {
  evidence: evidence({
    groups: [{ group_key: "zero", label: "Zero", items: [item("0", 0)] }],
  }),
  now,
}));
assert.match(zeroProbability, /style="width:0%"/);
assert.doesNotMatch(zeroProbability, /style="width:2%"/);

const fresh = renderToStaticMarkup(React.createElement(MarketOddsSummary, { evidence: evidence({ as_of: "2026-10-24T00:00:00Z", trade_date: "2026-10-24",
  groups: evidence().groups.map(group => ({ ...group, items: group.items.filter(row => row.extraction_status === "accepted") })),
  analysis_context: { source: "accepted_agent_analysis", quality_status: "accepted", structure_summary: "后端结构解读", gold_implication: "x", confirmation_variables: [] },
  internal_comparisons: [{ comparison_status: "conflicts", reason_codes: comparisonProof, observation_gap_hours: 1, external_probability: 0.6, internal_probability: 0.3, probability_gap: 0.3, aggregation_allowed: false, external_item_id: "4", internal_event_id: "e" }] }), now }));
assert.doesNotMatch(fresh, /odds-stale/);
assert.match(fresh, /后端结构解读/);
assert.match(fresh, /冲突 1/);
assert.match(fresh, /差 30\.0pp/);
assert.doesNotMatch(fresh, /暂无同事件/);

for (const over of [
  { probability: -0.01 }, { probability: 1.01 }, { probability: NaN }, { probability: Infinity }, { probability: "0.5" },
  { extraction_status: "rejected" }, { extraction_status: "unknown" }, { extraction_status: undefined },
  { page_no: null }, { figure_id: "" }, { ocr_text: "" }, { horizon_end: "2026-02-30" }, { probability_semantics: "" },
]) {
  const invalid = evidence({ groups: [{ group_key: "invalid", label: "Invalid", items: [item("bad", .6, over)] }] });
  assert.equal(topOddsItems(invalid).length, 0, `不合格条目不能进入摘要: ${JSON.stringify(over)}`);
}
for (const over of [
  { extraction_status: "needs_review" }, { extraction_status: "rejected" }, { extraction_status: undefined },
  { source_verification_status: "conflicted" }, { source_verification_status: "verified" }, { source_verification_status: undefined },
  { article_id: null }, { report_id: null }, { source_role: "unknown" },
]) {
  const invalid = evidence(over);
  assert.equal(topOddsItems(invalid).length, 0);
  const html = renderToStaticMarkup(React.createElement(MarketOddsSummary, { evidence: invalid, now }));
  assert.match(html, /只读待核验/);
  assert.doesNotMatch(html, /data-testid="odds-top-item"|冲突 1|支持 1/);
}
assert.equal(topOddsItems(evidence({ source_verification_status: "multi_source_supported" })).length, 5);
assert.equal(oddsSourceLabel("multi_source_supported"), "多源支持");

for (const [over, status] of [
  [{ as_of: "", trade_date: "2026-10-24" }, "missing"],
  [{ as_of: null, trade_date: null }, "missing"],
  [{ as_of: "not-a-date" }, "invalid"],
  [{ as_of: "2026-02-30T00:00:00Z", trade_date: "2026-02-30" }, "invalid"],
  [{ as_of: "2026-10-24T00:00:00", trade_date: "2026-10-24" }, "invalid"],
  [{ as_of: "2026-10-24T00:00:00Z", trade_date: "2026-10-23" }, "invalid"],
  [{ as_of: "2026-10-26T00:00:00Z", trade_date: "2026-10-26" }, "future"],
]) {
  const invalid = evidence(over);
  assert.equal(oddsSnapshotDate(invalid, now).status, status);
  assert.equal(oddsAgeDays(invalid, now), null);
  const html = renderToStaticMarkup(React.createElement(MarketOddsSummary, { evidence: invalid, now }));
  assert.match(html, /日期未核验/);
  assert.doesNotMatch(html, /外部事件赔率 · (最新|近期)|data-testid="odds-top-item"/);
}
const recent = evidence({ as_of: "2026-10-24T00:00:00Z", trade_date: "2026-10-24" });
const compared = { comparison_status: "supports", external_item_id: "2", internal_event_id: "internal", external_probability: .9, internal_probability: .85, probability_gap: .05, aggregation_allowed: false, reason_codes: comparisonProof, observation_gap_hours: 1 };
for (const invalidComparison of [{ ...compared, external_item_id: "unqualified" }, { ...compared, external_probability: 1.5 }, { ...compared, probability_gap: NaN }, { ...compared, aggregation_allowed: true }, { ...compared, reason_codes: [] }, { ...compared, internal_probability: .1 }, { ...compared, observation_gap_hours: 48 }]) {
  const html = renderToStaticMarkup(React.createElement(MarketOddsSummary, { evidence: { ...recent, internal_comparisons: [invalidComparison] }, now }));
  assert.match(html, /odds-no-comparison/);
}
const missingEligibility = evidence({ ...recent, groups: [{ group_key: "a", label: "A", items: [item("2", .9, { analysis_eligible: undefined })] }], internal_comparisons: [compared] });
assert.match(renderToStaticMarkup(React.createElement(MarketOddsSummary, { evidence: missingEligibility, now })), /odds-no-comparison/);
assert.equal(oddsSnapshotDate(evidence({ as_of: "2026-10-22T00:00:00Z", trade_date: "2026-10-22" }), now).status, "recent");
assert.equal(oddsSnapshotDate(evidence({ as_of: "2026-10-21T23:59:59Z", trade_date: "2026-10-21" }), now).status, "stale");

const mixed = evidence({ ...recent, analysis_context: { source: "accepted_agent_analysis", quality_status: "accepted", structure_summary: "不应展示的完整分析", gold_implication: "x", confirmation_variables: [] } });
const mixedHtml = renderToStaticMarkup(React.createElement(MarketOddsSummary, { evidence: mixed, now }));
assert.match(mixedHtml, /已返回结构解读，但快照或条目资格不足/);
assert.doesNotMatch(mixedHtml, /不应展示的完整分析|后端未返回已验收/);
const matrixZero = renderToStaticMarkup(React.createElement(MarketOddsMatrix, { evidence: evidence({ groups: [{ group_key: "zero", label: "Zero", items: [item("zero", 0)] }] }) }));
assert.match(matrixZero, /style="width:0%"/);
assert.doesNotMatch(matrixZero, /style="width:2%"/);
assert.equal(topOddsItems(evidence({ groups: [{ group_key: "timed", label: "Timed", items: [item("timed", .2, { horizon_end: "2026-12-31T00:00:00Z" })] }] })).length, 1);

assert.doesNotThrow(() => renderToStaticMarkup(React.createElement(MarketOddsMatrix, { evidence: evidence({ trade_date: null, as_of: null }), now })));
const missingDateMatrix = renderToStaticMarkup(React.createElement(MarketOddsMatrix, { evidence: evidence({ trade_date: null, as_of: null }), now }));
assert.match(missingDateMatrix, /日期未提供/);

const invalidMatrix = renderToStaticMarkup(React.createElement(MarketOddsMatrix, {
  evidence: evidence({ groups: [{ group_key: "invalid", label: "Invalid", items: [item("invalid", 1.5, { extraction_status: "unknown" })] }] }), now,
}));
assert.doesNotMatch(invalidMatrix, /识别通过|全部通过|150%|style="width:150%"/);
assert.match(invalidMatrix, /概率未核验|未核验/);

const fullyQualified = evidence({
  ...recent,
  groups: evidence().groups.map(group => ({ ...group, items: group.items.filter(row => row.extraction_status === "accepted") })),
  internal_comparisons: [compared],
  analysis_context: { source: "accepted_agent_analysis", quality_status: "accepted", structure_summary: "不应在历史矩阵显示", gold_implication: "x", confirmation_variables: [] },
});
const qualifiedMatrix = renderToStaticMarkup(React.createElement(MarketOddsMatrix, { evidence: fullyQualified, now }));
assert.match(qualifiedMatrix, /1 项已核验可比/);
assert.match(qualifiedMatrix, /支持/);
const invalidComparisonMatrix = renderToStaticMarkup(React.createElement(MarketOddsMatrix, {
  evidence: { ...fullyQualified, internal_comparisons: [{ ...compared, external_item_id: "unqualified" }] }, now,
}));
assert.doesNotMatch(invalidComparisonMatrix, /完全可比|>支持<\/span>|>冲突<\/span>/);
assert.match(invalidComparisonMatrix, /内部模型对照未通过/);
const staleAnalysisMatrix = renderToStaticMarkup(React.createElement(MarketOddsMatrix, {
  evidence: { ...fullyQualified, as_of: "2026-07-30T00:00:00Z", trade_date: "2026-07-30" }, now,
}));
assert.doesNotMatch(staleAnalysisMatrix, /分析已验收|不应在历史矩阵显示/);
assert.match(staleAnalysisMatrix, /暂不展示|历史快照/);

const fallbackMatrix = renderToStaticMarkup(React.createElement(MarketOddsMatrix, {
  evidence: { ...fullyQualified, analysis_context: { source: "deterministic_fallback", quality_status: "unavailable", structure_summary: "未资格结构原文", gold_implication: "未资格含义原文", confirmation_variables: [] } }, now,
}));
assert.doesNotMatch(fallbackMatrix, /未资格结构原文|未资格含义原文|分析已验收/);
assert.match(fallbackMatrix, /暂不展示|未通过当前快照/);

const latest = evidence();
const archive = evidence({ trade_date: "2026-07-28", article_id: "archived-article" });
let historyFails = true;
let archivedResponse = archive;
const section = hookRunner("@/components/market-monitor/MarketOddsSection", "MarketOddsSection", {
  "@/adapters/marketMonitor": {
    fetchLatestExternalMarketOdds: async () => latest,
    fetchExternalMarketOddsHistory: async () => {
      if (historyFails) throw new Error("catalog unavailable");
      return { items: [latest, archive] };
    },
    fetchExternalMarketOddsSnapshot: async (day, id) => {
      assert.equal(day, archive.trade_date);
      assert.equal(id, archive.article_id);
      return archivedResponse;
    },
  },
  "./MarketOddsSummary": { MarketOddsSummary: ({ evidence }) => `摘要文章 ${evidence.article_id}` },
  "@/components/reports/ReportMarketOddsMatrix": { MarketOddsMatrix: ({ evidence }) => `矩阵文章 ${evidence.article_id}` },
});
function controls(node, tag) {
  if (!React.isValidElement(node)) return [];
  return node.type === tag ? [node] : React.Children.toArray(node.props.children).flatMap(child => controls(child, tag));
}
async function settled() {
  section.flush();
  await tick();
  return section.flush();
}
section.render();
let tree = await settled();
const failedCatalog = renderToStaticMarkup(tree);
assert.match(failedCatalog, /历史快照目录加载失败/);
assert.match(failedCatalog, /摘要文章 sample-article/);
historyFails = false;
controls(tree, "button").find(button => button.props.children.includes("刷新赔率")).props.onClick();
tree = await settled();
assert.doesNotMatch(renderToStaticMarkup(tree), /历史快照目录加载失败/);
for (const mismatch of [{ article_id: "wrong-article" }, { trade_date: latest.trade_date }]) {
  archivedResponse = { ...archive, ...mismatch };
  controls(tree, "select")[0].props.onChange({ target: { value: `${archive.trade_date}::${archive.article_id}` } });
  tree = await settled();
  const mismatched = renderToStaticMarkup(tree);
  assert.match(mismatched, /快照身份不匹配/);
  assert.doesNotMatch(mismatched, /摘要文章|矩阵文章/);
}
archivedResponse = archive;
controls(tree, "button").find(button => Array.isArray(button.props.children) && button.props.children.includes("刷新赔率")).props.onClick();
tree = await settled();
assert.match(renderToStaticMarkup(tree), /矩阵文章 archived-article/);
section.unmount();

console.log("Market odds readability: source/quality gates, strict dates, probability bounds, historical reading, zero bars and qualified comparisons passed.");
