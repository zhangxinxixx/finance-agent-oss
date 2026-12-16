import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import { normalizeGoldWorkspace } from "@/adapters/goldWorkspace";
import { priceText } from "@/components/market-monitor/format";
import { reportEditionLink } from "@/components/reports/reportEditionLink";
import { MarketSpotLadder } from "./MarketSpotLadder";

const editionId = "gold_macro_daily:demo";

function price(patch: Record<string, unknown> = {}) {
  return normalizeGoldWorkspace({
    schema_version: "gold_workspace.v1", generated_at: "2026-12-12T09:20:00Z", factors: [],
    price: {
      key: "XAUUSD", value: 3729.1, unit: "USD/oz", status: "fresh", market_open: true,
      observed_at: "2026-12-12T09:20:00Z", source: "twelvedata_xauusd_5m",
      change: 8.05, change_pct: 0.22, change_unit: "USD", ...patch,
    },
  }).price;
}

function show(props: {
  price?: ReturnType<typeof price>;
  bar?: { date: string; open: number; high: number; low: number; close: number } | null;
  editionId?: string | null;
} = {}) {
  return render(<MemoryRouter>
    <MarketSpotLadder
      price={props.price ?? price()}
      bar={props.bar === undefined ? { date: "2026-12-11", open: 3698.53, high: 3739.52, low: 3642.59, close: 3721.05 } : props.bar}
      editionId={props.editionId === undefined ? editionId : props.editionId}
    />
  </MemoryRouter>);
}

function text() {
  return screen.getByRole("article", { name: "不对称空间尺与关键结构梯" }).textContent ?? "";
}

describe("MarketSpotLadder", () => {
  it("把现货和最新 UTC 日线按坐标摆上空间尺和结构梯，不算涨跌、距离或期货价", () => {
    show();
    const article = screen.getByRole("article", { name: "不对称空间尺与关键结构梯" });
    expect(article.className).toContain("v338-panel");
    expect(article.className).toContain("v338-hero-ladder-panel");
    expect(article.querySelector("section")?.getAttribute("data-layout")).toBe("flow");
    expect(article.querySelector(".spot-ladder-values")).toBeTruthy();
    expect(article.querySelector(".spot-ladder-pins")).toBeNull();
    for (const level of ["日高", "日低", "开盘", "收盘", "当前现货观测 · XAUUSD"]) expect(text()).toContain(level);
    for (const value of [3642.59, 3698.53, 3721.05, 3739.52, 3729.1]) expect(text()).toContain(priceText(value));
    expect(text()).toContain("2026-12-11 UTC 日线为最新可用，不表示前一交易日。");
    expect(text()).toContain("不含 GC 期货价位");
    expect(text()).toContain("Twelve Data · 5分钟现货K线");
    expect(text()).toMatch(/2026-12-12 17:20 北京时间/);
    const spot = article.querySelector(".spot-ladder-spot") as HTMLElement;
    const pct = (3729.1 - 3642.59) / (3739.52 - 3642.59) * 100;
    expect(parseFloat(spot.style.left)).toBeCloseTo(pct, 4);
    const ticks = [...article.querySelectorAll("line[data-level='tick']")].map(line => Number(line.getAttribute("x1")));
    expect(ticks).toContain(0);
    expect(ticks).toContain(100);
    expect(ticks.some(tick => Math.abs(tick - pct) < 0.01)).toBe(false);
    expect(text()).not.toMatch(/8\.05|0\.22|10\.42|86\.51|空间比|概率|距前|上一完整交易日|阻力|支撑|期货坐标/);
    expect(screen.getByRole("link", { name: "本版关键位" }).getAttribute("href"))
      .toBe(reportEditionLink("/dashboard/analysis#gold-levels", editionId));
    expect(screen.getByRole("link", { name: "行情详情" }).getAttribute("href"))
      .toBe("/market-monitor?chart=candlestick#market-cross-asset");
  });

  it("价位拉开时标签跟在刻度上，相同价位合并成一个标签", () => {
    show({
      price: price({ value: 1000 }),
      bar: { date: "2026-12-11T00:00:00Z", open: 1000, high: 2800, low: 1000, close: 2800 },
    });
    const article = screen.getByRole("article");
    expect(article.querySelector("section")?.getAttribute("data-layout")).toBe("pins");
    const merged = screen.getByText("开盘 · 现货 · 日低");
    expect(merged.closest("li")?.querySelectorAll("b")).toHaveLength(1);
    expect(screen.getByText("日高 · 收盘")).toBeTruthy();
    expect(article.querySelector(".spot-ladder-spot")?.getAttribute("style")).toContain("left: 0%");
    expect(article.querySelector("line[data-level='tick']")?.getAttribute("x1")).toBe("100");
    const rows = [...article.querySelectorAll(".v338-structure-rung")].map(row => row.textContent ?? "");
    expect(rows.map(row => row.includes("现货") ? "spot" : row.includes("日高") ? "high" : row.includes("收盘") ? "close" : row.includes("开盘") ? "open" : "low"))
      .toEqual(["high", "close", "open", "spot", "low"]);
    expect(article.querySelector(".v338-structure-rung.is-spot")).toBeTruthy();
  });

  it("越界、缺一侧、异常和相同高低点都不补数，另一侧仍保留", () => {
    const { rerender } = show({ price: price({ value: 9000 }) });
    expect(text()).toContain("现货越界：不在该日线高低区间内。");
    expect(text()).toContain(priceText(9000));
    expect(text()).toContain(priceText(3642.59));
    expect(screen.getByRole("article").querySelector(".spot-ladder-spot")).toBeNull();

    rerender(<MemoryRouter><MarketSpotLadder price={price()} bar={null} editionId={editionId} /></MemoryRouter>);
    expect(text()).toContain("日线暂缺，空间尺未展开。");
    expect(text()).toContain("当前现货观测 · XAUUSD");
    expect(text()).not.toContain(priceText(3642.59));

    rerender(<MemoryRouter><MarketSpotLadder price={price({ value: null, market_open: false })} bar={{ date: "2026-12-11", open: 3698.53, high: 3739.52, low: 3642.59, close: 3721.05 }} editionId={null} /></MemoryRouter>);
    expect(text()).toContain("现货观测缺失 · 休市。");
    expect(text()).toContain("12-11 UTC 日高");
    expect(screen.queryByRole("link", { name: "本版关键位" })).toBeNull();
    expect(screen.getByRole("link", { name: "行情详情" })).toBeTruthy();

    rerender(<MemoryRouter><MarketSpotLadder price={price({ value: 0 })} bar={{ date: "bad", open: 1, high: 1, low: 9, close: 1 }} editionId={editionId} /></MemoryRouter>);
    expect(text()).toContain("日线读数异常，未展开空间尺。");
    expect(text()).toContain("现货读数异常");
    expect(text()).not.toContain(priceText(9));
    expect(screen.getByRole("article").querySelector(".v338-structure-ladder")).toBeNull();
  });

  it("休市、陈旧、未核和日高日低相同都写明，不把日线说成前一交易日", () => {
    const flat = show({
      price: price({ status: "stale", market_open: false, value: 2000 }),
      bar: { date: "2026-12-11", open: 2000, high: 2000, low: 2000, close: 2000 },
    });
    expect(screen.getByText("休市 · 陈旧")).toBeTruthy();
    expect(text()).toContain("日高与日低相同，空间尺不展开。");
    expect(screen.getByRole("article").querySelector("section")?.getAttribute("data-layout")).toBe("closed");
    expect(text()).toContain("不表示前一交易日");
    flat.unmount();

    show({ price: price({ status: "unverified", value: 2100 }), bar: { date: "2026-12-11", open: 2000, high: 2000, low: 2000, close: 2000 } });
    expect(screen.getByText("未核 · 越界")).toBeTruthy();
    expect(text()).toContain("现货越界：不在该日线高低点上。");
    expect(text()).toContain(priceText(2100));
    expect(text()).toContain(priceText(2000));
  });
});
