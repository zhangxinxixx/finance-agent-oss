import { act, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DashboardEvents } from "./DashboardEvents";
import type { GoldFlashEdition } from "@/adapters/goldFlash";

const request = vi.fn<typeof fetch>();
const edition: GoldFlashEdition = {
  status: "available", run_id: "edition-a", as_of: "2026-12-11T08:00:00Z", editor_status: "ok", sources: [],
  items: [{
    id: "wire-a", title: "本批中文快讯", topic: "美元", analysis: "本批关联解读",
    verification: "核对同窗口读数", publisher: "消息源", url: "https://news.google.com/rss/articles/example",
    evidence_scope: "headline_or_feed_excerpt", original_title: "Source title", published_at: "2026-12-11T07:00:00Z",
    market_window: {
      start: "2026-12-11T06:55:00Z", end: "2026-12-11T07:25:00Z", open_price: 3500, end_price: 3500,
      change_pct: 0, source: "twelvedata_xauusd_5m",
    },
  }],
};

function openPanel() {
  let notify: IntersectionObserverCallback;
  vi.stubGlobal("IntersectionObserver", class {
    constructor(callback: IntersectionObserverCallback) { notify = callback; }
    observe() {}
    disconnect() {}
  });
  vi.stubGlobal("fetch", request);
  const client = new QueryClient({ defaultOptions: { queries: { gcTime: 0 } } });
  render(<QueryClientProvider client={client}><MemoryRouter>
    <DashboardEvents editionId="macro:a"><p>已有市场提醒</p></DashboardEvents>
  </MemoryRouter></QueryClientProvider>);
  expect(request).not.toHaveBeenCalled();
  act(() => notify([{ isIntersecting: true } as IntersectionObserverEntry], {} as IntersectionObserver));
}

afterEach(() => {
  request.mockReset();
  vi.unstubAllGlobals();
});

describe("黄金快讯和市场事件分开按需读取", () => {
  it("进视口仅读轻量快讯，显示原批次和行情窗口，展开市场事件只查摘要", async () => {
    request.mockResolvedValueOnce(Response.json(edition)).mockResolvedValueOnce(Response.json({
      status: "partial", source: "daily_brief", events: [],
      brief_summary: {
        market_mainline: { summary: "独立事件批次", verification_status: "single_source" },
        counts: { confirmed_event_count: 2, candidate_event_count: 7 },
      },
    }));
    openPanel();
    expect(await screen.findByText("本批中文快讯")).toBeTruthy();
    expect(request).toHaveBeenCalledTimes(1);
    expect(request.mock.calls[0][0]).toContain("/api/events/gold-briefs");
    expect(screen.getByText(/采集于 2026-12-11 16:00:00 北京时间/)).toBeTruthy();
    expect(screen.getByText("2026-12-11 15:00:00 北京时间")).toBeTruthy();
    expect(screen.getByText("依据标题或摘要")).toBeTruthy();
    expect(screen.getByText("本批关联解读")).toBeTruthy();
    expect(screen.getByText("核对同窗口读数")).toBeTruthy();
    expect(screen.getByText("0.00%")).toBeTruthy();
    expect(screen.getByRole("link", { name: /全部快讯/ }).getAttribute("href")).toBe("/event-flow?tab=live");
    expect(screen.getByRole("link", { name: "能源与地缘" }).getAttribute("href")).toBe("/dashboard/analysis?report_id=macro%3Aa#topic-oil");
    fireEvent.click(screen.getByText("查看来源与观测依据"));
    expect(await screen.findByText("Source title")).toBeTruthy();
    expect(screen.getByText(/Twelve Data.*14:55:00.*15:25:00.*其他事件影响/)).toBeTruthy();
    expect(request).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByText("市场事件摘要"));
    expect(await screen.findByText("独立事件批次")).toBeTruthy();
    expect(request.mock.calls[1][0]).toContain("/api/events/flow/overview?view=summary");
    expect(screen.getByText("单一来源 · 待核实")).toBeTruthy();
    expect(screen.getByText(/全批候选 7 · 已核 2/)).toBeTruthy();
    expect(screen.getByText("本批中文快讯")).toBeTruthy();
  });

  it("发现链接只能列为未证实，不能标成单一来源", async () => {
    request.mockResolvedValueOnce(Response.json(edition)).mockResolvedValueOnce(Response.json({
      status: "partial", source: "daily_market_brief", events: [],
      brief_summary: { market_mainline: { summary: "候选线索", verification_status: "unverified" } },
    }));
    openPanel();
    expect(await screen.findByText("本批中文快讯")).toBeTruthy();
    fireEvent.click(screen.getByText("市场事件摘要"));
    expect(await screen.findByText("事件未证实")).toBeTruthy();
    expect(screen.queryByText("单一来源 · 待核实")).toBeNull();
    expect(screen.getByText("候选线索")).toBeTruthy();
  });

  it.each([
    ["stale", "上一批快讯已过期"], ["empty", "近 24 小时暂无符合条件的黄金快讯"], ["unavailable", "尚无已发布的黄金快讯"],
  ])("批次 %s 时不把遗留条目当成新快讯", async (status, title) => {
    request.mockResolvedValueOnce(Response.json({ ...edition, status }));
    openPanel();
    expect(await screen.findByText(title)).toBeTruthy();
    expect(screen.queryByText("本批中文快讯")).toBeNull();
    expect(screen.getByText("已有市场提醒")).toBeTruthy();
  });

  it("读取失败可单独重试，上一批部分可用与缺行情窗口都可见", async () => {
    request.mockResolvedValueOnce(new Response(null, { status: 503 })).mockResolvedValueOnce(Response.json({
      ...edition, status: "partial", items: [{ ...edition.items[0], market_window: null }],
      last_attempt: { run_id: "b", editor_status: "unavailable", as_of: "2026-12-11T08:40:00Z" },
    }));
    openPanel();
    fireEvent.click(await screen.findByText("重读快讯"));
    expect(await screen.findByText(/最近一次整理完成的快讯.*16:40:00/)).toBeTruthy();
    expect(screen.getByText("缺少完整的 30 分钟行情窗口")).toBeTruthy();
    expect(screen.queryByText("0.00%")).toBeNull();
    expect(request.mock.calls.every(([url]) => String(url).endsWith("/gold-briefs"))).toBe(true);
  });
});
