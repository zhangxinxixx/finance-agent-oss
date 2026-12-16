import { render, screen, fireEvent } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { ApiError } from "@/adapters/apiClient";
import { fetchLatestExternalMarketOdds } from "@/adapters/marketMonitor";
import type { GoldWorkspace } from "@/types/gold-workspace";
import type { MarketMonitorMetric } from "@/types/market-monitor";
import { CrossAssetDrivers, CrossAssetQuotes } from "./CrossAssetDrivers";
import { MarketSectionNav, resolveMarketSection } from "./MarketSectionNav";
import { CrossAssetChart } from "./CrossAssetChart";
import { CROSS_ASSETS } from "./crossAssetModel";

describe("行情工作区", () => {
  it("分组切换保留研究身份，离开政策会期时移除该分区的参数", () => {
    const route = "/market-monitor?tab=odds&policy_at=old&policy_result_at=time&meeting=day&report_id=kept#market-fedwatch";
    const url = new URL(route, "https://test.invalid");
    const active = resolveMarketSection(url.hash, url.search);
    render(<MemoryRouter initialEntries={[route]}><MarketSectionNav active={active} /></MemoryRouter>);
    expect(screen.getByRole("link", { name: "政策预期" }).getAttribute("aria-current")).toBe("page");
    expect(screen.getByRole("link", { name: "资金与需求" }).getAttribute("href")).toBe("/market-monitor?report_id=kept#market-funds");
    expect(screen.getByRole("link", { name: "市场赔率" }).getAttribute("href")).toBe("/market-monitor?report_id=kept#market-odds");
  });

  it("仅用同一观测的时效，真实零和缺失分别展示", () => {
    const metric: MarketMonitorMetric = {
      key: "REAL_10Y", source_symbol: "REAL10Y", label: "实际利率", group: "rates", status: "ok", interpretation: "",
      latest_date: "2026-12-11", latest_value: 2.79, unit: "%", one_week_change: 0, one_month_change: null,
    };
    const older = { key: "REAL10Y", unit: "%", value: 2.79, observed_at: "2026-12-10", status: "stale" } as const;
    const view = (day: string) => <MemoryRouter><CrossAssetDrivers metrics={[metric]}
      factors={[{...older, observed_at: day}] as GoldWorkspace["factors"]} /></MemoryRouter>;
    const result = render(view("2026-12-10"));
    const row = () => screen.getByRole("row", { name: /实际利率/ });
    expect(row().textContent).toContain("独立观测");
    expect([...row().querySelectorAll("td")].map(e => e.textContent)).toEqual(["2.79%", "—", "0 bp", "—", "影响未知", "—", "12-11 · 独立观测"]);
    result.rerender(view("2026-12-11"));
    expect(row().textContent).toContain("陈旧");
  });

  it("区分日变化与利率水平，切换指标同步更新前值、资料和验证条件", () => {
    const metrics = [
      { key:"REAL_10Y", source_symbol:"REAL10Y", latest_value:2.79, unit:"%" },
      { key:"DXY", source_symbol:"DXY", latest_value:105.493, unit:"index" },
      { key:"BRENT", source_symbol:"BRENT_SPOT", latest_value:101.36, unit:"USD/bbl" },
    ].map(metric => ({ ...metric, latest_date:"2026-12-11", status:"ok" })) as MarketMonitorMetric[];
    const factors = metrics.map((metric, i) => ({
      key: metric.source_symbol, observed_at: metric.latest_date, unit: metric.unit, value: metric.latest_value,
      status: i === 2 ? "stale" : "recent", change_window:"1d", change_unit: i === 0 ? "bp" : metric.unit,
      change: [-1, -0.177, 6.17][i], comparison_value: [2.8, 105.67, 95.19][i], impact:"supportive",
      comparison_basis: i === 1 ? "provider_previous_session" : "dated_observation",
      macro_effect:{ basis:i === 0 ? "holding_cost_level" : "unavailable", impact:"pressure" },
    })) as GoldWorkspace["factors"];
    const watch = { conditions:factors.map(f => ({key:f.key, supportive_condition:f.key + " 条件", pressure_condition:"回升"})) } as GoldWorkspace["environment_watch"];
    render(<MemoryRouter><CrossAssetDrivers metrics={metrics} factors={factors} watch={watch} /></MemoryRouter>);
    const detail = screen.getByRole("complementary");
    expect(screen.getByRole("row", {name:/实际利率/}).textContent).toContain("利多成本压制");
    expect(detail.textContent).toContain("REAL10Y 条件");
    fireEvent.click(screen.getByRole("button", {name:"美元指数"}));
    expect(detail.textContent).toMatch(/前收 105.67 点.*供应商未给出前收日期.*DXY 条件/);
    expect(detail.textContent).not.toContain("REAL10Y");
    const dollar = screen.getByRole("row", {name:/美元指数/}).textContent;
    expect(dollar).toMatch(/-0.177 点.*前收日未提供.*日期待核/);
    expect(dollar).not.toContain("利多");
    fireEvent.click(screen.getByRole("button", {name:"Brent 原油"}));
    expect(screen.getByRole("row", {name:/Brent 原油/}).textContent).toContain("+6.17 美元/桶");
    expect(detail.textContent).toContain("观测已陈旧");
    expect(detail.textContent).not.toMatch(/条件|短线变化|利多/);
  });

  it("名义、通胀补偿、实际利率必须同时匹配两端日期才可并排核对", () => {
    const metrics = ["US10Y", "T10YIE", "REAL_10Y"].map((key, i) => ({
      key, source_symbol: i === 2 ? "REAL10Y" : key, latest_date: "2026-12-11",
      latest_value: [4.88, 2.09, 2.79][i], unit: "%", status: "ok",
    })) as MarketMonitorMetric[];
    const view = (previous: string, stale = false) => {
      const factors = metrics.map((m, i) => ({
        key: m.source_symbol, unit: "%", value: m.latest_value, observed_at: m.latest_date,
        change: [-5, -4, -1][i], change_window: "1d", change_unit: "bp",
        comparison_date: i === 1 ? previous : "2026-12-10", status: i === 1 && stale ? "stale" : "recent",
        macro_effect: { basis: "unavailable" },
      })) as GoldWorkspace["factors"];
      return <MemoryRouter><CrossAssetDrivers metrics={metrics} factors={factors} /></MemoryRouter>;
    };
    const {rerender} = render(view("2026-12-10"));
    expect(screen.getAllByRole("definition").map(el => el.textContent)).toEqual(["-5 bp", "-4 bp", "-1 bp"]);
    rerender(view("2026-12-09"));
    expect(screen.queryByText(/利率同日对照/)).toBeNull();
    rerender(view("2026-12-10", true));
    expect(screen.queryByText(/利率同日对照/)).toBeNull();
  });

  it("仅在两端身份相符时呈现定价分歧，参考收盘无效时隐藏现货涨跌", () => {
    const metric = {key:"REAL_10Y", source_symbol:"REAL10Y", latest_value:2.79, latest_date:"2026-12-11", status:"ok", unit:"%"} as MarketMonitorMetric;
    const workspace = {
      price: {key:"XAUUSD", status:"stale", value:3100, unit:"USD/oz", comparison_value:3000,
        comparison_reason:"same_source_previous_close_missing", change_pct:3.33, change_abs:100},
      factors:[{key:"REAL10Y", label:"实际利率", short_term_summary:"回落", comparison_date:"2026-12-10", status:"recent", unit:"%", value:2.79, change:-1, change_unit:"bp", change_window:"1d",
        observed_at:"2026-12-11", impact:"supportive", macro_effect:{basis:"holding_cost_level", impact:"pressure"}}],
    } as GoldWorkspace;
    const {rerender} = render(<CrossAssetQuotes metrics={[metric]} workspace={workspace} />);
    expect(screen.getByRole("heading").textContent).toContain("实际利率回落");
    expect(screen.getByLabelText("各资产最近观测").textContent).not.toMatch(/3.33%|\+100/);
    for (const mismatch of [{ unit:"bp" }, { latest_date:"2026-12-10" }, { latest_value:2.77 }, { is_synthetic:true }, { status:"warn" as const }]) {
      rerender(<CrossAssetQuotes metrics={[{...metric, ...mismatch}]} workspace={workspace} />);
      expect(screen.getByRole("heading").textContent).toContain("待核实");
    }
  });

  it("休市现货不借用另一套报价的日期", () => {
    const workspace = { price: { key:"XAUUSD", status:"stale", market_open:false, value:3100, observed_at:null, unit:"USD/oz" } } as GoldWorkspace;
    const metrics = [{ key:"XAUUSD", latest_value:3200, latest_date:"2026-12-12", status:"ok" }] as MarketMonitorMetric[];
    render(<CrossAssetQuotes workspace={workspace} metrics={metrics} />);
    const quote = screen.getByLabelText("各资产最近观测");
    expect(quote.textContent).toMatch(/休市参考.*陈旧.*3,100.00/);
    expect(quote.textContent).not.toMatch(/3,200|2026-12-12/);
  });

  it("用方向键对照同一天，不能拿上一观测补缺", () => {
    const series = CROSS_ASSETS.map((asset, i) => {
      const points = [1,2].slice(0,i === 1 ? 1 : 2).map(day => ({ day, date: "1970-01-0" + (day + 1),
        raw: 10*i + day, index: 100, source:"archive", version:"version" }));
      return { ...asset, points, baseline:points[0], lineEligible:false, segments:[], reason:"日历未核实" };
    });
    render(<CrossAssetChart calendar={null} series={series} startDate="1970-01-02" endDate="1970-01-31" />);
    const dates = screen.getByRole("combobox", { name:"选择对照日" });
    const dollar = () => screen.getByRole("row", { name:/美元指数/ }).querySelectorAll("td")[1].textContent;
    expect(screen.getByText("最近共同观测日 1970-01-02")).toBeTruthy();
    expect(dollar()).toContain("11.00");
    fireEvent.keyDown(dates, { key:"ArrowRight" });
    expect(dollar()).toBe("—");
    fireEvent.keyDown(dates, { key:"ArrowLeft" });
    expect(dollar()).toContain("11.00");
  });

  it("只接受最新赔率接口定义的无数据响应，其他 404 仍是故障", async () => {
    const reply = vi.fn().mockResolvedValueOnce(Response.json({detail:"External market odds evidence not found"}, {status:404}))
      .mockResolvedValueOnce(Response.json({detail:"Not Found"}, {status:404}));
    vi.stubGlobal("fetch",reply);
    try {
      await expect(fetchLatestExternalMarketOdds()).resolves.toBeNull();
      await expect(fetchLatestExternalMarketOdds()).rejects.toBeInstanceOf(ApiError);
    } finally { vi.unstubAllGlobals(); }
  });
});
