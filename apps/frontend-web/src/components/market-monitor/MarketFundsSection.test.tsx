import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { normalizeMarketFundsSummary, normalizeMarketStructureSummary } from "@/adapters/marketFunds";
import type { MarketMonitorMetric } from "@/types/market-monitor";
import { MarketFundsSection } from "./MarketFundsSection";
import { MarketStructureSection } from "./MarketStructureSection";
import { MarketOddsSection } from "./MarketOddsSection";

const odds = vi.hoisted(() => ({
  fetchExternalMarketOddsSnapshot: vi.fn(),
  fetchExternalMarketOddsHistory: vi.fn(),
  fetchLatestExternalMarketOdds: vi.fn(),
}));
vi.mock("@/adapters/marketMonitor", () => odds);

const metric: MarketMonitorMetric = {
  key: "GLD_HOLDINGS", label: "GLD", group: "positioning", status: "info",
  latest_date: "2026-12-10", latest_value: 1010, unit: "tonnes", one_week_change: 1.25,
  one_month_change: null, interpretation: "", snapshot_id: "overview-v1",
};

function show(section: "funds" | "structure", raw: unknown) {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } });
  const data = section === "funds" ? normalizeMarketFundsSummary(raw) : normalizeMarketStructureSummary(raw);
  client.setQueryData(["market-summary", section], data);
  render(<QueryClientProvider client={client}><MemoryRouter>
    {section === "funds" ? <MarketFundsSection metrics={[metric]} /> : <MarketStructureSection metrics={[]} />}
  </MemoryRouter></QueryClientProvider>);
}

describe("资金与需求", () => {
  it("结论随口径切换，净空收窄仍是净空，多空变化按报告指定日期比较", () => {
    const base = { status: "available", report_date: "2026-12-08", previous_report_date: "2026-12-01",
      history: [{ report_date: "2026-12-01", managed_money_long: 80, managed_money_short: 60, managed_money_net: 20 }],
    };
    show("funds", { cot: { reports: {
      combined: { ...base, managed_money_long: 86, managed_money_short: 58, managed_money_net: 28, managed_money_net_change: 8 },
      futures_only: { ...base, managed_money_long: 51, managed_money_short: 58, managed_money_net: -7, managed_money_net_change: 3,
        history: [{ report_date: "2026-12-01", managed_money_long: 50, managed_money_short: 60, managed_money_net: -10 }] },
    } } });
    expect(screen.getByText(/管理基金净多扩大，多头加仓、空头减仓/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "仅期货" }));
    expect(screen.getByText(/管理基金净空收窄，多头加仓、空头减仓/)).toBeTruthy();
    expect(screen.queryByText(/净多扩大/)).toBeNull();
  });

  it("不把缺失周报当成持平，不借更早的持仓解释变化", () => {
    const report = { status: "available", report_date: "2026-12-08", previous_report_date: "2026-12-01",
      managed_money_net: 18, managed_money_long: 36, managed_money_short: 18, freshness_status: "stale",
      history: [{ report_date: "2026-11-24", managed_money_long: 10, managed_money_short: 20, managed_money_net: -10 }] };
    show("funds", { cot: { reports: { combined: { ...report, managed_money_net_change: 2 }, futures_only: report } } });
    expect(screen.getByText("历史持仓")).toBeTruthy();
    expect(screen.getByText(/管理基金净多，净仓较上周增加。/)).toBeTruthy();
    expect(screen.queryByText(/转为净多|多头加仓/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "仅期货" }));
    expect(screen.getByText(/管理基金净多，周变动未提供/)).toBeTruthy();
  });

  it("同吨数不同日期时，行情总览的观测不借用上次官方明细的日变动", () => {
    show("funds", { status: "partial", etf: {
      funds: [{ ticker: "GLD", status: "unavailable" }],
      history: [{ observation_date: "2026-12-09", ticker: "GLD", holdings_tonnes: 1010,
        daily_change_tonnes: 2, weekly_change_tonnes: 4.55 }],
    } });
    expect(screen.getByText("行情总览 · 2026-12-10")).toBeTruthy();
    expect(screen.getByText(/GLD 黄金持仓较上周增加/)).toBeTruthy();
    expect(screen.getByText("日变动", { selector: "dt" }).nextElementSibling?.textContent).toBe("—");
    expect(screen.getByText("周变动", { selector: "dt" }).nextElementSibling?.textContent).toBe("+1.25 吨");
    expect(screen.getByRole("table").textContent).toMatch(/2026-12-09.*\+2.00 吨.*\+4.55 吨/);
    fireEvent.click(screen.getByRole("button", { name: "持仓走势" }));
    expect(screen.getByText("图中观测 2026-12-09")).toBeTruthy();
  });

  it("披露的零值、未知周变动和独立行情观测分开", () => {
    show("funds", { etf: { funds: [{ ticker: "GLD", status: "available", observation_date: "2026-12-11",
      holdings_tonnes: 1012, daily_change_tonnes: 0, weekly_change_tonnes: null }] } });
    expect(screen.getByText("0.00 吨")).toBeTruthy();
    expect(screen.getByText("周变动").nextElementSibling?.textContent).toBe("—");
    expect(screen.queryByText("+1.25 吨")).toBeNull();
    expect(screen.queryByText(/2026-12-10/)).toBeNull();
  });

  it("切换 CFTC 时同时替换多空、净仓与原表，只允许安全的来源链接", () => {
    const report = (net: number, reference: string) => ({
      status: "available", report_date: "2026-12-08", managed_money_net: net, managed_money_net_change: 0,
      managed_money_long: 200, managed_money_short: 200 - net,
      history: [{ report_date: "2026-12-08", managed_money_net: net, managed_money_long: 200,
        managed_money_short: 200 - net, managed_money_net_change: 0 }],
      source_refs: [{ source: "cftc", reference }, { source: "bad", reference: "javascript:bad()" }],
    });
    show("funds", { cot: { reports: {
      combined: report(145, "https://example.org/combined.zip"),
      futures_only: report(-10, "https://example.org/futures.zip"),
    } } });
    const cftc = within(screen.getByRole("region", { name: "CFTC 管理基金持仓" }));
    expect(cftc.getByRole("link").getAttribute("href")).toBe("https://example.org/combined.zip");
    expect(cftc.getByRole("table").textContent).toMatch(/200 张55 张145 张0 张/);
    fireEvent.click(cftc.getByRole("button", { name: "仅期货" }));
    expect(cftc.getByRole("link").getAttribute("href")).toBe("https://example.org/futures.zip");
    expect(cftc.getByRole("table").textContent).toMatch(/200 张210 张-10 张0 张/);
    expect(cftc.queryByText(/145 张/)).toBeNull();
  });

  it("央行购金只计一次，金银报价不同日不展示比值，价格不算需求证据", () => {
    show("structure", { status: "partial",
      gold_silver_ratio: { status: "available", value: 111, same_window: false },
      factors: [
        { key: "central_bank_net_purchases", label: "央行月度净购金", status: "available", reading: "9 吨", source: "月报" },
        { key: "central_bank_net_buying", label: "央行月度净购金", status: "unavailable" },
        { key: "gold_silver_ratio", label: "金银同窗比值", status: "available", reading: "111" },
      ],
    });
    expect(screen.getAllByText("央行月度净购金")).toHaveLength(1);
    expect(screen.getByText("1 / 2 项可核验")).toBeTruthy();
    expect(screen.getByText("9 吨")).toBeTruthy();
    expect(screen.getByText("暂不计算")).toBeTruthy();
    expect(screen.queryByText(/111/)).toBeNull();
  });

  it("上期净仓变化只读取报告指定的上期，不把相邻历史行当作上期", () => {
    const report = {
      status: "available", report_date: "2026-12-08", previous_report_date: "2026-12-01",
      managed_money_net: 80, managed_money_net_change: 9,
      history: [
        { report_date: "2026-11-24", managed_money_net_change: 35 },
        { report_date: "2026-12-08", managed_money_net_change: 9 },
      ],
    };
    show("funds", { cot: { reports: {
      combined: report,
      futures_only: { ...report, history: [...report.history, { report_date: "2026-12-01", managed_money_net_change: -12 }] },
    } } });
    expect(screen.getByText(/上期 2026-12-01/).textContent).not.toContain("35 张");
    fireEvent.click(screen.getByRole("button", { name: "仅期货" }));
    expect(screen.getByText(/上期 2026-12-01/).textContent).toContain("-12 张");
  });

  it("最新赔率缺失时仍能打开唯一的归档，保留返回最新的入口", async () => {
    odds.fetchLatestExternalMarketOdds.mockResolvedValue(null);
    odds.fetchExternalMarketOddsHistory.mockResolvedValue({ items: [{ trade_date: "2026-12-09", article_id: "archive" }] });
    odds.fetchExternalMarketOddsSnapshot.mockResolvedValue(null);
    render(<MemoryRouter><MarketOddsSection /></MemoryRouter>);
    const select = await screen.findByRole("combobox");
    fireEvent.change(select, { target: { value: "2026-12-09::archive" } });
    expect(await screen.findByText("所选归档没有可读的事件赔率。")).toBeTruthy();
    expect(odds.fetchExternalMarketOddsSnapshot).toHaveBeenCalledWith("2026-12-09", "archive", expect.anything());
    fireEvent.click(screen.getByRole("button", { name: "回到最新" }));
    expect(await screen.findByText("最新一期没有可读证据，可选择归档快照。")).toBeTruthy();
  });
});
