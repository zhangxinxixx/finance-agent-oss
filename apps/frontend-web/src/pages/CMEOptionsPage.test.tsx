import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, useLocation, useNavigate } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import * as api from "@/adapters/apiClient";
import fixtures from "../../scripts/fixtures/cme-quality-context.json";
import { buildUnifiedStrikeRows } from "@/components/cme-options/CMEV338ChainTabs";
import { fetchCMEChainWindow, fetchCMEOptionsData, fetchCMEOptionsDecision } from "@/adapters/cmeOptions";
import { CMEOptionsPage } from "./CMEOptionsPage";

const { research, failed_total: observation } = fixtures.cases;

function Navigation() {
  const { search } = useLocation();
  const navigate = useNavigate();
  return <><output data-testid="query">{search}</output><button onClick={() => navigate(-1)}>后退</button></>;
}

function openPage(search = "", overrides: {
  revision?: string;
  decision?: Record<string, unknown>;
  snapshot?: Record<string, unknown>;
  priorSnapshot?: Record<string, unknown> | (() => Promise<unknown>);
  quality?: Record<string, unknown>;
  bulletin?: Record<string, unknown>;
  chain?: Record<string, unknown>;
} = {}) {
  const request = vi.spyOn(api, "fetchJson").mockImplementation(async path => {
    const url = new URL(path, "https://test.invalid");
    const observed = url.searchParams.get("date") === observation.trade_date;
    switch (url.pathname) {
      case "/api/options/dates": return { dates: overrides.priorSnapshot ? [research.trade_date, "2026-10-21"] : [research.trade_date] };
      case "/api/options/observation-dates": return { dates: [observation.trade_date] };
      case "/api/options/observations": return observed ? observation.snapshot : null;
      case "/api/options/snapshot":
        if (observed) throw new api.ApiError("blocked", { status: 409, url: path });
        if (url.searchParams.get("date") === "2026-10-21" && overrides.priorSnapshot) {
          return typeof overrides.priorSnapshot === "function" ? overrides.priorSnapshot() : overrides.priorSnapshot;
        }
        return {
          ...research.snapshot, quality_snapshot_id: research.snapshot.snapshot_id,
          active_expiries: ["DEC26", "JAN27"], ...overrides.snapshot,
        };
      case "/api/options/quality": return observed ? observation.quality : { ...research.quality, ...overrides.quality };
      case "/api/options/decision": return {
        ...research.decision, meta: { ...research.decision.meta, structure_result_id: overrides.revision ?? research.snapshot.snapshot_id },
        data_quality: { warnings: ["history_unavailable:2026-10-20:DWD_CME_QUALITY_BLOCKED",
          "history_unavailable:2026-10-21:DWD_CME_QUALITY_BLOCKED"] },
        ...overrides.decision,
      };
      case "/api/options/chain": return {
        trade_date: research.trade_date, record_kind: "research", selected_expiries: ["DEC26", "JAN27"], total_rows: 1, total_chain_oi: 734,
        expiry_summaries: [{ expiry: "DEC26", total_oi: 734 }, { expiry: "JAN27", total_oi: 0 }, { expiry: "FEB27", total_oi: 0 }],
        items: [{ expiry: url.searchParams.get("expiry") ?? "DEC26", strike: 4400, call_oi: 0, put_oi: 734, total_oi: 734, delta_oi: 0 }],
        ...overrides.chain,
      };
      case "/api/monitoring/daily-operations": return { cme_open_interest: overrides.bulletin };
      default: throw new Error(path);
    }
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: Infinity } } });
  render(<MemoryRouter initialEntries={["/cme-options" + search]}>
    <QueryClientProvider client={client}><CMEOptionsPage /><Navigation /></QueryClientProvider>
  </MemoryRouter>);
  return request;
}

afterEach(() => { vi.restoreAllMocks(); });

describe("CME 期权公告工作台", () => {
  it("按研究覆盖月显示合计，按交易日、月份和行权价查腿，后退恢复窗口与焦点", async () => {
    const scroll = vi.spyOn(window, "scrollTo").mockImplementation(() => {});
    const request = openPage("?date=2026-10-22&window=500");
    await screen.findByText("6,002,400");
    expect(screen.getByRole("button", { name: "研究合计 · 1 个到期月", pressed: true })).toBeTruthy();
    expect(screen.getByText(/DEC26 · 单位为张/).textContent).not.toContain("JAN27");
    await screen.findByRole("heading", { name: "公告链 · OI 分布 · 2 个到期月" });
    expect(screen.getByText("看涨 GEX 峰").dataset.optionSide).toBe("CALL");
    expect(screen.getByText("看跌 GEX 峰").dataset.optionSide).toBe("PUT");
    fireEvent.click(screen.getByRole("button", { name: /2026年12月合约/ }));
    await screen.findByRole("heading", { name: "公告链 · OI 分布 · 1 个到期月" });
    fireEvent.click(screen.getByRole("tab", { name: "动态墙位" }));
    const button = screen.getByRole("button", { name: "查 DEC26 4400 逐档明细" });
    button.focus();
    fireEvent.click(button);
    const row = await screen.findByRole("row", { name: /4,400 DEC26/ });
    expect(screen.getByText("全链 OI 734 张 · 3 个到期月")).toBeTruthy();
    expect(screen.getByRole("option", { name: "主力 2 个到期月" })).toBeTruthy();
    expect([...row.querySelectorAll("td")].slice(3, 8).map(cell => cell.textContent)).toEqual(["734", "0", "734", "0", "—"]);
    expect([...row.querySelectorAll("td")].slice(3, 7).map(cell => cell.dataset.optionSide)).toEqual(["PUT", "CALL", undefined, undefined]);
    const path = request.mock.calls.find(([url]) => url.startsWith("/api/options/chain?") && url.includes("strike_min=4400"))![0];
    expect(Object.fromEntries(new URL(path, "https://test.invalid").searchParams)).toMatchObject({
      date: "2026-10-22", expiry: "DEC26", strike_min: "4400", strike_max: "4400",
    });
    fireEvent.click(screen.getByText("后退"));
    await waitFor(() => expect(document.activeElement?.id).toBe("wall-DEC26-4400"));
    expect(scroll).toHaveBeenCalled();
    expect(screen.getByTestId("query").textContent).toBe("?date=2026-10-22&window=500&expiry=DEC26&tab=walls");
    fireEvent.change(screen.getByLabelText("选择期权交易日"), { target: { value: observation.trade_date } });
    expect(screen.getByTestId("query").textContent).not.toContain("expiry");
    expect((await screen.findByText(/本日仅有持仓观测/)).textContent).toContain("阻断");
    fireEvent.click(screen.getByRole("tab", { name: "总览与墙位" }));
    expect(screen.queryByText("GC 报告关键位")).toBeNull();
    expect(screen.getByText("所选快照持仓观测")).toBeTruthy();
  });

  it.each(["总览与墙位", "返回持仓与成交"])("点 %s 可从逐档回到合计，不把临时月份写入起始页", async name => {
    vi.spyOn(window, "scrollTo").mockImplementation(() => {});
    openPage("?date=2026-10-22&window=500");
    await screen.findByText("公告链窗口明细 · 按所选指标取前 16 档");
    fireEvent.click(screen.getByRole("button", { name: "查 DEC26 4400 逐档明细" }));
    await screen.findByRole("heading", { name: "全链明细" });
    fireEvent.click(screen.getByText(new RegExp(name)));
    await screen.findByRole("button", { name: "研究合计 · 1 个到期月", pressed: true });
    expect(screen.getByTestId("query").textContent).toBe("?date=2026-10-22&window=500");
  });

  it("两页公告链保留双侧零值，跨页重复时整组拒绝", async () => {
    const first = { trade_date: research.trade_date, record_kind: "research", page: 1, limit: 200, total_rows: 201,
      selected_expiries: ["DEC26"], window_oi: 200, anchor_price: 4200,
      items: Array.from({ length: 200 }, (_, i) => ({ expiry: "DEC26", strike: 4100 + i, call_oi: 1, put_oi: 0 })) };
    const last = { ...first, page: 2, items: [{ expiry: "DEC26", strike: 4300, call_oi: 0, put_oi: 0 }] };
    const request = vi.spyOn(api, "fetchJson").mockResolvedValueOnce(first).mockResolvedValueOnce(last);
    const read = () => fetchCMEChainWindow(research.trade_date, "DEC26", 4200, 100, new AbortController().signal);
    const result = await read();
    expect(result.items).toHaveLength(201);
    expect(result.items[200]).toMatchObject({ strike: 4300, call_oi: 0, put_oi: 0 });
    request.mockResolvedValueOnce(first).mockResolvedValueOnce({ ...last, items: [first.items[0]] });
    await expect(read()).rejects.toThrow("重复档位");
    request.mockResolvedValueOnce(first).mockResolvedValueOnce({ ...last, window_oi: 201 });
    await expect(read()).rejects.toThrow("合计不一致");
    request.mockResolvedValueOnce({ ...first, snapshot_id: "a" }).mockResolvedValueOnce({ ...last, snapshot_id: "b" });
    await expect(read()).rejects.toThrow("合计不一致");
  });

  it("非整数行权价不能被四舍五入成其他档位", async () => {
    const request = openPage("?date=2026-10-22&tab=chain&strike=4399.5");
    await screen.findByText(/行权价须为正整数/);
    expect(request.mock.calls.some(([url]) => url.startsWith("/api/options/chain?"))).toBe(false);
  });

  it("同日不同修订隔离研究，仍可读取快照和独立核验", async () => {
    openPage("?date=2026-10-22", { revision: "different-revision" });
    await screen.findByText(/无法确认结构分析与公告为同一修订版/);
    expect(screen.queryByText("6,002,400")).toBeNull();
    expect(screen.getByText("GC 报告关键位")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /公告核对/ }));
    expect(screen.getByText("合计与模型核验")).toBeTruthy();
    expect(screen.queryByText(/2026-10-20、2026-10-21/)).toBeNull();
  });

  it("可查询月份缺少本版研究时，不展示合并结论或跨月墙位", async () => {
    openPage("?date=2026-10-22&expiry=JAN27");
    await screen.findByText(/JAN27 缺少本版分月持仓/);
    expect(screen.queryByText("GC 报告关键位")).toBeNull();
    expect(screen.queryByText("6,002,400")).toBeNull();
    expect(screen.getByRole("button", { name: /查 JAN27 全链明细/ })).toBeTruthy();
  });

  it("按原因归并历史提示，保留每个缺口日期。核验不读取综合研究和当日公报", async () => {
    const request = openPage("?date=2026-10-22&tab=quality");
    expect(await screen.findByText(/历史质量核验未通过（2 个交易日） · 2026-10-20、2026-10-21/)).toBeTruthy();
    expect(request.mock.calls.some(([url]) => /daily-operations|gold\/workspace/.test(url))).toBe(false);
  });

  it("单侧持仓榜不覆盖双侧变化、成交量和 PNT，缺少合计时留空", async () => {
    const ranking = { expiry: "JAN27", strike: 3600, option_type: "PUT", current_oi: 2381, delta: 560, volume: 915, pnt: 77 };
    vi.spyOn(api, "fetchJson").mockResolvedValueOnce({ ...research.snapshot, pnt_activity_method: "cme_pnt_includes_block.v1", parameters: { report_p0: 3745 },
      wall_scores: [{ expiry: "JAN27", strike: 3600, oi: 3092, oi_change: 559, pnt: 0 }] })
      .mockResolvedValueOnce({ ...research.decision,
        large_oi_levels: [{ expiry: "JAN27", strike: 3600, volume: 916, total_oi_change: 559 }],
        oi_change_rankings: { largest_increases: [ranking, { ...ranking, strike: 3620 }] },
      });
    const rows = buildUnifiedStrikeRows(await fetchCMEOptionsData(), await fetchCMEOptionsDecision(), "JAN27");
    expect(rows[0]).toMatchObject({ putOi: 2381, deltaOi: 559, volume: 916, pnt: 0 });
    expect(rows[1]).toMatchObject({ putOi: 2381, deltaOi: null, volume: null, pnt: null });
  });

  it("非法日期停留在错误状态，禁止静默读取最新公告", () => {
    const request = openPage("?date=2026-02-30");
    expect(screen.getByText("期权交易日无效")).toBeTruthy();
    expect(request).not.toHaveBeenCalled();
  });
});

describe("CME 同版解读", () => {
  it("同月原印合计与研究样本分别呈现，无证据不归因，逐档保留同版身份", async () => {
    openPage("?date=2026-10-22", {
      quality: { selected_oi_scope: { expiries: ["DEC26"], bulletin_oi: 6100000, research_oi: 6002400, outside_band_oi: null } },
      chain: { snapshot_id: research.snapshot.snapshot_id, strike_band: { min: 2400, max: 6400 } },
    });
    await screen.findByText("6,100,000 张");
    expect(screen.getByText("6,002,400")).toBeTruthy();
    expect(screen.getByText(/本版未记录差额原因/)).toBeTruthy();
    expect(await screen.findByText(/与快照同版 · 收录行权价 2,400–6,400/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /2027年1月合约/ }));
    expect(screen.queryByText("6,100,000 张")).toBeNull();
  });

  it("公告链接口有其他修订时，分布图与全链都不显示其明细", async () => {
    openPage("?date=2026-10-22", { chain: { snapshot_id: "another-edition" } });
    await screen.findByText(/公告链与研究快照的修订版不同/);
    expect(screen.queryByText("734")).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: "全链明细" }));
    await screen.findByText(/修订版不符/);
    expect(screen.queryByText(/全链 OI 734/)).toBeNull();
  });

  it.each([
    ["I1_defensive", "I1 · 防守结构"], ["I2_structured_rebalance", "I2 · 结构再平衡"],
    ["I3_trap", "I3 · 诱多/诱空"], ["I4_trend_launch", "I4 · 趋势启动"],
  ])("首选解释与完整代码 %s 一致，保留评分零值", async (type, label) => {
    openPage("?date=2026-10-22&tab=flow", { decision: {
      intent_summary: { type, score: 0, confidence: 0.54, scores: { [type]: 0 } },
    } });
    const selected = await screen.findByText(label + " · 首选");
    expect(selected.closest("tr")?.getAttribute("aria-current")).toBe("true");
    expect(selected.closest("tr")?.querySelector("td")?.textContent).toBe("0.00");
    expect(screen.queryByText(/置信度 54%|扫止损|CTA 趋势/)).toBeNull();
  });

  it("历史榜单按原次序保留，旧计数中的重复合计和不可靠零值都不显示", async () => {
    openPage("?date=2026-10-22&tab=flow", { decision: {
      intent_summary: { type: "I1_pin_balance", confidence: 0.54 },
      pnt_summary: {
        status: "available", pnt_totals: { total: 2090 }, block_totals: { total: 2090 }, totals: { total: 4180 },
        top_activity: [{ strike: 4000, option_type: "CALL", expiry: "DEC26", pnt: 470, block: 0 }],
      },
    } });
    await screen.findByText("历史入选档位");
    expect(screen.queryByText(/· 首选/)).toBeNull();
    expect(screen.getAllByText("2,090")).toHaveLength(2);
    expect(screen.queryByText("4,180")).toBeNull();
    expect(screen.getByText("470").nextElementSibling?.textContent).toBe("—");
  });

  it("旧版无指标占位不能当成有效零分或首选解释", async () => {
    const placeholder = { type: "I1_defensive", score: 0, confidence: 0, evidence: ["no_metrics"] };
    openPage("?tab=flow", { decision: { intent_summary: placeholder }, snapshot: { intent: placeholder } });
    await screen.findByText("首选解释");
    expect(screen.getByText("首选解释").nextElementSibling?.textContent).toBe("数据不足");
    expect(screen.getByText("模型评分").nextElementSibling?.textContent).toBe("—");
    expect(screen.queryByText(/no_metrics|· 首选/)).toBeNull();
  });

  it("新口径把单独观测的大宗成交单列，PNT 明确的零值可读", async () => {
    openPage("?date=2026-10-22&tab=flow", { decision: { pnt_summary: {
      activity_method: "cme_pnt_includes_block.v1", status: "partial", block_coverage_status: "partial",
      pnt_totals: { total: 0 }, block_totals: { total: 40 },
      block_only_activity: [{ strike: 4020, option_type: "PUT", expiry: "DEC26", pnt: null, block: 40 }],
    } } });
    await screen.findByText(/仅有大宗成交证据/);
    expect(screen.getByText(/已观测 PNT 小计/).nextElementSibling?.textContent).toBe("0");
    expect(screen.getByText("4,020").closest("tr")?.querySelectorAll("td")[3].textContent).toBe("—");
  });

  const prior = "2026-10-21";
  const net = research.decision.gamma_summary.net_gex;
  const snapshot = {
    data_source: { ...research.snapshot.data_source, source_refs: [{ role: "history", trade_date: prior, phase: "PRELIMINARY" }] },
    gex: { ...research.snapshot.gex, netgex_aggregate: { ...research.snapshot.gex.netgex_aggregate, net_gex: net } },
  };
  const comparison = {
    status: "partial", previous_trade_date: prior, previous_snapshot_id: "prior-snapshot",
    previous_phase: "PRELIMINARY", current_phase: "FINAL", reason: "selected_expiry_window_changed",
    items: [{ expiry: "DEC26", net_gex_current: net, net_gex_previous: net, net_gex_change: 0,
      atm_iv_change_pp: 0, put_25d_change_pp: -0.43, call_25d_change_pp: -0.6, skew_25d_change_pp: 0.17,
      put_10d_change_pp: 0.0035 }],
  };

  const janBefore = { atm_iv: .267732, put_25d_iv: .289469, call_25d_iv: .259648, skew_25d: .029821,
    put_10d_iv: .324103, call_10d_iv: .263651, tail_skew_10d: .060452 };
  const janNow = { atm_iv: .253328, put_25d_iv: .272849, call_25d_iv: .243941, skew_25d: .028908,
    put_10d_iv: .301592, call_10d_iv: .244775, tail_skew_10d: .056817 };
  const febBefore = { atm_iv: .262517, put_25d_iv: .282759, call_25d_iv: .258554, skew_25d: .024206,
    put_10d_iv: .316037, call_10d_iv: .267811, tail_skew_10d: .048226 };
  const febNow = { atm_iv: .256969, put_25d_iv: .277202, call_25d_iv: .251154, skew_25d: .026048,
    put_10d_iv: .308204, call_10d_iv: .258696, tail_skew_10d: .049508 };
  const matchedIV = {
    ...comparison, status: "available", reason: undefined,
    items: [
      { expiry: "JAN27", previous_iv: janBefore, atm_iv_change_pp: -1.4404, put_25d_change_pp: -1.662,
        call_25d_change_pp: -1.5707, skew_25d_change_pp: -.0913, put_10d_change_pp: -2.2511,
        call_10d_change_pp: -1.8876, skew_10d_change_pp: -.3635, skew_explanation: "两侧隐波都下降，看跌降得更多" },
      { expiry: "FEB27", previous_iv: febBefore, atm_iv_change_pp: -.5548, put_25d_change_pp: -.5557,
        call_25d_change_pp: -.74, skew_25d_change_pp: .1842, put_10d_change_pp: -.7833,
        call_10d_change_pp: -.9115, skew_10d_change_pp: .1282, skew_explanation: "两侧隐波都下降，看涨降得更多" },
    ],
  };
  const digest = "a".repeat(64);
  const ivSnapshot = {
    ...snapshot, active_expiries: ["JAN27", "FEB27"],
    data_source: { ...snapshot.data_source, expiries: ["JAN27", "FEB27"], feature_version: "iv-v1",
      source_refs: [{ role: "history", trade_date: prior, phase: "PRELIMINARY", raw_sha256: digest }] },
    gex: { by_expiry: { JAN27: { iv_skew: janNow }, FEB27: { iv_skew: febNow } } },
  };
  const priorSnapshot = {
    ...research.snapshot, trade_date: prior, snapshot_id: "prior-snapshot", active_expiries: ["JAN27", "FEB27"],
    data_source: { ...ivSnapshot.data_source, status: "PRELIM", input_snapshot_ids: { raw_file_sha256: digest } },
    gex: { by_expiry: { JAN27: { iv_skew: janBefore }, FEB27: { iv_skew: febBefore } } },
  };
  const legacyIV = { meta: { ...research.decision.meta, previous_trade_date: prior, comparison_status: "available" } };
  const previousPath = "/api/options/snapshot?date=" + prior;

  it("两期表、曲线与结论跟随月份，使用冻结原值和差值，保留本期各月视图", async () => {
    const request = openPage("?tab=smile&expiry=JAN27", {
      snapshot: ivSnapshot, decision: { ...legacyIV, expiry_comparison: matchedIV },
    });
    const table = await screen.findByRole("table", { name: "分月 IV 与偏斜变化" });
    const reading = screen.getByRole("region", { name: "波动率结论" });
    const graph = screen.getByRole("img", { name: "IV 偏斜截面图" });
    const cells = (row: number) => [...table.querySelectorAll("tbody tr")[row].children].map(c => c.textContent);
    expect(cells(0)).toEqual(["平值 IV", "26.77%", "25.33%", "−1.44"]);
    expect(cells(3)).toEqual(["25Δ 偏斜", "+2.98", "+2.89", "−0.09"]);
    expect(cells(6)).toEqual(["10Δ 偏斜", "+6.05", "+5.68", "−0.36"]);
    expect(reading.textContent).toContain("收窄");
    expect(reading.textContent).toContain("看跌降得更多");
    expect(screen.getByText(/变化可能包含公告修订/)).toBeTruthy();
    expect(graph.querySelectorAll("polyline[stroke-dasharray]")).toHaveLength(1);
    expect(graph.textContent).toContain("上期 · ATM · IV 26.77%");
    fireEvent.click(screen.getByRole("button", { name: "FEB27" }));
    await waitFor(() => expect(reading.textContent).toContain("看涨降得更多"));
    expect(reading.textContent).toContain("扩大");
    expect(cells(0)).toEqual(["平值 IV", "26.25%", "25.70%", "−0.55"]);
    expect(cells(3)).toEqual(["25Δ 偏斜", "+2.42", "+2.60", "+0.18"]);
    expect(graph.textContent).toContain("上期 · ATM · IV 26.25%");
    expect(graph.textContent).not.toContain("26.77%");
    fireEvent.click(screen.getByRole("button", { name: "本期各月" }));
    const months = screen.getByRole("table", { name: "本期隐波与偏斜" });
    expect(months.textContent).toContain("JAN27FEB27");
    expect(months.textContent).toContain("25Δ 偏斜+2.89−0.09+2.60+0.18");
    expect(months.textContent).toContain("10Δ 偏斜+5.68−0.36+4.95+0.13");
    expect(reading.textContent).toContain("看跌降得更多");
    expect(reading.textContent).toContain("看涨降得更多");
    expect(reading.textContent).toContain("本期结论 · 各到期月");
    expect(reading.textContent).not.toContain("两个档位的价差都在扩大");
    expect(graph.querySelector("polyline[stroke-dasharray]")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "与上期对比" }));
    expect(cells(6)).toEqual(["10Δ 偏斜", "+4.82", "+4.95", "+0.13"]);
    fireEvent.click(screen.getByRole("button", { name: "本期各月" }));
    fireEvent.click(screen.getByRole("button", { name: "JAN27" }));
    await screen.findByRole("button", { name: "与上期对比", pressed: true });
    expect(reading.textContent).toContain("收窄");
    expect(request.mock.calls.map(([url]) => url)).not.toContain(previousPath);
  });

  it("上期缺翼和已撤回的变化不连线、不补零，精确保留持平与微小变化", async () => {
    const before = { ...janNow, put_25d_iv: null, skew_25d: null, put_10d_iv: .301557, tail_skew_10d: .056782 };
    openPage("?tab=smile&expiry=JAN27", { snapshot: ivSnapshot,
      decision: { expiry_comparison: { ...comparison, items: [{ expiry: "JAN27", previous_iv: before,
        atm_iv_change_pp: 0, call_25d_change_pp: 0, put_10d_change_pp: .0035, call_10d_change_pp: 0,
        skew_10d_change_pp: .0035 }] } } });
    const table = await screen.findByRole("table", { name: "分月 IV 与偏斜变化" });
    expect(table.textContent).toContain("平值 IV25.33%25.33%0.00");
    expect(table.textContent).toContain("25Δ 看跌—27.28%—");
    expect(table.textContent).toContain("10Δ 偏斜+5.6782+5.6817+0.0035");
    expect(screen.getByText(/平值隐波与上期持平/)).toBeTruthy();
    const graph = screen.getByRole("img", { name: "IV 偏斜截面图" });
    expect(graph.querySelectorAll("circle")).toHaveLength(9);
    expect(graph.querySelector("polyline[stroke-dasharray]")?.getAttribute("points")?.split(" ")).toHaveLength(3);
    fireEvent.click(screen.getByRole("button", { name: "FEB27" }));
    await screen.findByText(/FEB27 没有可比的上期数据/);
    expect(screen.queryByRole("table", { name: "分月 IV 与偏斜变化" })).toBeNull();
  });

  it("旧版只在隐波页读取历史原件对应的上期发布值，切换月份复用数据，不倒推差值", async () => {
    const request = openPage("?tab=gex", { snapshot: ivSnapshot, decision: legacyIV, priorSnapshot });
    await screen.findByText(/跨月 GEX 曲线暂不可用/);
    expect(request.mock.calls.map(([path]) => path)).not.toContain(previousPath);
    fireEvent.click(screen.getByRole("tab", { name: "波动率与期限" }));
    await screen.findByText(/旧版仅并列已发布原值/);
    const table = screen.getByRole("table", { name: "分月 IV 与偏斜变化" });
    expect(table.querySelector("thead")?.textContent).not.toContain("变化");
    expect(table.textContent).toContain("平值 IV26.77%25.33%");
    fireEvent.click(screen.getByRole("button", { name: "FEB27" }));
    await waitFor(() => expect(table.textContent).toContain("平值 IV26.25%25.70%"));
    expect(request.mock.calls.filter(([path]) => path === previousPath)).toHaveLength(1);
    expect(request.mock.calls.map(([path]) => path)).not.toContain("/api/options/observations?date=" + prior);
  });

  it.each([
    { status: "FINAL" }, { feature_version: "other" }, { product: "SO" },
    { input_snapshot_ids: { raw_file_sha256: "b".repeat(64) } },
  ])("旧版上一份快照身份不符时撤下对照 %j", async source => {
    openPage("?tab=smile", { snapshot: ivSnapshot, decision: legacyIV, priorSnapshot: {
      ...priorSnapshot, data_source: { ...priorSnapshot.data_source, ...source },
    } });
    await screen.findByText(/公告版次或模型与本期历史记录不一致/);
    expect(screen.queryByRole("button", { name: "与上期对比" })).toBeNull();
    expect(screen.getByRole("table", { name: "本期隐波与偏斜" }).textContent).toContain("25.33%");
  });

  it("后端明确撤回比较，不再通过上一天的接口绕过", async () => {
    const request = openPage("?tab=smile", { snapshot: ivSnapshot, priorSnapshot, decision: {
      ...legacyIV, expiry_comparison: { status: "unavailable", reason: "comparison_method_mismatch" },
    } });
    await screen.findByText(/两期估值方法不同/);
    expect(request.mock.calls.map(([path]) => path)).not.toContain(previousPath);
  });

  it("上期只有持仓观测时，不把它作为隐波来源", async () => {
    openPage("?tab=smile", { snapshot: ivSnapshot, decision: legacyIV,
      priorSnapshot: { ...priorSnapshot, observation_only: true } });
    await screen.findByText(/2026-10-21 的研究快照不可用/);
    expect(screen.queryByRole("button", { name: "与上期对比" })).toBeNull();
  });

  it("上期被阻断时不显示缓存原值，不影响本期，恢复后可重新对照", async () => {
    const history = vi.fn().mockResolvedValueOnce(priorSnapshot)
      .mockRejectedValueOnce(new api.ApiError("blocked", { status: 409, url: previousPath }))
      .mockResolvedValueOnce(priorSnapshot);
    openPage("?tab=smile", { snapshot: ivSnapshot, decision: legacyIV, priorSnapshot: history });
    await screen.findByText(/旧版仅并列已发布原值/);
    fireEvent.click(screen.getByRole("button", { name: "刷新" }));
    await screen.findByText(/2026-10-21 的研究快照不可用/);
    expect(screen.queryByRole("button", { name: "与上期对比" })).toBeNull();
    expect(screen.getByRole("table", { name: "本期隐波与偏斜" }).textContent).toContain("25.33%");
    fireEvent.click(screen.getByRole("button", { name: "刷新" }));
    await screen.findByText(/旧版仅并列已发布原值/);
    expect(history).toHaveBeenCalledTimes(3);
  });

  it("同日有冲突原件时不从日期猜一个版本", async () => {
    const ref = ivSnapshot.data_source.source_refs[0];
    const request = openPage("?tab=smile", { decision: legacyIV, priorSnapshot,
      snapshot: { ...ivSnapshot, data_source: { ...ivSnapshot.data_source,
        source_refs: [ref, { ...ref, raw_sha256: "b".repeat(64) }] } } });
    await screen.findByText(/本版没有上期分月对照/);
    expect(request.mock.calls.map(([path]) => path)).not.toContain(previousPath);
  });

  it("旧版持仓对照日跳过了公告时，不用更早的隐波冒充上期", async () => {
    const earlier = "2026-10-19";
    const request = openPage("?tab=smile", { priorSnapshot,
      decision: { meta: { ...legacyIV.meta, previous_trade_date: earlier } },
      snapshot: { ...ivSnapshot, data_source: { ...ivSnapshot.data_source,
        source_refs: [{ ...ivSnapshot.data_source.source_refs[0], trade_date: earlier }] } } });
    await screen.findByText(/前一份公告（2026-10-21）缺少可比数据/);
    expect(request.mock.calls.some(([path]) => path.includes(earlier))).toBe(false);
  });

  it("换月仅比较同版共同月，IV 变化用百分点，零值、极小值和空值彼此可辨", async () => {
    openPage("?tab=gex", { snapshot, decision: { expiry_comparison: comparison } });
    const table = await screen.findByRole("table", { name: "分月净 GEX 变化" });
    expect(table.textContent).toContain("0美元");
    expect(screen.getByText(/仅对比共同月份/)).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "波动率与期限" }));
    const iv = await screen.findByRole("table", { name: "分月 IV 与偏斜变化" });
    expect([...iv.querySelectorAll("tbody td")].map(c => c.textContent))
      .toEqual(["DEC26", "0.00", "−0.43", "−0.60", "+0.17", "+0.0035", "—", "—"]);
    expect(screen.getByText(/2026-10-21 初步 → 2026-10-22 终版/)).toBeTruthy();
  });

  it("行权价区间变化时，保留逐日读数与可比期权腿两个口径", async () => {
    openPage("?tab=gex", { snapshot, decision: {
      meta: { ...research.decision.meta, comparison_status: "available", previous_trade_date: prior },
      gamma_changes: { status: "available", net_gex_previous: 0, net_gex_change_1d: net, net_gex_current: net },
      expiry_comparison: { ...comparison, reason: "strike_window_changed",
        current_strike_range: [3200, 5200], previous_strike_range: [3100, 5100],
        items: [{ expiry: "DEC26", matched_gex: { common_legs: 674, previous_excluded_legs: 24, current_excluded_legs: 5,
          net_gex_previous: 6000, net_gex_current: 5000, net_gex_change: -1000 } }] },
    } });
    await screen.findByText(/净 GEX 0美元 →/);
    const table = screen.getByRole("table", { name: "分月净 GEX 变化" });
    expect([...table.querySelectorAll("tbody td")].map(c => c.textContent))
      .toEqual(["DEC26", "674", "24", "5", "+6,000美元", "+5,000美元", "-1,000美元"]);
    expect(screen.getByText(/研究行权价区间从 3,100–5,100 移至 3,200–5,200/)).toBeTruthy();
  });

  it.each([
    { previous_trade_date: research.trade_date }, { previous_snapshot_id: research.snapshot.snapshot_id },
    { current_phase: "PRELIMINARY" }, { previous_phase: "FINAL" },
    { items: [{ ...comparison.items[0], expiry: "JAN27" }] }, { items: [...comparison.items, ...comparison.items] },
  ])("分月版次、阶段、月份或日期不能对齐时隐藏变化 %j", async mismatch => {
    openPage("?tab=smile", { snapshot, decision: { expiry_comparison: { ...comparison, ...mismatch } } });
    await screen.findByText(/分月 IV 与偏斜变化暂缺/);
    expect(screen.queryByRole("table", { name: "分月 IV 与偏斜变化" })).toBeNull();
  });

  it("总敞口缺证时，分月 GEX 和曲线均不显示，独立 IV 仍可读", async () => {
    openPage("?tab=gex", { snapshot: { ...snapshot, gex: { ...snapshot.gex, netgex_aggregate: { net_gex: null } } },
      decision: { expiry_comparison: comparison } });
    await screen.findByText(/跨月 GEX 曲线暂不可用/);
    expect(screen.queryByRole("table", { name: "分月净 GEX 变化" })).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: "波动率与期限" }));
    await screen.findByRole("table", { name: "分月 IV 与偏斜变化" });
  });

  it("IV 页按所选月份解释两侧价格，切换后方向和数字一同改变", async () => {
    const feb = { atm_iv: .262517, put_25d_iv: .25, call_25d_iv: .26, skew_25d: -.01,
      put_10d_iv: .26, call_10d_iv: .29, tail_skew_10d: -.03 };
    openPage("?expiry=JAN27&tab=smile", { snapshot: { ...snapshot,
      data_source: { ...snapshot.data_source, expiries: ["JAN27", "FEB27"] },
      active_expiries: ["JAN27", "FEB27"],
      gex: { by_expiry: { JAN27: { iv_skew: janBefore }, FEB27: { iv_skew: feb } } },
    } });
    const conclusion = await screen.findByRole("region", { name: "波动率结论" });
    expect(conclusion.textContent).toContain("下跌保护定价更高");
    expect(conclusion.textContent).toContain("2.98 个百分点");
    expect(conclusion.textContent).toContain("6.05 个百分点");
    expect(conclusion.textContent).toContain("近月比次月高 0.52 个百分点");
    expect(screen.getByText(/本版没有上期分月对照/)).toBeTruthy();
    fireEvent.click(screen.getByText("10Δ、25Δ 是什么意思？"));
    expect(screen.getByText(/每盎司约涨 0.25 美元/).closest("details")?.open).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "FEB27" }));
    await waitFor(() => expect(conclusion.textContent).toContain("上涨保护定价更高"));
    expect(conclusion.textContent).toContain("看涨隐波比看跌高 1.00 个百分点");
    expect(conclusion.textContent).not.toContain("6.05");
    expect(screen.getByTestId("query").textContent).toContain("expiry=FEB27");
  });

  it("平价、缺翼和高于 150% 的年化隐波按原单位呈现，断点不跨档连线", async () => {
    openPage("?tab=smile", { snapshot: {
      gex: { by_expiry: { DEC26: { iv_skew: { atm_iv: null, put_25d_iv: 1.6, call_25d_iv: 1.6,
        skew_25d: 0, put_10d_iv: null, call_10d_iv: 1.89, tail_skew_10d: .011 } } } },
    } });
    const conclusion = await screen.findByRole("region", { name: "波动率结论" });
    expect(conclusion.textContent).toContain("25Δ 档看涨与看跌隐波持平");
    expect(conclusion.textContent).toContain("10Δ 档缺少可比读数");
    expect(conclusion.textContent).not.toContain("定价更高");
    expect(screen.getByRole("table", { name: "本期隐波与偏斜" }).textContent).toContain("160.00%");
    const graph = screen.getByRole("img", { name: "IV 偏斜截面图" });
    expect(graph.querySelectorAll("circle")).toHaveLength(3);
    expect(graph.querySelector("polyline")?.getAttribute("points")?.split(" ")).toHaveLength(2);
  });

  it("缺少到期时间时，波动区间不能借用用户选择的日历天数", async () => {
    openPage("?tab=volatility", { snapshot: {
      gex: { by_expiry: { DEC26: { iv_skew: { atm_iv: .25 }, summary: { f_value: 4000 } } } },
    } });
    await screen.findByText(/暂不试算波动范围/);
    expect(screen.getByText("理论波幅 ±").nextElementSibling?.textContent).toBe("—");
    expect(screen.getByText("上沿").nextElementSibling?.textContent).toBe("—");
  });

  it("墙评分口径切换时解释变化缺失", async () => {
    openPage("?tab=walls", { decision: { wall_changes: { status: "unavailable", reason: "wall_scoring_method_changed" } } });
    await screen.findByText(/两期墙位评分的协议成交口径不同/);
  });

  it.each([true, false])("按公报可用日匹配全量数据，只接受同一绑定 %s", async paired => {
    const source = research.quality.sources[0];
    const request = openPage("?date=2026-10-22", { bulletin: {
      binding_id: paired ? source.binding_id : "different", source_sha256: source.raw_sha256, trade_date: source.trade_date,
      phase: source.source_phase, expiries: 19, open_interest: 652838, oi_change: 0, concentrations: [],
      sides: { CALL: { open_interest: 400000, oi_change: 0 }, PUT: { open_interest: 252838, oi_change: 0 } },
    } });
    await screen.findByText("6,002,400");
    await waitFor(() => expect(request.mock.calls.some(([path]) => path.endsWith("daily-operations?day=2026-10-31"))).toBe(true));
    if (paired) await screen.findByText(/公报全量 · 19 个到期月 · 652,838 张/);
    else expect(screen.queryByText(/公报全量/)).toBeNull();
  });
});
