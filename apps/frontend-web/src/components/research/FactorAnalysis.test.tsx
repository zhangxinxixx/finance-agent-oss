import { fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import { normalizeGoldWorkspace } from "@/adapters/goldWorkspace";
import type { GoldFact } from "@/types/gold-workspace";
import { FactorAnalysis, mapGoldImpactTone } from "./FactorAnalysis";

function fact(partial: Partial<GoldFact> & Pick<GoldFact, "key" | "label" | "status" | "impact">): GoldFact {
  return {
    value: null,
    unit: "",
    change: null,
    change_unit: "",
    change_window: null,
    change_abs: null,
    change_pct: null,
    comparison_date: null,
    comparison_value: null,
    comparison_basis: null,
    market_open: null,
    observed_at: null,
    retrieved_at: null,
    source: null,
    frequency: "daily",
    interpretation: "",
    short_term_summary: "",
    macro_effect: { impact: "unconfirmed", summary: "长期方向需补齐可比数据。", change: null, unit: "", window: null, basis: "unavailable" },
    source_refs: [],
    ...partial,
  };
}

const liveShaped = [
  fact({
    key: "US10Y", label: "美国 10Y 收益率", status: "recent", impact: "supportive",
    value: 4.88, unit: "%", change: -5, change_unit: "bp", change_window: "1d",
    comparison_date: "2026-12-10", comparison_value: 4.93, comparison_basis: "dated_observation",
    observed_at: "2026-12-11", source: "treasury_rates",
    interpretation: "日度观测下降。名义融资成本变化；实际利率须单独核验，不能将这段变动全部归因于实际利率。",
    short_term_summary: "收益率日度下降，黄金短线压力缓解。",
    macro_effect: {
      impact: "supportive", summary: "收益水平4.88%；持金机会成本仍形成约束。近月下降10bp。",
      change: -10, unit: "bp", window: "1mo", basis: "holding_cost_level",
    },
  }),
  fact({
    key: "DXY", label: "美元指数", status: "recent", impact: "supportive",
    value: 105.493, unit: "index", change: -0.177, change_unit: "index", change_window: "1d",
    comparison_value: 105.67, comparison_basis: "provider_previous_session",
    observed_at: "2026-12-11", source: "cnbc",
    interpretation: "日度观测下降。美元或实际持有成本的变化影响黄金修复条件，不能单独确认价格方向。",
    short_term_summary: "日度下降，黄金短线压力缓解。",
  }),
  fact({
    key: "COT_GOLD_NET", label: "CFTC 管理基金净持仓", status: "recent", impact: "supportive",
    value: 98851, unit: "contracts", change: 6557, change_unit: "contracts", change_window: "1w",
    observed_at: "2026-12-08", source: "cftc",
    interpretation: "周度观测上升。这项数据反映披露期间的资金变化。",
    short_term_summary: "周度资金参与增加，支持配置承接；不证明日内买卖盘。",
  }),
  fact({
    key: "T10YIE", label: "10Y 通胀补偿", status: "recent", impact: "mixed",
    value: 2.09, unit: "%", change: -4, change_unit: "bp", change_window: "1d",
    comparison_date: "2026-12-10", comparison_value: 2.13, comparison_basis: "dated_observation",
    observed_at: "2026-12-11", source: "fred",
    interpretation: "日度观测下降。通胀补偿还包含风险与流动性溢价，需配合实际利率和美元判断。",
    short_term_summary: "日度下降，多条传导并存，尚不能确定黄金方向。",
    macro_effect: {
      impact: "mixed", summary: "近月下降11bp；通胀、需求与资金传导需共同判断。",
      change: -11, unit: "bp", window: "1mo", basis: "monthly_comparison",
    },
  }),
  fact({
    key: "ZERO_SPREAD", label: "零值利差", status: "recent", impact: "neutral",
    value: 0, unit: "%", change: 0, change_unit: "bp", change_window: "1d",
    comparison_date: "2026-12-10", comparison_value: 0, comparison_basis: "dated_observation",
    observed_at: "2026-12-11", source: "fred",
    interpretation: "读数为零，不是缺口。",
  }),
  fact({
    key: "OPEN_Q", label: "待确认因子", status: "recent", impact: "unconfirmed",
    value: 1.5, unit: "%", comparison_date: "2026-12-10", comparison_value: 1.2,
    observed_at: "2026-12-11", source: "fred",
    interpretation: "方向尚未写入。",
  }),
  fact({
    key: "HY_DEMO", label: "承压样例", status: "fresh", impact: "pressure",
    value: 3.2, unit: "%", change: 2, change_unit: "bp", change_window: "1d",
    comparison_date: "2026-12-10", comparison_value: 3,
    observed_at: "2026-12-11T08:00:00Z", source: "fred",
    interpretation: "利差走阔的已记录说明。",
  }),
  fact({
    key: "WTI_SPOT", label: "WTI 原油现货", status: "stale", impact: "supportive",
    value: 84.21, unit: "USD/bbl", change: 0.63, change_unit: "USD/bbl", change_window: "1d",
    comparison_date: "2026-12-07", comparison_value: 83.58, comparison_basis: "dated_observation",
    observed_at: "2026-12-08", source: "fred",
    interpretation: "历史观测，需更新后再判断当前影响。日度观测上升。能源成本、政策压力与避险需求可能相互抵消；此为原油现货，非期货或柴油价差。",
    short_term_summary: "数据需更新，当前短线影响未确认。",
  }),
  fact({
    key: "GLD_HOLDINGS", label: "SPDR 黄金 ETF（GLD）官方持金", status: "stale", impact: "unconfirmed",
    value: 1034.43, unit: "tonnes", change: 1.71, change_unit: "tonnes", change_window: "1w",
    observed_at: "2026-12-10", source: "ssga_gld",
    interpretation: "历史观测，需更新后再判断当前影响。周度观测上升。这项数据反映披露期间的资金变化。",
    short_term_summary: "数据需更新，当前短线影响未确认。",
  }),
  fact({
    key: "MISSING_OIL", label: "缺失原油", status: "unavailable", impact: "supportive",
    value: null, unit: "USD/bbl", observed_at: null, source: "fred",
    interpretation: "没有读数。",
  }),
  fact({
    key: "NO_META", label: "未核验指标", status: "unverified", impact: "supportive",
    value: 1.25, unit: "%",
    interpretation: "缺少来源和时间，不能当作当前方向。",
  }),
];

function countOf(label: string): number {
  const button = screen.getByRole("button", { name: new RegExp(`^${label} \\((\\d+)\\)$`) });
  return Number(/\((\d+)\)/.exec(button.textContent ?? "")?.[1]);
}

function names(): string[] {
  return [...document.querySelectorAll("tbody tr td:first-child strong")].map((node) => node.textContent ?? "");
}

describe("全因子证据矩阵", () => {
  it("保留影响色调导出，中性仍不是支撑或承压", () => {
    expect(mapGoldImpactTone("supportive")).toBe("support");
    expect(mapGoldImpactTone("pressure")).toBe("pressure");
    expect(mapGoldImpactTone("mixed")).toBe("mixed");
    expect(mapGoldImpactTone("neutral")).toBe("unknown");
    expect(mapGoldImpactTone("unconfirmed")).toBe("unknown");
  });

  it("分类互斥并标出行数，陈旧和未核验不再进入待确认或当前方向", async () => {
    const user = userEvent.setup();
    render(<MemoryRouter><FactorAnalysis factors={liveShaped} /></MemoryRouter>);
    const matrix = screen.getByRole("region", { name: "全因子证据矩阵" });
    expect(matrix).toBeTruthy();
    expect(matrix.textContent).not.toContain("滞后");
    expect(countOf("全部")).toBe(liveShaped.length);
    const exclusive = ["偏多支撑", "偏空承压", "信号分歧", "中性", "待确认", "陈旧", "缺失", "未核验"];
    expect(exclusive.reduce((sum, label) => sum + countOf(label), 0)).toBe(liveShaped.length);
    expect(countOf("待确认")).toBe(1);
    expect(countOf("陈旧")).toBe(2);
    expect(countOf("中性")).toBe(1);
    expect(countOf("缺失")).toBe(1);
    expect(countOf("未核验")).toBe(1);

    await user.click(screen.getByRole("button", { name: "待确认 (1)" }));
    expect(screen.getByText("待确认因子")).toBeTruthy();
    expect(screen.queryByText("WTI 原油现货")).toBeNull();
    expect(screen.queryByText("SPDR 黄金 ETF（GLD）官方持金")).toBeNull();
    expect(screen.queryByText("缺失原油")).toBeNull();
    expect(screen.queryByText("未核验指标")).toBeNull();

    const staleButton = screen.getByRole("button", { name: "陈旧 (2)" });
    staleButton.focus();
    await user.keyboard("{Enter}");
    expect(staleButton.getAttribute("aria-pressed")).toBe("true");
    const wti = screen.getByRole("row", { name: /WTI 原油现货/ });
    expect(within(wti).getByText("陈旧")).toBeTruthy();
    expect(within(wti).getByText(/历史观测，需更新后再判断当前影响/)).toBeTruthy();
    expect(within(wti).queryByText("偏多支撑")).toBeNull();
    expect(within(wti).queryByText("待确认")).toBeNull();
    expect(within(wti).queryByText("数据需更新，当前短线影响未确认。")).toBeNull();
    expect(within(wti).queryByText(/长期方向需补齐可比数据/)).toBeNull();
    expect(screen.getByText(/历史观测，需更新后再判断当前影响。周度观测上升/)).toBeTruthy();

    await user.click(screen.getByRole("button", { name: "偏多支撑 (3)" }));
    expect(screen.queryByText("WTI 原油现货")).toBeNull();
    expect(screen.getByText("美国 10Y 名义收益率")).toBeTruthy();
    expect(screen.getByText("CFTC 管理基金净持仓（仅期货）")).toBeTruthy();
    expect(screen.getByText("不证明日内买卖盘。")).toBeTruthy();
    expect(screen.queryByText(/支持配置承接/)).toBeNull();

    await user.click(screen.getByRole("button", { name: "中性 (1)" }));
    const zero = screen.getByRole("row", { name: /零值利差/ });
    expect(within(zero).getByText("中性")).toBeTruthy();
    expect(within(zero).queryByText("无值")).toBeNull();
    expect(within(zero).queryByText("未提供")).toBeNull();
    expect(zero.querySelector("[data-reading='zero']")?.textContent).toBe("0%");
    expect(within(zero).getAllByText("0%")).toHaveLength(2);
    expect(zero.querySelector('[data-column="day"]')?.textContent).toBe("0 bp");

    await user.click(screen.getByRole("button", { name: "缺失 (1)" }));
    const missing = screen.getByRole("row", { name: /缺失原油/ });
    expect(within(missing).getByText("缺失")).toBeTruthy();
    expect(within(missing).getByText("无值")).toBeTruthy();
    expect(within(missing).getByText("未提供")).toBeTruthy();
    expect(within(missing).queryByText("偏多支撑")).toBeNull();
    expect(missing.querySelector("[data-reading='zero']")).toBeNull();

    await user.click(screen.getByRole("button", { name: "未核验 (1)" }));
    const unverified = screen.getByRole("row", { name: /未核验指标/ });
    expect(within(unverified).getByText("未核验")).toBeTruthy();
    expect(within(unverified).getByText("无观测时间")).toBeTruthy();
    expect(within(unverified).queryByText("偏多支撑")).toBeNull();
  });

  it("对照原读数、比较期和传导，零值不写成无值，陈旧说明不被删掉", async () => {
    const user = userEvent.setup();
    render(<MemoryRouter><FactorAnalysis factors={liveShaped} /></MemoryRouter>);

    const nominal = screen.getByRole("row", { name: /美国 10Y 名义收益率/ });
    expect(within(nominal).getByText("美国财政部 · US10Y")).toBeTruthy();
    expect(within(nominal).getByText("2026-12-11（仅日期）")).toBeTruthy();
    expect(within(nominal).getByText("4.88%")).toBeTruthy();
    expect(within(nominal).getByText("2026-12-10")).toBeTruthy();
    expect(within(nominal).getByText("4.93%")).toBeTruthy();
    const expand = within(nominal).getByRole("button");
    await user.click(expand);
    expect(screen.getByText(/持金机会成本仍形成约束/)).toBeTruthy();
    await user.click(expand);
    expect(within(nominal).queryByText("收益率日度下降，黄金短线压力缓解。")).toBeNull();
    expect(screen.queryByText("美国 10Y 收益率")).toBeNull();

    const dollar = screen.getByRole("row", { name: /美元指数/ });
    expect(within(dollar).getByText("前收日未提供")).toBeTruthy();
    expect(within(dollar).getByText("105.67 点")).toBeTruthy();
    expect(within(dollar).queryByText("日度下降，黄金短线压力缓解。")).toBeNull();

    const gld = screen.getByRole("row", { name: /GLD/ });
    expect(within(gld).getByText("未提供")).toBeTruthy();
    expect(within(gld).getByText(/周度观测上升/)).toBeTruthy();

    const pressure = screen.getByRole("row", { name: /承压样例/ });
    expect(within(pressure).getByText(/北京时间/)).toBeTruthy();
    expect(within(pressure).getByText("偏空承压")).toBeTruthy();
    expect(within(pressure).queryByText("仅日期")).toBeNull();

    const header = screen.getByRole("columnheader", { name: "最新读数" });
    expect(header.getAttribute("aria-sort")).toBe("none");
    const sortButton = within(header).getByRole("button", { name: "最新读数" });
    sortButton.focus();
    await user.keyboard("{Enter}");
    expect(header.getAttribute("aria-sort")).toBe("ascending");
    const ordered = names();
    expect(ordered[0]).toBe("零值利差");
    expect(ordered[ordered.length - 1]).toBe("缺失原油");
    expect(ordered.indexOf("零值利差")).toBeLessThan(ordered.indexOf("未核验指标"));
    expect(ordered.indexOf("美国 10Y 名义收益率")).toBeLessThan(ordered.indexOf("WTI 原油现货"));

    fireEvent.change(screen.getByRole("searchbox", { name: "搜索因子名称、来源或解释…" }), { target: { value: "美国财政部" } });
    expect(screen.getByText("美国 10Y 名义收益率")).toBeTruthy();
    expect(screen.queryByText("美元指数")).toBeNull();
    expect(screen.getByText("共 1 条")).toBeTruthy();
  });

  it("工作台归一化后的陈旧项仍只出现在陈旧筛选", async () => {
    const user = userEvent.setup();
    const factors = normalizeGoldWorkspace({
      schema_version: "gold_workspace.v1",
      generated_at: "2026-12-12T01:00:00Z",
      price: { key: "XAUUSD", status: "unavailable" },
      factors: [
        {
          key: "WTI_SPOT", label: "WTI 原油现货", status: "stale", impact: "supportive",
          value: 84.21, unit: "USD/bbl", observed_at: "2026-12-08", source: "fred",
          interpretation: "历史观测，需更新后再判断当前影响。日度观测上升。",
        },
        {
          key: "OPEN_Q", label: "待确认因子", status: "recent", impact: "unconfirmed",
          value: 1.5, unit: "%", observed_at: "2026-12-11", source: "fred",
          interpretation: "方向尚未写入。",
        },
      ],
    }).factors;
    expect(factors.find((item) => item.key === "WTI_SPOT")?.impact).toBe("unconfirmed");
    render(<FactorAnalysis factors={factors} />);
    expect(countOf("待确认")).toBe(1);
    expect(countOf("陈旧")).toBe(1);
    expect(countOf("偏多支撑")).toBe(0);
    await user.click(screen.getByRole("button", { name: "陈旧 (1)" }));
    expect(screen.getByText(/历史观测，需更新后再判断当前影响/)).toBeTruthy();
    expect(screen.queryByText("待确认因子")).toBeNull();
  });
});
