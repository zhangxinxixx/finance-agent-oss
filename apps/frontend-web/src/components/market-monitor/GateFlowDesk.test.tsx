import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { fetchJson } from "@/adapters/apiClient";
import { useGateFlow, type GateFlowSnapshot } from "@/hooks/useGateFlow";
import { GateFlowDesk } from "./GateFlowDesk";

vi.mock("@/adapters/apiClient", () => ({ fetchJson: vi.fn() }));
// FATabBar scrolls its active selection into view. jsdom has no layout engine.
beforeAll(() => Object.defineProperty(HTMLElement.prototype, "scrollTo", { configurable: true, value: vi.fn() }));
afterAll(() => Reflect.deleteProperty(HTMLElement.prototype, "scrollTo"));
const request = vi.mocked(fetchJson);
const end = 1797133500;
const point = {
  time: 0, observed: true, mark_price: 3703, price_change: 1, open_interest: 400, oi_change: 0,
  top_long: 130, top_long_change: 1, top_short: 90, top_short_change: -3, long_users: 72,
  long_users_change: 2, short_users: 41, short_users_change: -1, buy: 25, sell: 20, delta: 5,
  cvd: 5, long_liq: 0, short_liq: 1,
};
const data: GateFlowSnapshot = {
  snapshot_id: "gate-xau-24h:demo", status: "available", observed_at: "2026-12-13T03:45:00Z",
  retrieved_at: "2026-12-13T03:47:12Z", start: end - 86400, end, observed: 96,
  points: Array.from({ length: 96 }, (_, i) => ({
    ...point, time: end - 86400 + 900 * i, mark_price: 3700 + i, cvd: (i + 1) * 5,
  })),
  totals: { buy: 2400, sell: 1920, delta: 480, oi_change: 0, top_long_change: 96, top_short_change: -288,
    price_change: 96, long_liq: 0, short_liq: 96, long_users_change: 192, short_users_change: -96 },
  footprint: {
    status: "available", start: end - 3600, end, step: 0.01, trade_count: 1,
    first_trade_at: end - 3500, last_trade_at: end - 3500,
    columns: Array.from({ length: 12 }, (_, i) => ({
      time: end - 3600 + i * 300, buy: i ? 0 : 3, sell: 0, delta: i ? 0 : 3, trades: i ? 0 : 1,
    })),
    rows: [{ low: 3700, high: 3700.01, total: 3,
      cells: Array.from({ length: 12 }, (_, i) => i ? null : { buy: 3, sell: 0, delta: 3, trades: 1 }) }],
  },
};

function Desk() {
  return <GateFlowDesk {...useGateFlow()} />;
}

function mount() {
  return render(<QueryClientProvider client={new QueryClient()}><Desk /></QueryClientProvider>);
}

describe("Gate 24 小时订单流", () => {
  it("空页只读，手动采集一次，切线和缩放复用同一版次，末格 CVD 不重置", async () => {
    let snapshot: GateFlowSnapshot | null = null;
    request.mockImplementation(async (_url, init) => {
      if (init?.method === "POST") {
        snapshot = data;
        return { inserted: 1, snapshot_id: data.snapshot_id };
      }
      return { snapshot, last_attempt: null };
    });
    mount();
    await screen.findByText(/点击「采集 Gate 24h」/);
    expect(request).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "采集 Gate 24h" }));
    await screen.findByText(/96\/96 时段/);
    expect(request.mock.calls[1]).toEqual(["/api/ingestion/sources/gate_xau_usdt_24h/capture",
      { method: "POST", headers: { "X-Capture-Source": "gate_xau_usdt_24h" } }]);
    expect(screen.getByText("大户多仓增减 · 张").nextElementSibling?.textContent).toBe("+96");
    expect(screen.getByText("大户空仓增减 · 张").nextElementSibling?.textContent).toBe("-288");
    fireEvent.click(screen.getByRole("button", { name: "累计差 CVD" }));
    fireEvent.click(screen.getByRole("button", { name: "6 小时" }));
    const graph = screen.getByRole("img", { name: /累计差 CVD/ });
    expect(graph.parentElement?.textContent).toContain("+480");
    expect(graph.querySelectorAll("polyline")[0].getAttribute("points")?.split(" ")).toHaveLength(24);
    fireEvent.click(screen.getByRole("button", { name: /逐价成交足迹/ }));
    const table = within(screen.getByRole("table", { name: "Gate 逐价成交足迹" }));
    const first = table.getByRole("button", { name: /主动卖 0 张，主动买 3 张/ });
    fireEvent.keyDown(first, { key: "ArrowRight" });
    await waitFor(() => expect(document.activeElement?.getAttribute("data-print")).toBe("0-1"));
    expect(request).toHaveBeenCalledTimes(3);
  });

  it("资料不全时中断走势，保留真实零值，足迹缺失不影响持仓热图", async () => {
    request.mockResolvedValue({ snapshot: {
      ...data, status: "partial", footprint: { status: "unavailable" },
      points: data.points.map((p, i) => i === 20 ? { ...p, mark_price: null } : p),
    }, last_attempt: { status: "partial_success" } });
    mount();
    await screen.findByText("足迹数据未取得");
    expect(screen.getByRole("img", { name: /标记价与/ }).querySelectorAll("polyline")).toHaveLength(2);
    expect(screen.getByText("总持仓增减 · 张").nextElementSibling?.textContent).toBe("0");
    fireEvent.click(screen.getByRole("button", { name: /逐价成交足迹/ }));
    expect(screen.getByText(/该窗口的逐笔采集失败/)).toBeTruthy();
    expect(request).toHaveBeenCalledTimes(1);
  });
});
