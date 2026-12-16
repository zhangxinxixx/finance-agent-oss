import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { fetchReportDetail, fetchReportDetailView, fetchReportEvidence } from "./reports";

const request = vi.fn<typeof fetch>();
const id = "gold_macro_daily:same-day-a";
const endpoint = "/api/reports/" + encodeURIComponent(id);
const analysis = { report_id: id, artifact_id: "body", artifact_type: "analysis_md" };
const evidence = { report_id: id, artifact_id: "bundle", artifact_type: "structured_json" };
const detail = {
  report_id: id, run_id: "run-a", snapshot_id: "snapshot-a", family: "gold_macro_daily_markdown",
  asset: "XAUUSD", data_status: "partial", lifecycle_status: "needs_review", publish_allowed: false,
  trade_date: "2026-12-11", artifacts: [analysis, evidence],
};
const release = "https://example.org/releases/treasury";
const source = { source_name: "treasury_rates", source_type: "api", symbol: "DFII10", url: release };
const read = () => fetchReportDetailView(id, undefined, { view: "article" });
const reply = (body: unknown, status = 200) => request.mockResolvedValueOnce(Response.json(body, { status }));
const calls = () => request.mock.calls.map(([path]) => path);

beforeEach(() => {
  request.mockReset();
  vi.stubGlobal("fetch", request);
});
afterEach(() => vi.unstubAllGlobals());

it("opens only the article and keeps all dated citations instead of promoting the first link to an original", async () => {
  reply({ ...detail, source_refs: [
    { ...source, source_id: "r1", observation_date: "2026-12-09", status: "available" },
    { ...source, source_id: "r2", observation_date: "2026-12-10", status: "partial",
      retrieved_at: "2026-12-11T00:31:53Z", file_path: "/private/feed.json", endpoint: "/api/raw/x" },
    { ...source, source_id: "r3", symbol: "DGS10", observation_date: "2026-12-10" },
  ] });
  reply({ ...analysis, content: "# 早报" });
  const result = await read();
  expect(calls()).toEqual([endpoint + "?view=reader&compact=true", endpoint + "/analysis"]);
  expect(result.original_url).toBeNull();
  expect(result.source_refs).toHaveLength(3);
  expect(result.source_refs[1]).toMatchObject({ symbol: "DFII10", observation_date: "2026-12-10",
    recorded_status: "partial", retrieved_at: "2026-12-11T00:31:53Z", source_url: release });
  expect(result.source_refs[2].recorded_status).toBeNull();
  expect(JSON.stringify(result.source_refs)).not.toMatch(/private|api\/raw/);
  expect(result.available_tabs).toEqual(["analysis"]);
  expect(result.deferred_evidence_ids).toEqual(["bundle"]);
  expect(result.meta.publish_allowed).toBe(false);
  expect(result.tabs.evidence).toBeUndefined();
  reply({ ...evidence, content: { summary: "本版资料" } });
  const part = await fetchReportEvidence(id, result.deferred_evidence_ids!, new AbortController().signal);
  expect(part.content).toContain("本版资料");
  expect(calls()[2]).toBe(endpoint + "/evidence");
});

it("keeps the specialist reader intact, and shows only an explicit, safe article URL", async () => {
  const article = "https://example.org/articles/1";
  const payload = { ...detail, artifacts: [], structured_payload: {
    analysis_input: { frozen: true }, source_url: "javascript:alert(1)",
    source_refs: [{ asset_type: "data", source_url: release }, { asset_type: "report_md", source_url: article }],
  }, source_refs: [{ ...source, url: "https://name:secret@example.org" }] };
  reply(payload);
  const specialist = await fetchReportDetail(id, undefined, "reader");
  expect(specialist.structured_payload?.analysis_input).toEqual({ frozen: true });
  expect(calls()).toEqual([endpoint + "?view=reader"]);
  reply(payload);
  const result = await read();
  expect(result.original_url).toBe(article);
  expect(result.source_refs[0].source_url).toBeNull();
});

it("reads evidence immediately when it is the only registered or only readable content", async () => {
  reply({ ...detail, artifacts: [evidence] });
  reply({ ...evidence, content: {} });
  expect((await read()).available_tabs).toEqual(["evidence"]);
  reply(detail);
  reply({}, 404);
  reply({ ...evidence, content: {} });
  const recovered = await read();
  expect(recovered.available_tabs).toEqual(["evidence"]);
  expect(recovered.deferred_evidence_ids).toBeUndefined();
  expect(recovered.warnings).toContainEqual(expect.objectContaining({ field: "analysis" }));
});

it.each([
  { report_id: "same-day-b" }, { report_id: undefined },
  { artifact_id: "other" }, { artifact_type: "analysis_md" },
])("rejects a mismatched deferred attachment %j", async mismatch => {
  reply({ ...evidence, ...mismatch, content: "其他版本" });
  await expect(fetchReportEvidence(id, ["bundle"], new AbortController().signal)).rejects.toThrow(/不一致/);
});

it("keeps missing and failed reads distinct and never substitutes the latest edition", async () => {
  reply({}, 404);
  reply({}, 503);
  const open = () => fetchReportEvidence(id, ["bundle"], new AbortController().signal);
  await expect(open()).rejects.toThrow(/已登记/);
  await expect(open()).rejects.toMatchObject({ status: 503 });
  expect(calls()).toEqual([endpoint + "/evidence", endpoint + "/evidence"]);
});

it("日内综合研判使用本版短线正文并保留原稿", async () => {
  const session = "gold_session_research:session-a";
  const manuscript = "## 日内决策\n旧稿";
  const revised = "## 日内短线走势分析\n观察回踩后的小时收盘。";
  reply({ ...detail, report_id: session, family: "gold_session_research_markdown",
    reader_markdown: revised, artifacts: [{ ...analysis, report_id: session, is_primary: true }] });
  reply({ ...analysis, report_id: session, content: manuscript });
  const result = await fetchReportDetailView(session, undefined, { view: "article" });
  expect(result.tabs.analysis).toMatchObject({ content: revised, originalContent: manuscript });
});

it.each(["macro_report", "final_report_markdown"])("保留 %s 阅读版和同一登记正文", async family => {
  const reportId = family + ":reader-copy";
  const revision = "## 观察要点\n利率回落，美元反弹。";
  reply({ ...detail, family, report_id: reportId, reader_markdown: revision,
    artifacts: [{ ...analysis, report_id: reportId, is_primary: true }] });
  reply({ ...analysis, report_id: reportId, content: "原始存档" });
  const result = await fetchReportDetailView(reportId, undefined, { view: "article" });
  expect(result.tabs.analysis).toMatchObject({ content: revision, originalContent: "原始存档" });
});

it("已登记期权研究使用同版 CME 证据入口，正文不再加载通用证据包", async () => {
  const reportId = "options_research:edition";
  reply({ ...detail, report_id: reportId, family: "cme_options_research_markdown",
    structured_payload: { schema_version: "cme_main_analysis.v1", data_source: { status: "FINAL" } },
    artifacts: [{ ...analysis, report_id: reportId }, ...["validation.json", "options_analysis.json"].map(
      artifact_id => ({ ...evidence, report_id: reportId, artifact_id }))] });
  reply({ ...analysis, report_id: reportId, content: "# 本版期权研究" });
  const result = await fetchReportDetailView(reportId, undefined, { view: "article" });
  expect(result.available_tabs).toEqual(["analysis"]);
  expect(result.deferred_evidence_ids).toBeUndefined();
  expect(result.structured_payload?.data_source).toEqual({ status: "FINAL" });
  expect(calls()).toHaveLength(2);
});
