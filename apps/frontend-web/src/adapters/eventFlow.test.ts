import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fetchEventFlowOverviewView, fetchEventFlowView } from "./eventFlow";
import { eventEditionIssue } from "./eventFlowEdition";

const request = vi.fn<typeof fetch>();

beforeEach(() => {
  request.mockReset();
  vi.stubGlobal("fetch", request);
});
afterEach(() => vi.unstubAllGlobals());

describe("Event flow reads", () => {
  it.each(["available", "partial", "unavailable"])("preserves an empty %s response", async (status) => {
    request.mockResolvedValueOnce(Response.json({ status, source: "daily_brief", events: [] }));
    const result = await fetchEventFlowOverviewView();
    expect(result).toMatchObject({
      status, source: "daily_brief", has_data: false, updated_at: "",
      timeline: [], table: [], reports: [], chain: [], sentiment: [], radar: [],
      source_refs: [], brief_summary: null,
    });
  });

  it("propagates an HTTP failure instead of returning historical data", async () => {
    request.mockResolvedValueOnce(new Response(null, { status: 503 }));
    await expect(fetchEventFlowOverviewView()).rejects.toMatchObject({ status: 503 });
  });

  it("reads embedded report inputs without a second request", async () => {
    const edition = { date: "2026-12-11", run_id: "run-1" };
    request.mockResolvedValueOnce(Response.json({
      ...edition, status: "available", events: [{ id: "event-1", title: "黄金市场" }],
      report_inputs: { actionable_inputs: [], source_refs: [{ source_ref: "archive:1" }] },
    }));
    const result = await fetchEventFlowView(undefined, edition);
    expect(request).toHaveBeenCalledTimes(1);
    expect(request.mock.calls[0][0]).toContain("/api/events/flow/overview?view=compact&include_report_inputs=true&date=2026-12-11&run_id=run-1");
    expect(result).toMatchObject({
      status: "available", has_data: true, edition, timeline: [{ id: "event-1" }],
      report_input_items: [], source_refs: [{ source_ref: "archive:1" }],
    });
  });

  it("keeps the overview and its edition when supplementary inputs fail", async () => {
    const edition = { date: "2026-12-11", run_id: "run-2" };
    request.mockResolvedValueOnce(Response.json({
      ...edition, status: "partial", events: [{ id: "event-2", title: "市场观察" }],
    })).mockResolvedValueOnce(new Response(null, { status: 503 }));
    const result = await fetchEventFlowView();
    expect(request.mock.calls[1][0]).toContain("/api/events/report-inputs?date=2026-12-11&run_id=run-2");
    expect(result).toMatchObject({ status: "partial", edition, timeline: [{ id: "event-2" }] });
  });

  it("rejects a different report edition", async () => {
    request.mockResolvedValueOnce(Response.json({ run_id: "latest", events: [] }));
    await expect(fetchEventFlowView(undefined, { run_id: "original" })).rejects.toThrow("事件快照与指定批次不一致");
    expect(request).toHaveBeenCalledTimes(1);
  });

  it.each([
    [404, "未找到指定日期或批次"],
    [409, "截止时间不一致"],
    [422, "须带上日期"],
  ] as const)("explains archive error %i without reading the live feed", async (status, reason) => {
    request.mockResolvedValueOnce(new Response(null, { status }));
    const error = await fetchEventFlowView(undefined, { date: "2026-12-11", run_id: "archive" }).catch(cause => cause);
    expect(eventEditionIssue(error)).toContain(reason);
    expect(request).toHaveBeenCalledTimes(1);
  });

  it("does not present a discovery link or a calendar entry as an official release", async () => {
    request.mockResolvedValueOnce(Response.json({
      status: "partial", events: [
        { id: "discovery", title: "市场线索", verification_status: "unverified" },
        { id: "single", title: "单一报道", verification_status: "single_source" },
        { id: "official", title: "官方发布", verification_status: "official_confirmed" },
        { id: "scheduled", title: "会议预告", kind: "calendar", verification_status: "official_confirmed" },
      ],
    }));
    const { timeline } = await fetchEventFlowOverviewView();
    expect(timeline.map(event => event.status)).toEqual(["待核实", "待核实", "已公布", "即将公布"]);
  });

  it("keeps the wire headline and one source trail for both the timeline and the table", async () => {
    const title = "Gold rises over 1% as officials discuss a peace deal";
    request.mockResolvedValueOnce(Response.json({
      status: "partial", events: [{
        id: "evt-1", title, source_refs: [{ source_ref: "wire:1" }], verification_status: "unverified",
        mainline_ids: ["real_rates_usd"], verification_chain: { status: "unverified" },
      }], source_refs: [{ source_ref: "brief:1" }], report_inputs: { actionable_inputs: [] },
    }));
    const { timeline, table, source_refs } = await fetchEventFlowView();
    expect(timeline[0]).toMatchObject({ title, mainlines: ["real_rates_usd"], verification_chain: { status: "unverified" } });
    expect(table[0]).toMatchObject({ title, verification_status: "unverified", source_refs: [{ source_ref: "wire:1" }] });
    expect(source_refs).toMatchObject([{ source_ref: "brief:1" }]);
  });

  it("retains a standalone gold link when the archived batch has no event rows", async () => {
    request.mockResolvedValueOnce(Response.json({
      status: "partial", events: [], gold_macro_overview: { as_of: "2026-12-11T01:35:00Z" },
      gold_mainlines: { event_links: [{ event_id: "solo", pricing_status: "partial", verification_status: "unverified" }] },
    }));
    const { timeline, table } = await fetchEventFlowOverviewView();
    expect(timeline[0]).toMatchObject({ id: "solo", date: "2026-12-11", time: "01:35" });
    expect(table[0]).toMatchObject({ id: "solo", pricing: "部分定价", verification_status: "unverified" });
  });

  it("keeps source, reference and republication counts distinct in both views", async () => {
    const counts = { independent_source_count: 1, reference_count: 28, republication_count: null };
    const article = {
      news_item_id: "hormuz-wire", source: "google_news_rss", title: "Reuters Hormuz dispatch",
      publisher: "路透", publisher_url: "https://www.reuters.com/world/hormuz",
      original_url: null, source_event_id: "event:hormuz_risk:c921de9fbff8558e",
    };
    request.mockResolvedValueOnce(Response.json({
      status: "partial", source: "api",
      events: [{
        id: article.source_event_id, title: "霍尔木兹风险", verification_status: "single_source",
        ...counts, related_news_items: [article],
      }],
    }));
    const result = await fetchEventFlowOverviewView();
    for (const rows of [result.timeline, result.table]) {
      expect(rows).toMatchObject([{ ...counts, related_news_items: [article] }]);
    }
  });
});

it("uses only exact Chinese headlines across the current edition, keeping original evidence and identity", async () => {
  const original = "Gold may rise if yields ease";
  const zh = "若收益率回落，金价可能上涨";
  const risk = original + " | single_source | geo_risk_to_oil_to_inflation";
  request.mockResolvedValueOnce(Response.json({
    status: "partial",
    headline_translations: { [original]: zh, "Other story": "另一条报道" },
    events: [
      { id: "e1", title: original, verification_status: "unverified", independent_source_count: null,
        source_refs: [{ source_ref: "wire:1", title: original }], related_news_items: [{ title: original }] },
      { id: "e2", title: original + " next week" },
    ],
    brief_summary: { market_mainline: { summary: original }, report_inputs: { risk_points: [risk] } },
    report_inputs: { actionable_inputs: [{ input_id: "in-1", title: original, summary: original }] },
  }));
  const result = await fetchEventFlowView();
  expect(result.timeline[0]).toMatchObject({
    id: "e1", title: zh, original_title: original, verification_status: "unverified", independent_source_count: null,
    source_refs: [{ source_ref: "wire:1", title: original }], related_news_items: [{ title: zh, original_title: original }],
  });
  expect(result.timeline[1].title).toBe(original + " next week");
  expect(result.brief_summary).toMatchObject({ headline: zh, summary: zh });
  expect(result.brief_summary?.riskPoints[0]).toContain("单一来源");
  expect(result.report_input_items?.[0]).toMatchObject({ input_id: "in-1", title: zh, original_title: original });
  expect(request).toHaveBeenCalledTimes(1);
});
