import { fireEvent, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { normalizeGoldWorkspace } from "@/adapters/goldWorkspace";
import { fetchLiveStrategy } from "@/adapters/liveStrategy";
import { normalizeMarketFundsSummary } from "@/adapters/marketFunds";
import { MarketFundsSection } from "@/components/market-monitor/MarketFundsSection";
import { readEChartPalette } from "@/components/charts/EChartBox";
import { marketHistoryKey } from "@/hooks/researchQueryKeys";
import { PriceLevelMap, readOptionLevels } from "@/components/research/PriceLevelMap";
import type { MarketMonitorMetric } from "@/types/market-monitor";
import { FactorAnalysis } from "@/components/research/FactorAnalysis";
import { DashboardMarket, DashboardStrategyStatus } from "./DashboardMarket";
import { DashboardOptionsRates } from "./DashboardOptionsRates";
import { useDashboardOptionReports } from "./useDashboardOptionReports";
import { historyOptions, MarketChartViews } from "@/components/market-monitor/MarketChartViews";
import { DashboardConclusion, DriverReadings, ResearchOutlook } from "./DashboardResearch";

const identity = {
  report_id: "gold_macro_daily:example", run_id: "run", snapshot_id: "frozen", trade_date: "2026-11-02",
  status: "historical", as_of: "2026-11-02T10:00:00Z",
};
const topic = {
  ...identity, key: "credit", group: "funds", label: "信用", basis: "verified_report_topics",
  judgment: "本版信用判断", facts: "事实", transmission: "本版传导", response: "响应",
  alternatives: "本版竞争解释", falsification: "本版反证条件", pending: [],
};
const workspace = normalizeGoldWorkspace({
  schema_version: "gold_workspace.v1", generated_at: "2026-11-04T02:00:00Z",
  price: { key: "XAUUSD", status: "unavailable" },
  factors: [
    { key: "REAL10Y", label: "10Y 实际利率", status: "stale", observed_at: "2026-11-03", source: "treasury_rates",
      impact: "supportive", value: 2.8, unit: "%", change: -1, change_unit: "bp", change_window: "1d" },
    { key: "DXY", label: "美元指数", status: "recent", observed_at: "2026-11-03", source: "cnbc", value: 105,
      change: 0, unit: "index", change_unit: "index", change_window: "1d", impact: "neutral",
      comparison_basis: "provider_previous_session", comparison_value: 105 },
    { key: "RESERVES", label: "银行准备金", status: "recent", observed_at: "2026-11-03", source: "fred", value: 2000,
      change: 10, unit: "B", change_unit: "B", change_window: "1w" },
    { key: "GLD_HOLDINGS", label: "GLD 持金量", status: "stale", observed_at: "2026-11-01", source: "spdr_gld", value: 1040,
      change: 4, unit: "tonnes", change_unit: "tonnes", change_window: "1w" },
    { key: "COT_GOLD_NET", label: "CFTC 净仓", status: "unavailable" },
    { key: "HY_OAS", label: "高收益信用利差", status: "unavailable" },
    { key: "BRENT_SPOT", label: "Brent 现货", status: "unavailable" },
    { key: "T10YIE", label: "10Y 通胀补偿", status: "unavailable" },
    { key: "US10Y", label: "美国 10Y 收益率", status: "unavailable" },
  ],
  research: {
    ...identity, narrative: "同版正文", summary: "本版研究",
    topics: [topic, { ...topic, key: "oil", run_id: "other", judgment: "其他版本的解读" }],
    horizons: { short_term: { ...identity, basis: "report_explicit", summary: "短期跟踪",
      sections: [{ title: "短线分析", content: "| 路径 | 观察什么 | 怎样调整判断 |\n|---|---|---|\n| 修复 | 收回 | 失败则撤回 |" }] } },
  },
  read_status: { options: "timeout" },
  environment_watch: { basis: "latest_observation_comparison", conditions: [{
    key: "DXY", value: 105, label: "美元指数", observed_at: "2026-11-03", unit: "index",
    supportive_condition: "支撑须进一步核对", pressure_condition: "承压须进一步核对",
  }] },
});
const metric: MarketMonitorMetric = {
  key: "REAL_10Y", source_symbol: "REAL10Y", group: "rates", label: "实际",
  latest_date: "2026-11-03", latest_value: 2.8, unit: "%", status: "ok", interpretation: "",
  one_week_change: -0.15, one_month_change: 0.02, snapshot_id: "independent-snapshot",
};

function comparison(metric: MarketMonitorMetric) {
  return <MemoryRouter><FactorAnalysis factors={workspace.factors} price={workspace.price} metrics={[metric]}
    watch={workspace.environment_watch} /></MemoryRouter>;
}

describe("首页分层阅读", () => {
  it("左栏只呈现同版同截止的报告建议，持仓视角、风险和撤回条件均取自原报告", () => {
    const plan = {
      ...identity, schema_version: "research_trade_plan.v1", as_of: "2026-11-02T18:00:00+08:00",
      status: "waiting", execution_ready: false, is_trade_instruction: false,
      current_action: "等待确认，暂不开新单", entry: null, stop_loss: null, targets: [], scenarios: [],
      position_guidance: { flat: "先等回踩", long: "检查原支撑", short: "核对反向收复" },
      attention_points: ["1H 数据缺口：等完整小时线", "15m 数据缺口：等待确认", "确认本版时间"],
    };
    const reading = (changes = {}, bound = true, failed = false) => {
      const report = normalizeGoldWorkspace({ ...workspace, research: {
        ...identity, output_mode: "candidate", review_status: "pending",
        narrative: "# 黄金宏观早报｜观察支撑", summary: "本版结论", trade_plan: { ...plan, ...changes },
        horizons: { short_term: { ...identity, basis: "report_explicit", summary: "观察关键位",
          sections: [{ title: "短线", content: "| 路径 | 观察什么 | 怎样调整判断 |\n|---|---|---|\n| **修复** | 重新站上 | 跌回就撤回 |\n| 延续 | 回抽失败 | 再看低点 |" }] } },
      } }).research;
      return <MemoryRouter><DashboardConclusion current={report} report={report} draftUrl={null}
        editionId={bound ? report.report_id : null} failed={failed} warnings={[]} catalogLoading={false}
        archive={{ archive: null, archivedResearch: null, isFetching: false, error: null, refetch: vi.fn() }} /></MemoryRouter>;
    };
    const { rerender } = render(reading());
    const section = within(screen.getByRole("region", { name: "当时建议" }));
    expect(section.getByText(plan.current_action)).toBeTruthy();
    expect(section.getByText("1H、15m 数据缺口").closest("details")).toBeNull();
    expect(section.getByText(plan.attention_points[0]).closest("details")?.open).toBe(false);
    expect(section.getByText("先等回踩")).toBeTruthy();
    fireEvent.click(section.getByRole("button", { name: "持多" }));
    expect(section.getByText("检查原支撑")).toBeTruthy();
    fireEvent.click(section.getByRole("button", { name: "持空" }));
    expect(section.getByText("核对反向收复")).toBeTruthy();
    expect(section.queryByText("先等回踩")).toBeNull();
    fireEvent.click(section.getByRole("button", { name: "修复" }));
    expect(section.getByText("重新站上")).toBeTruthy();
    expect(section.getByText("跌回就撤回")).toBeTruthy();
    fireEvent.click(section.getByRole("button", { name: "延续" }));
    expect(section.queryByText("跌回就撤回")).toBeNull();
    expect(section.getByText("回抽失败")).toBeTruthy();
    fireEvent.click(section.getByText(/确认条件与风险/));
    expect(section.getByText(plan.attention_points[0]).closest("details")?.open).toBe(true);
    for (const next of [reading({ run_id: "other" }), reading({ as_of: "2026-11-02T10:00:00.000001Z" }),
      reading({ execution_ready: true }), reading({}, false), reading({}, true, true)]) {
      rerender(next);
      expect(screen.queryByText(plan.current_action)).toBeNull();
      expect(screen.queryByText("回抽失败")).toBeNull();
      expect(screen.getByText("本版结论")).toBeTruthy();
    }
  });

  it("右栏独立读取策略，当前行情缺失、过期、重读或失败时不显示已触发", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => Response.json({
      schema_version: "live_strategy.v1", strategy_status: "TRIGGERED", status: "available",
      updated_at: "2026-11-02T10:00:00Z", live_market: { status: "stale" },
      no_trade: { waiting_conditions: ["confirmed_price_event_required"] },
    })));
    try {
      const data = await fetchLiveStrategy();
      const refetch = vi.fn();
      const show = (isLoading: boolean, error: Error | null) => <MemoryRouter>
        <DashboardStrategyStatus marketOpen={false} strategy={{ data, isLoading, error, refetch, now: Date.now() }} />
      </MemoryRouter>;
      const { rerender } = render(show(false, null));
      expect(screen.queryByText("已触发观察")).toBeNull();
      const delayed = screen.getByText(/等待关键位价格事件确认/).closest("details");
      expect(delayed?.open).toBe(false);
      fireEvent.click(screen.getByText("恢复后再核对"));
      expect(delayed?.open).toBe(true);
      rerender(show(true, null));
      expect(screen.getByText("正在核对策略状态…")).toBeTruthy();
      expect(screen.queryByText(/等待关键位价格事件确认/)).toBeNull();
      rerender(show(false, new Error("offline")));
      fireEvent.click(screen.getByRole("button", { name: "重读策略" }));
      expect(refetch).toHaveBeenCalledOnce();
      expect(screen.queryByText("已触发观察")).toBeNull();
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("研究对照只展示后端提供的同版价差，历史稿和现货前收各自独立", () => {
    const current = { ...workspace,
      price: { ...workspace.price, value: 3000, status: "fresh" as const, comparison_value: 2995, change_pct: 0.17 },
      comparison: { status: "available" as const, reference_price: 2980, reference_time: identity.as_of,
        price_change: 20, price_change_pct: 0.67, note: "" },
    };
    const view = (id: string) => <MemoryRouter><DashboardMarket workspace={current} reportId={id} /></MemoryRouter>;
    const { rerender } = render(view(identity.report_id));
    expect(screen.getByText(/较研究参考价 2,980.00 变动 \+20.00/)).toBeTruthy();
    rerender(view("other"));
    expect(screen.queryByText(/较研究参考价/)).toBeNull();
    expect(screen.getByText(/现货与本版研究价暂不可比/)).toBeTruthy();
    expect(screen.getByText("+0.17%")).toBeTruthy();
    expect(screen.queryByText(/需用新行情/)).toBeNull();
  });

  it("去掉价格主图，矩阵按需读现货结构梯，行情窗口错版时仍保留独立期权公告", () => {
    const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } });
    client.setQueryData(marketHistoryKey("1W", 7), {
      timeframe: "1M", source_timeframe: "1d",
      series: [{ date: "2026-12-11", xauusd_ohlc: { open: 1111, high: 1123, low: 1098, close: 1101 } }],
    });
    const bulletin = { ...workspace, read_status: { ...workspace.read_status!, options: "completed" as const },
      cme_structure: { ...workspace.cme_structure, status: "historical" as const, trade_date: "2026-12-10",
        levels: [{ role: "primary_support", label: "主要支撑墙", price: 3500, lower: null, upper: null,
          expiry: "JAN27", meaning: "独立期货坐标", invalidation: [] }] } };
    function Structure({ failed }: { failed: boolean }) {
      const reports = useDashboardOptionReports(false);
      return <>
        <DashboardOptionsRates workspace={bulletin} reports={reports} optionsPending={false} optionsError={failed ? "timeout" : undefined} />
        <FactorAnalysis factors={bulletin.factors} price={bulletin.price} watch={bulletin.environment_watch} report={null} editionId={null}
          />
      </>;
    }
    const view = (failed: boolean) => <MemoryRouter><QueryClientProvider client={client}><Structure failed={failed} /></QueryClientProvider></MemoryRouter>;
    const { rerender } = render(view(false));
    expect(screen.queryByText(/价格结构主图|在主图查看走势|下一次观测看什么/)).toBeNull();
    expect(screen.queryByLabelText("XAUUSD 空间尺")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /黄金现货 XAUUSD/ }));
    expect(screen.getByRole("heading", { name: "核心十维" })).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toContain("历史数据的窗口或频率不符");
    expect(screen.getByLabelText("XAUUSD 空间尺").textContent).not.toMatch(/3,500|1,123/);
    expect(screen.getByLabelText("独立的 GC 期货结构").textContent).toMatch(/2026-12-10.*历史参考.*3,500/);
    expect(screen.getByLabelText("期权分析").compareDocumentPosition(screen.getByLabelText("利率曲线与信用利差")))
      .toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(screen.getByLabelText("全部期权结构").textContent).toContain("3,500");
    rerender(view(true));
    expect(screen.queryByText("3,500.0")).toBeNull();
    expect(screen.getByText("期权公告读取失败")).toBeTruthy();
    expect(screen.getByText("缺少同日的 2Y、10Y 和 30Y 名义利率")).toBeTruthy();
  });

  it("从 CFTC 仅期货读数进入持仓，缺少该口径时保留缺口，不能借合并口径或其他日期", () => {
    const home = render(comparison(metric));
    fireEvent.click(screen.getByRole("button", { name: /CFTC/ }));
    const path = screen.getByRole("link", { name: /CFTC/ }).getAttribute("href")!;
    expect(path).toBe("/market-monitor?cot=futures_only#market-funds");
    home.unmount();

    const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } });
    const combined = { status: "available", report_type: "combined", managed_money_net: 51001, report_date: "2026-11-03" };
    const data = normalizeMarketFundsSummary({ cot: { reports: { combined, futures_only: combined } } });
    expect(data.cot.reports.futures_only).toBeNull();
    client.setQueryData(["market-summary", "funds"], data);
    render(<QueryClientProvider client={client}><MemoryRouter initialEntries={[path]}>
      <MarketFundsSection metrics={[{ ...metric, key: "COT_GOLD_NET", latest_value: 41001, unit: "contracts" }]} />
    </MemoryRouter></QueryClientProvider>);
    const strip = screen.getByRole("region", { name: "CFTC 管理基金持仓" });
    expect(strip.textContent).toContain("仅期货");
    expect(strip.textContent).not.toMatch(/51,001|41,001/);
    fireEvent.click(screen.getByRole("button", { name: "期货与期权合并" }));
    expect(strip.textContent).toContain("51,001");
    expect(strip.textContent).not.toContain("41,001");
  });

  it("独立报价缺同源前收时不显示涨跌，行情详情保留跨资产专题入口", () => {
    const price = { ...workspace.price, value: 3000, status: "stale" as const, market_open: false,
      source: "twelvedata_xauusd_5m", observed_at: "2026-11-03T22:00:00Z",
      comparison_reason: "same_source_previous_close_missing", change_pct: 1.5 };
    render(<MemoryRouter><DashboardMarket workspace={{ ...workspace, price }} /></MemoryRouter>);
    expect(screen.getByText("3,000.00")).toBeTruthy();
    expect(screen.getByText("休市参考 · 陈旧")).toBeTruthy();
    expect(screen.getByText("缺同源前收")).toBeTruthy();
    expect(screen.getByRole("link", { name: "行情详情" }).getAttribute("href")).toBe("/market-monitor?chart=candlestick#market-cross-asset");
    expect(screen.queryByRole("group", { name: /历史指标与图表样式/ })).toBeNull();
    expect(screen.queryByText("+1.50%")).toBeNull();
  });

  it("十维矩阵保留现货和九个固定因子，缺失和陈旧观测不参与方向计数", () => {
    const price = { ...workspace.price, status: "fresh" as const, value: 3729.09657, unit: "USD/oz",
      impact: "pressure" as const, change: 1, change_unit: "%", comparison_reason: "same_source_previous_close_missing" };
    render(<MemoryRouter><FactorAnalysis factors={workspace.factors} price={price} metrics={[metric]}
      watch={workspace.environment_watch} /></MemoryRouter>);
    expect(screen.getByRole("heading", { name: "核心十维" })).toBeTruthy();
    const table = within(screen.getByRole("table"));
    expect(table.getAllByRole("row")).toHaveLength(11);
    expect(screen.getByText("偏空压制 1")).toBeTruthy();
    expect(screen.getByText("边际支撑 0")).toBeTruthy();
    expect(screen.getByText("陈旧 2")).toBeTruthy();
    expect(table.getByRole("row", { name: /黄金现货/ }).textContent).toContain("3,729.10");
    expect(table.getByRole("row", { name: /黄金现货/ }).textContent).not.toContain("+1");
    expect(table.getByRole("row", { name: /Brent/ }).textContent).toContain("缺失");
    fireEvent.click(table.getByRole("button", { name: /美元指数/ }));
    expect(table.getByRole("link", { name: /利率与美元/ }).getAttribute("href")).toBe("/rates-dollar");
    expect(screen.queryByRole("button", { name: "日周月对比" })).toBeNull();
  });

  it("多周期按单位和窗口展示，陈旧观测不能投票，真实零值和缺口分开", () => {
    const { rerender } = render(comparison(metric));
    const row = (label: string) => within(screen.getByRole("row", { name: new RegExp(label) }))
      .getAllByRole("cell").map(td => td.textContent);
    expect(row("10Y 实际").slice(3, 7)).toEqual(["-1 bp", "-15 bp", "+2 bp", "陈旧"]);
    expect(row("10Y 实际")[1]).toContain("2.80%2026-11-03");
    expect(row("美元指数").slice(3, 6)).toEqual(["0 点", "—", "—"]);
    expect(row("美元指数")[2]).toContain("前收日未提供");
    expect(row("银行准备金")[1]).toContain("2,000 十亿美元");
    expect(row("银行准备金").slice(3, 6)).toEqual(["—", "+10 十亿美元", "—"]);
    expect(row("GLD").slice(3, 6)).toEqual(["—", "+4 吨", "—"]);
    fireEvent.click(screen.getByRole("button", { name: /10Y 实际利率/ }));
    expect(screen.getByText("independent-snapshot")).toBeTruthy();
    for (const mismatch of [{ latest_date: "2026-11-02" }, { latest_value: 2.9 }, { unit: "bp" },
      { source_symbol: "REAL_10Y" }, { source_symbol: undefined }, { is_synthetic: true }]) {
      rerender(comparison({ ...metric, ...mismatch }));
      expect(row("10Y 实际").slice(4, 6)).toEqual(["—", "—"]);
    }
  });

  it("矩阵只并列本版报告的依据和改判条件，错版和未绑定的研究不进入观测行", () => {
    const matrix = (id: string | null) => <MemoryRouter><FactorAnalysis factors={workspace.factors} price={workspace.price} watch={workspace.environment_watch} report={workspace.research}
      editionId={id} /></MemoryRouter>;
    const { rerender } = render(matrix(identity.report_id));
    fireEvent.click(screen.getByRole("button", { name: /高收益信用利差/ }));
    expect(screen.getByRole("row", { name: /高收益信用利差/ }).textContent).toContain("缺失");
    expect(screen.getByText("事实")).toBeTruthy();
    expect(screen.getByText(/本版反证条件/)).toBeTruthy();
    expect(screen.getByText(/截至 2026-11-02 18:00:00 北京时间/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "查看历史研究依据" }).getAttribute("href"))
      .toBe("/dashboard/analysis?report_id=gold_macro_daily%3Aexample#topic-credit");
    for (const id of ["different-report", null]) {
      rerender(matrix(id));
      expect(screen.queryByText("事实")).toBeNull();
      expect(screen.queryByText(/本版反证条件/)).toBeNull();
    }
    rerender(matrix(identity.report_id));
    fireEvent.click(screen.getByRole("button", { name: /Brent 现货/ }));
    expect(screen.queryByText("事实")).toBeNull();
    expect(screen.queryByText(/其他版本的解读/)).toBeNull();
  });

  it("筛选阈值后仍同屏展示日周月，统计覆盖核心十维，条件消失后恢复全部行", () => {
    const matrix = (watch: typeof workspace.environment_watch) => <MemoryRouter>
      <FactorAnalysis factors={workspace.factors} price={workspace.price} watch={watch} />
    </MemoryRouter>;
    const view = render(matrix(workspace.environment_watch));
    const toggle = screen.getByRole("checkbox", { name: "只看有阈值的因子" });
    fireEvent.click(toggle);
    expect(screen.getAllByRole("row")).toHaveLength(2);
    expect(screen.getByRole("row", { name: /美元指数/ }).textContent).toContain("承压须进一步核对");
    expect(screen.getByText("核心行 10/10")).toBeTruthy();
    expect(screen.getAllByRole("columnheader").slice(3, 6).map(node => node.textContent)).toEqual(["日变动", "周变动", "月变动"]);
    view.rerender(matrix({ ...workspace.environment_watch, conditions: [] }));
    expect(screen.queryByRole("checkbox")).toBeNull();
    expect(screen.getAllByRole("row")).toHaveLength(11);
  });

  it("同版判断可切换传导、分歧和验证，保留情景撤回条件和研究链接", () => {
    const props = { report: workspace.research, editionId: identity.report_id };
    render(<MemoryRouter><DriverReadings {...props} /><ResearchOutlook {...props} /></MemoryRouter>);
    expect(screen.queryByText("其他版本的解读")).toBeNull();
    expect(screen.getByText("本版信用判断")).toBeTruthy();
    const row = within(screen.getByRole("row", { name: /信用风险/ }));
    expect(row.getByText("本版竞争解释")).toBeTruthy();
    expect(row.getByText("本版反证条件")).toBeTruthy();
    expect(screen.getByRole("button", { name: "综合对照" }).getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: "判断" }));
    expect(screen.queryByText("本版竞争解释")).toBeNull();
    for (const [button, expected] of [["数据依据", "事实"], ["传导", "本版传导"], ["市场反应", "响应"], ["分歧", "本版竞争解释"], ["验证", "本版反证条件"]]) {
      fireEvent.click(screen.getByRole("button", { name: button }));
      expect(screen.getByText(expected)).toBeTruthy();
    }
    expect(screen.getByText("失败则撤回")).toBeTruthy();
    expect(screen.getByText(/当时的短线情景/)).toBeTruthy();
    expect(screen.getByText(/报告原文（截至 2026-11-02 18:00 北京时间/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "信用风险" }).getAttribute("href"))
      .toBe("/dashboard/analysis?report_id=gold_macro_daily%3Aexample#topic-credit");
  });

  it("单项走势图在跨资产专题打开，拒绝错版时间窗，缺日线时保留其他专题入口", () => {
    const client = new QueryClient();
    const initial = "/market-monitor?chart=candlestick&tag=a#market-cross-asset";
    function display(timeframe: string) {
      client.setQueryData(marketHistoryKey("1M", 30), { timeframe, source_timeframe: "1d", series: [] });
      return render(<QueryClientProvider client={client}><MemoryRouter initialEntries={[initial]}>
        <MarketChartViews observations={[]}>{null}</MarketChartViews>
      </MemoryRouter></QueryClientProvider>);
    }
    const chart = display("30D");
    expect(screen.getByRole("alert").textContent).toContain("历史数据的窗口或频率不符");
    chart.unmount();
    display("1M");
    expect(screen.getByRole("status").textContent).toContain("可比观测不足");
    expect(screen.getByRole("button", { name: "重新加载" })).toBeTruthy();
    expect(screen.getByRole("link", { name: "历史对照" }).getAttribute("href")).toBe("/market-monitor?chart=history&tag=a#market-cross-asset");
    expect(screen.getByRole("link", { name: "关键变化" }).getAttribute("href")).toBe("/market-monitor?tag=a#market-cross-asset");
    expect(screen.getByRole("link", { name: "美债曲线" }).getAttribute("href")).toBe("/rates-dollar?section=curve");
  });

  it("两种实际利率保留各自缺口，缺少连续日历时只画点", () => {
    const option = historyOptions([
      { date: "2026-11-01", REAL10Y: 2, REAL_10Y: null },
      { date: "2026-11-02", REAL10Y: null, REAL_10Y: 2.4 },
      { date: "2026-11-03", REAL10Y: 2.1, REAL_10Y: 2.5 },
    ], undefined, "rates", readEChartPalette());
    expect(option.series).toMatchObject([
      { data: [2, null, 2.1], connectNulls: false, lineStyle: { width: 0 } },
      { data: [null, 2.4, 2.5], connectNulls: false, lineStyle: { width: 0 } },
    ]);
  });

  it("行情页仍保留日 K，缺报日不补蜡烛", () => {
    const points = [
      { date: "2026-12-08", xauusd_ohlc: { open: 3700, close: 3710, low: 3690, high: 3720 }, DXY: 105 },
      { date: "2026-12-09", xauusd_ohlc: null, DXY: 106 },
    ];
    const palette = readEChartPalette();
    const price = historyOptions(points, undefined, "candlestick", palette);
    expect(price.series).toMatchObject([{
      data: [[3700, 3710, 3690, 3720], [null, null, null, null]],
    }]);
    expect(historyOptions(points, undefined, "dxy", palette).series).toMatchObject([{ data: [105, 106] }]);
  });

  it("期权超时不借旧墙位，保留独立现货与后端比较条件", () => {
    const stale = { ...workspace, cme_structure: { ...workspace.cme_structure, status: "historical" as const,
      levels: [{ role: "primary_support", label: "不应显示", price: 3800, lower: null, upper: null, expiry: null, meaning: "", invalidation: [] }] } };
    const options = readOptionLevels(stale, false);
    render(<MemoryRouter><PriceLevelMap options={options} />
      <DashboardMarket workspace={{ ...workspace, price: { ...workspace.price, value: 2.5 } }} />
      <FactorAnalysis price={workspace.price} factors={workspace.factors} watch={workspace.environment_watch}
        metrics={[]} /></MemoryRouter>);
    expect(screen.getByText("期权公告读取超时")).toBeTruthy();
    expect(screen.queryByText("不应显示")).toBeNull();
    expect(screen.getByText("2.50")).toBeTruthy();
    expect(screen.getByText("支撑须进一步核对")).toBeTruthy();
    expect(screen.queryByText(/触发概率|偏向缓冲|下一次观测看什么/)).toBeNull();
  });


  it("同表展示日周月及观察阈值，30Y 独立占一行且不计入核心十维", () => {
    const factors = [["US10Y", 4.88], ["US30Y", 5.26], ["REAL10Y", 2.79]].map(([key, value]) =>
      ({ key, label: key, value, unit: "%", source: "treasury_rates", status: "recent", observed_at: "2026-12-11", impact: "supportive" }));
    const conditions = factors.map(fact => ({ ...fact,
      supportive_condition: "低于" + fact.value + "%并持续回落", pressure_condition: "高于" + fact.value + "%并持续上行" }));
    const data = normalizeGoldWorkspace({ schema_version: "gold_workspace.v1", factors,
      generated_at: "2026-12-12T09:00:00Z", price: { key: "XAUUSD", status: "unavailable" },
      environment_watch: { basis: "latest_observation_comparison", conditions, note: "等待连续验证" } });
    render(<MemoryRouter><FactorAnalysis factors={data.factors} price={data.price} watch={data.environment_watch}
      metrics={[]} /></MemoryRouter>);
    expect(screen.getByText("边际支撑 2")).toBeTruthy();
    expect(screen.getAllByRole("row")).toHaveLength(5);
    expect(screen.getByRole("columnheader", { name: "转多 / 转空观察阈值" })).toBeTruthy();
    const nominal = screen.getByRole("row", { name: /10Y 名义收益率/ });
    expect(nominal.textContent).toContain("转空高于4.88%并持续上行");
    expect(nominal.textContent).not.toContain("5.26");
    expect(screen.getByRole("row", { name: /US30Y/ }).textContent).toContain("转多低于5.26%并持续回落");
    const real = screen.getByRole("row", { name: /REAL10Y/ });
    expect(real.textContent).toContain("低于2.79%并持续回落");
    expect(real.textContent).not.toContain("5.26");
    expect(screen.getByText("等待连续验证")).toBeTruthy();
  });

  it("比较日、单位、读数不一致或陈旧时，不把其他观测的条件贴在当前行", () => {
    const supplied = workspace.environment_watch.conditions[0];
    for (const patch of [{ observed_at: "2026-11-02" }, { unit: "%" }, { value: 109 }]) {
      const result = normalizeGoldWorkspace({ ...workspace, environment_watch: {
        ...workspace.environment_watch, conditions: [{ ...supplied, ...patch }],
      } });
      expect(result.environment_watch.conditions).toHaveLength(0);
    }
    const result = normalizeGoldWorkspace({ ...workspace, factors: workspace.factors.map(f => ({ ...f, status: "stale" })) });
    expect(result.environment_watch.conditions).toHaveLength(0);
  });
});
