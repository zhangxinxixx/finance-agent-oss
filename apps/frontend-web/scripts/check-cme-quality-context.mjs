import assert from "node:assert/strict";
import { StaticRouter } from "react-router-dom";
import { readFileSync } from "node:fs";
import { loader, hookRunner, deferred, tick, React, renderToStaticMarkup } from "./strategy-test-harness.mjs";

// Public synthetic responses produced by the real parser → typed → publication → HTTP path.
// Never represents production data; no backend, database, network or clock is used here.
const fixturePath = process.env.CME_QUALITY_FIXTURES ?? new URL("./fixtures/cme-quality-context.json", import.meta.url);
const fixtures = JSON.parse(readFileSync(fixturePath, "utf8")).cases;
class ApiError extends Error { constructor(status) { super("transport failure"); this.status = status; } }
const requests = [];
const api = { ApiError, fetchJson: (url, init) => { const d = deferred(); requests.push({ ...d, url, init }); return d.promise; } };
const load = loader({ "@/adapters/apiClient": api });
const { decodeCMEQuality, fetchCMEQuality, qualityIdentityKey, formatQualityTime } = load("@/adapters/cmeQuality");
const { CMEQualityContext } = load("@/components/cme-options/CMEQualityContext");
const identity = q => ({ snapshot_id: q.snapshot_id, trade_date: q.trade_date, record_kind: q.record_kind });
const html = (data, extra = {}) => renderToStaticMarkup(React.createElement(CMEQualityContext, { state: {
  data, status: data ? "available" : "empty", isRefreshing: false, refreshFailed: false, ...extra,
}, onRetry() {} }));
for (const [name, c] of Object.entries(fixtures)) {
  const q = decodeCMEQuality(c.quality, identity(c.quality));
  const rendered = html(q);
  assert.ok(rendered.includes(q.trade_date), name);
  assert.ok(rendered.includes(q.sources[0].report_date));
  assert.match(rendered, /公告核对/); assert.match(rendered, /月度合计/);
  assert.doesNotMatch(rendered, /当前执行资格未评估|没有执行许可|独立模型资格未提供|snapshot_id/);
  assert.match(rendered, /<details>/); assert.match(rendered, /<summary>/);
}
const base = fixtures.research.quality, id = identity(base);
const before = JSON.stringify(base);
assert.equal(decodeCMEQuality(base, id).total.checks.find(c => c.expected === 0).expected, 0);
assert.equal(JSON.stringify(base), before, "decoder must not mutate the response");
assert.match(html(decodeCMEQuality(fixtures.unprovided.quality, identity(fixtures.unprovided.quality))), /仅交割月，实际到期日未知/);
assert.match(html(decodeCMEQuality(fixtures.unprovided.quality, identity(fixtures.unprovided.quality))), /月度合计缺少完整核对/);
assert.match(html(decodeCMEQuality(fixtures.prelim.quality, identity(fixtures.prelim.quality))), /初步公告/);
assert.match(html(decodeCMEQuality(base, id)), /估算到期日/);
assert.match(html(decodeCMEQuality(base, id)), /模型记录：部分可用/);
const compact = html(decodeCMEQuality(base, id)).split("<details>")[0];
assert.match(compact, /估算到期日 2026-11-24/);
assert.doesNotMatch(compact, /partial|estimated_from_delivery_month/);
assert.match(html(decodeCMEQuality(fixtures.unprovided.quality, identity(fixtures.unprovided.quality))).split("<details>")[0], /实际到期日未知/);
assert.equal(formatQualityTime("2026-10-22T23:15:00Z"), "2026-10-23 07:15:00 北京时间");
assert.equal(formatQualityTime("2026-10-23T07:15:00+08:00"), "2026-10-23 07:15:00 北京时间");
assert.equal(formatQualityTime(null), "未知");
const readable = html(decodeCMEQuality(base, id));
for (const text of ["公告合计（张）", "明细合计（张）", "差值（张）", "月度", "看涨", "看跌", "持仓量", "电子盘成交量", "由交割月估算", "参考交易日 2026-10-22", "T（年）", "北京时间"]) assert.ok(readable.includes(text), text);
const failureHtml = html(decodeCMEQuality(fixtures.failed_total.quality, identity(fixtures.failed_total.quality)));
assert.match(failureHtml.split("<details>")[0], /月度合计存在差额/);
assert.match(failureHtml, /数值不符/);
// Adversarial mutations of actual backend responses, never alternate happy-path schemas.
const rejected = [
  q => q.schema_version = "v2", q => q.snapshot_id += " ", q => q.record_kind = "observation",
  q => q.scope.asset = "GC", q => q.scope.product_code = "GC", q => q.trade_date = "2026-02-30",
  q => q.source_phase = "settled", q => q.sources[0].source_phase = "PRELIMINARY",
  q => q.sources[0].report_date = "2026-02-30", q => q.sources[0].available_at = "2026-10-22T01:00:00",
  q => q.sources[0].available_at = "2026-02-30T01:00:00Z", q => q.sources = [],
  q => q.expiry.inputs[0].time_to_expiry_years = Infinity,
  q => q.expiry.inputs[0].time_to_expiry_years = true,
  q => q.expiry.inputs[0].expiry_date = "2026-13-01",
  q => q.model.recorded_conventions.black76_rows_by_expiry.DEC26 = true,
  q => q.model.black76_audit.DEC26.T = "0.1", q => q.model.black76_audit.DEC26.T = false,
  q => q.model.recorded_conventions.proxy_gex_share = NaN,
  q => q.total.checks[0].actual = false, q => q.total.checks[0].diff = "0",
  q => q.total.checks[0].status = "ok", q => q.times.result_computed_at = "yesterday",
  q => q.current_eligibility = "eligible", q => q.execution_permission = true,
  q => q.model.model_qualification = "pass",
  q => q.model.result_id = "another-result",
  q => q.total.checks[0].binding_id = "another-binding",
  q => q.total.checks[0].evidence_id = "another-evidence",
  q => q.total.checks[1].check_id = q.total.checks[0].check_id,
  q => q.total.checks.push({ ...q.total.checks[0], check_id: "duplicate-row" }),
  q => { const source = { ...q.sources[0], binding_id: "second-binding", evidence_id: "second-evidence" }; q.sources.push(source); q.total.checks[0].evidence_id = source.evidence_id; },
];
for (const mutate of rejected) { const q = structuredClone(base); mutate(q); assert.throws(() => decodeCMEQuality(q, id)); }
for (const key of ["failed_total", "unprovided"]) {
  const q = structuredClone(fixtures[key].quality);
  q.model = structuredClone(base.model);
  q.model.result_id = q.snapshot_id; // Even a renamed research model is invalid on the observation channel.
  assert.throws(() => decodeCMEQuality(q, identity(q)));
  q.model.availability = "not_provided";
  assert.throws(() => decodeCMEQuality(q, identity(q)), "unprovided model must carry no borrowed fields");
}
for (const invalid of [null, { ...id, snapshot_id: " " }, { ...id, snapshot_id: ` ${id.snapshot_id}` }, { ...id, trade_date: "2026-02-30" }, { ...id, record_kind: "other" }]) assert.equal(qualityIdentityKey(invalid), null);
const alias = structuredClone(fixtures.prelim.quality);
alias.source_phase = "PRELIM"; alias.sources.forEach(s => s.source_phase = "PRELIM"); alias.model.source_phase = "PRELIM";
assert.equal(decodeCMEQuality(alias, identity(alias)).source_phase, "PRELIMINARY");
const nullable = structuredClone(base); nullable.total.checks[0].actual = null; nullable.total.checks[0].status = "unknown";
assert.match(html(decodeCMEQuality(nullable, id)), /证据不足/);
assert.match(html(decodeCMEQuality(nullable, id)).split("<details>")[0], /缺少完整核对|另有字段缺证据/);
const finalNoTotal = structuredClone(fixtures.unprovided.quality);
assert.equal(decodeCMEQuality(finalNoTotal, identity(finalNoTotal)).current_eligibility, "not_evaluated");
const p = fetchCMEQuality(id); const request = requests.at(-1);
assert.equal(request.init.method, "GET");
const url = new URL(request.url, "https://synthetic.invalid");
assert.equal(url.pathname, "/api/options/quality");
assert.equal(url.searchParams.get("snapshot_id"), id.snapshot_id); assert.equal(url.searchParams.get("date"), id.trade_date); assert.equal(url.searchParams.get("record_kind"), id.record_kind);
request.resolve(base); await p;

const runner = hookRunner("@/hooks/useCMEQuality", "useCMEQuality", { "@/adapters/apiClient": api });
runner.render(id); runner.flush();
let first = requests.at(-1); first.resolve(base); await tick();
assert.equal(runner.flush().data.snapshot_id, id.snapshot_id);
const secondId = identity(fixtures.prelim.quality);
assert.equal(runner.render(secondId).data, null, "first render must isolate old identity before effects"); runner.flush();
const second = requests.at(-1);
assert.equal(runner.render(id).data.snapshot_id, id.snapshot_id); runner.flush();
assert.equal(requests.at(-1), second, "returning to a fresh edition makes no additional request");
second.resolve(fixtures.prelim.quality); await tick(); assert.equal(runner.flush().data.snapshot_id, id.snapshot_id);
for (const [code, status] of [[404, "not_found"], [409, "conflict"], [503, "unavailable"], [500, "error"]]) {
  runner.flush().refetch(); runner.flush(); requests.at(-1).reject(new ApiError(code)); await tick();
  assert.equal(runner.flush().status, status); assert.equal(runner.flush().data, null);
}
runner.flush().refetch(); runner.flush(); requests.at(-1).resolve(base); await tick(); runner.flush();
runner.flush().refetch(); assert.equal(runner.flush().isRefreshing, true);
requests.at(-1).reject(new Error("refresh failed")); await tick();
assert.equal(runner.flush().refreshFailed, true); assert.equal(runner.flush().data, null);
runner.flush().refetch(); runner.flush(); requests.at(-1).resolve({ ...base, snapshot_id: "other" }); await tick(); assert.equal(runner.flush().status, "malformed");
runner.flush().refetch(); runner.flush(); requests.at(-1).resolve(null); await tick(); assert.equal(runner.flush().status, "empty");
assert.equal(runner.render(null).data, null); assert.equal(runner.flush().status, "identity_missing");
runner.render(id); runner.flush().refetch(); const last = requests.at(-1); runner.unmount(); last.resolve(base); await tick();
assert.equal(runner.writesAfterUnmount, 0); assert.equal(last.init.signal.aborted, true);
for (const status of ["identity_missing", "loading", "empty", "malformed", "not_found", "conflict", "unavailable", "error"]) {
  assert.match(html(null, { status }), /核对结果未知|正在读取/);
}
// Actual fixture decision, passed through the shipped adapter and chart component.
const fixtureAdapter = loader({ "@/adapters/apiClient": { ApiError, fetchJson: async () => fixtures.research.decision } })("@/adapters/cmeOptions");
const decision = await fixtureAdapter.fetchCMEOptionsDecision(fixtures.research.trade_date);
const { CMEOptionsEvidenceCharts } = load("@/components/cme-options/CMEOptionsEvidenceCharts");
const chartHtml = renderToStaticMarkup(React.createElement(CMEOptionsEvidenceCharts, { decision }));
assert.match(chartHtml, /OI 分布/); assert.match(chartHtml, /tabindex="0"/);
assert.ok(chartHtml.includes("2,001,100"), "actual fixture large OI remains comma formatted and complete");
assert.match(chartHtml, /x="0" y="63"/, "expiry occupies a separate second line");
// Load the actual page with normalized API fixture data. Missing quality never gates charts.
const renderPage = (Page, location = "/cme-options") => renderToStaticMarkup(React.createElement(StaticRouter, { location }, React.createElement(Page)));
let unboundResearch = null;
for (const [name, fixture] of Object.entries(fixtures)) {
  if (name === "research") {
    unboundResearch = await loader({ "@/adapters/apiClient": { ApiError, fetchJson: async () => fixture.snapshot } })("@/adapters/cmeOptions").fetchCMEOptionsData(fixture.trade_date);
  }
  const apiSnapshot = structuredClone(fixture.snapshot);
  if (apiSnapshot.observation_only !== true) apiSnapshot.quality_snapshot_id = apiSnapshot.snapshot_id;
  const normalized = await loader({ "@/adapters/apiClient": { ApiError, fetchJson: async () => apiSnapshot } })("@/adapters/cmeOptions").fetchCMEOptionsData(fixture.trade_date);
  const normalizedDecision = fixture.decision_status === 200 ? await loader({ "@/adapters/apiClient": { ApiError, fetchJson: async () => fixture.decision } })("@/adapters/cmeOptions").fetchCMEOptionsDecision(fixture.trade_date) : null;
  for (const qualityStatus of ["available", "not_found", "conflict", "unavailable", "error"]) {
    let requestedIdentity;
    const pageLoad = loader({
      "@/adapters/apiClient": api,
      "../hooks/useCMEOptionsPageData": { useCMEOptionsPageData: () => ({
        availableDates: [fixture.trade_date], selectedDate: fixture.trade_date, setSelectedDate() {}, isDatesLoading: false, datesError: null,
        snapshotState: { data: normalized, isLoading: false, isRefreshing: false, isError: false, error: null },
        decisionState: { data: normalizedDecision, isLoading: false, isRefreshing: false, error: null }, refreshCME() {},
      }) },
      "../hooks/useCMEQuality": { useCMEQuality: identity => { requestedIdentity = identity; return {
        data: qualityStatus === "available" ? decodeCMEQuality(fixture.quality, identity) : null,
        status: qualityStatus, isRefreshing: false, refreshFailed: false, refetch() {},
      }; } },
    });
    const { CMEOptionsPage } = pageLoad("@/pages/CMEOptionsPage");
    const pageHtml = renderPage(CMEOptionsPage);
    assert.equal(requestedIdentity.snapshot_id, fixture.snapshot.snapshot_id, name);
    assert.equal(requestedIdentity.record_kind, fixture.quality.record_kind, name);
    assert.ok(pageHtml.includes("公告核对"), `${name} quality summary reachable`);
    assert.ok(pageHtml.includes(name === "research" || name === "prelim" ? "OI 分布" : "所选快照持仓观测"), `${name} charts/observations survive ${qualityStatus}`);
    assert.ok(!pageHtml.includes("终版结算与 OI 已确认"));
  }
}
assert.ok(unboundResearch && unboundResearch.quality_snapshot_id == null);
{
  let requestedIdentity = "unset";
  const pageLoad = loader({
    "@/adapters/apiClient": api,
    "../hooks/useCMEOptionsPageData": { useCMEOptionsPageData: () => ({
      availableDates: [unboundResearch.trade_date], selectedDate: unboundResearch.trade_date, setSelectedDate() {}, isDatesLoading: false, datesError: null,
      snapshotState: { data: unboundResearch, isLoading: false, isRefreshing: false, isError: false, error: null },
      decisionState: { data: null, isLoading: false, isRefreshing: false, error: null }, refreshCME() {},
    }) },
    "../hooks/useCMEQuality": { useCMEQuality: identity => { requestedIdentity = identity; return {
      data: null, status: "empty", isRefreshing: false, refreshFailed: false, refetch() {},
    }; } },
  });
  renderPage(pageLoad("@/pages/CMEOptionsPage").CMEOptionsPage);
  assert.equal(requestedIdentity, null, "research without a publication result must not request quality");
  const mismatched = { ...unboundResearch, quality_snapshot_id: "other-result" };
  requestedIdentity = "unset";
  const mismatchLoad = loader({
    "@/adapters/apiClient": api,
    "../hooks/useCMEOptionsPageData": { useCMEOptionsPageData: () => ({
      availableDates: [mismatched.trade_date], selectedDate: mismatched.trade_date, setSelectedDate() {}, isDatesLoading: false, datesError: null,
      snapshotState: { data: mismatched, isLoading: false, isRefreshing: false, isError: false, error: null },
      decisionState: { data: null, isLoading: false, isRefreshing: false, error: null }, refreshCME() {},
    }) },
    "../hooks/useCMEQuality": { useCMEQuality: identity => { requestedIdentity = identity; return {
      data: null, status: "empty", isRefreshing: false, refreshFailed: false, refetch() {},
    }; } },
  });
  renderPage(mismatchLoad("@/pages/CMEOptionsPage").CMEOptionsPage);
  assert.equal(requestedIdentity, null, "a different publication result must not request quality");
}
// A pinned report is a separate entry point. It must never request the latest bulletin.
const frozenDetail = {
  report_id: "sample:historical", family: "cme_options_research_markdown", run_id: "run-1", snapshot_id: "history-1",
  trade_date: "2026-11-25", data_status: "stale", warnings: [],
  structured_payload: { schema_version: "cme_main_analysis.v1", snapshot_id: "history-1", run_id: "run-1",
    trade_date: "2026-11-25", data_source: { product: "OG", status: "PRELIMINARY", expiries: ["JAN27"] },
    cme_main_analysis: { stage: "PRELIMINARY", trade_date: "2026-11-25",
      summary: [{ month: "combined", scope: "main", rows: 1, net_gex: 10 }, { month: "combined", scope: "full", rows: 3, net_gex: 30 }],
      validation: [{ expiry: "JAN27", field: "oi_change", side: "CALL", actual: 0, diff: null, expected: 0 }] } },
};
const { cmeReportEvidence } = load("@/adapters/cmeReportEvidence");
const archived = cmeReportEvidence(frozenDetail, frozenDetail.report_id);
assert.equal(archived.chainRows, 3);
assert.equal(archived.netGex, 30);
assert.equal(archived.checks[0].actual, 0);
assert.equal(archived.checks[0].diff, null);
assert.equal(archived.comparison, null);
const currentContracts = { JAN27: { expiry: "2026-12-28", underlying: "GC FEB27" } };
const attribution = { status: "available", common_legs: 2, new_only_legs: 1, prior_only_legs: 0,
  order: ["F", "T", "r", "iv", "open_interest"],
  effects_usd_per_1pct: { F: 20, T: -3, r: 0, iv: -7, open_interest: 20 } };
const prior = { status: "available", phase: "PRELIMINARY", trade_date: "2026-11-24", bulletin: "223",
  source_sha256: { PG62: "a".repeat(64), PG64: "b".repeat(64) }, contracts: currentContracts,
  current_rows: 3, prior_rows: 2, current_full_net_gex: 30.000001, prior_full_net_gex: 0, attribution,
  skew: { JAN27: { PUT_25d_iv: 0.29, CALL_25d_iv: 0.26, skew_25d_put_minus_call: 0.03 } } };
function readPair(fields = {}) {
  const payload = frozenDetail.structured_payload;
  const analysis = { ...payload.cme_main_analysis, bulletin: "224", contracts: currentContracts,
    sources: { PG62: { sha256: "c".repeat(64) }, PG64: { sha256: "d".repeat(64) } },
    edition_context: { previous_bulletin: { ...prior, ...fields } } };
  return cmeReportEvidence({ ...frozenDetail, structured_payload: { ...payload, cme_main_analysis: analysis } },
    frozenDetail.report_id).comparison;
}
const samePhase = readPair();
assert.equal(samePhase.previousNet, 0);
assert.equal(samePhase.months[0].previous.skew25, 0.03);
assert.equal(samePhase.months[0].current.skew25, null);
assert.deepEqual([...samePhase.effects].map(row => row.value), [20, -3, 0, -7, 20]);
for (const invalid of [{ phase: "FINAL" }, { trade_date: frozenDetail.trade_date }, { bulletin: "221" },
  { contracts: { JAN27: { ...currentContracts.JAN27, underlying: "GC JAN27" } } },
  { source_sha256: { PG64: "b".repeat(64) } }, { current_full_net_gex: 29.98 }]) {
  assert.equal(readPair(invalid), null);
}
for (const changed of [{ order: [...attribution.order].reverse() }, { prior_only_legs: 1 }, { common_legs: null },
  { effects_usd_per_1pct: { ...attribution.effects_usd_per_1pct, r: null } }]) {
  assert.equal(readPair({ attribution: { ...attribution, ...changed } }).effects.length, 0);
}
for (const changed of [{report_id: "other"}, {snapshot_id: "other"}, {trade_date: "2026-11-26"}, {review_status: "rejected"}]) {
  assert.throws(() => cmeReportEvidence({...frozenDetail, ...changed}, frozenDetail.report_id));
}
const macroId = "sample:macro";
const sourceSnapshot = {schema_version: "cme_options_analysis.v2", snapshot_id: "input-1", trade_date: "2026-11-25",
  generated_at: "2026-11-26T08:00:00Z", data_source: {product: "OG", status: "PRELIM", row_count: 2}};
const macroDetail = {...frozenDetail, report_id: macroId, family: "gold_macro_daily_markdown", input_snapshot_ids: ["input-1"],
  structured_payload: {analysis_cutoff: "2026-11-26T09:00:00Z", analysis_input: {
    options: {status: "available", data: sourceSnapshot}, input_validation: {domains: {options: {status: "available"}}},
    input_snapshot_ids: {options: "input-1"},
  }}};
const edition = load("@/adapters/editionEvidence");
let boundMacroId;
const macroAdapter = loader({"@/adapters/apiClient": api, "./editionEvidence": {
  availableBy: edition.availableBy, editionEvidence: (_detail, identity) => { boundMacroId = identity.reportId; },
}})("@/adapters/cmeReportEvidence");
assert.equal(macroAdapter.cmeReportEvidence(macroDetail, macroId).snapshotId, "input-1");
assert.equal(boundMacroId, macroId);
for (const mutate of [
  detail => { detail.structured_payload.analysis_input.input_snapshot_ids.options = "other"; },
  detail => { detail.input_snapshot_ids = ["other"]; },
  detail => { detail.structured_payload.analysis_input.options.data.generated_at = "2026-11-26T10:00:00Z"; },
]) {
  const wrong = structuredClone(macroDetail);
  mutate(wrong);
  assert.throws(() => macroAdapter.cmeReportEvidence(wrong, macroId), /CME 输入快照/);
}
const frozenLoad = loader({
  "@/adapters/apiClient": api,
  "../hooks/useCMEOptionsPageData": {useCMEOptionsPageData() { throw Error("latest bulletin requested on a frozen route"); }},
  "@tanstack/react-query": { useQuery: options => {
    assert.equal(options.queryKey.at(-1), frozenDetail.report_id);
    return {data: archived, error: null};
  } },
});
const frozenPage = renderPage(frozenLoad("@/pages/CMEOptionsPage").CMEOptionsPage, "/cme-options?report_id=sample%3Ahistorical");
assert.match(frozenPage, /公告 TOTAL 对账/);
assert.match(frozenPage, /history-1/);
assert.match(frozenPage, /reports\/sample%3Ahistorical/);
// Exercise the unchanged shipped chart keyboard handlers without browser/network.
const events = [];
const interaction = { show: entry => events.push(["show", entry.label]), hide: () => events.push(["hide"]) };
const chartLoad = loader({ react: { ...React, useId: () => "point", useContext: () => interaction, useCallback: fn => fn, useEffect() {} } });
const { ChartPoint } = chartLoad("@/components/charts/AnalysisChart");
const point = ChartPoint({ label: "synthetic OI", children: null });
for (const key of ["Enter", " ", "Escape"]) point.props.onKeyDown({ key, preventDefault: () => events.push(["prevent", key]) });
assert.deepEqual(events.map(e => e[0]), ["prevent", "show", "prevent", "show", "prevent", "hide"]);
let retries = 0;
const qualityTree = CMEQualityContext({ state: { data: null, status: "error", isRefreshing: false, refreshFailed: false }, onRetry: () => retries++ });
const retryButton = qualityTree.props.children[0].props.children.find(child => child?.type === "button");
retryButton.props.onClick(); assert.equal(retries, 1);
console.log(`CME quality: ${Object.keys(fixtures).length} real-HTTP synthetic fixtures; ${rejected.length} malformed transports; independent axes, exact identity, races, refresh, unmount, native details, focusable chart and large OI layout passed. Browser geometry/keyboard pending Core; network calls=0.`);
