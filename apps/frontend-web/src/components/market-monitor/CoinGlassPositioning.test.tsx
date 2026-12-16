import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { fetchJson } from "@/adapters/apiClient";
import { GoldOrderflowStudy } from "./GoldOrderflowStudy";

vi.mock("@/adapters/apiClient", () => ({ fetchJson: vi.fn() }));

const snapshot = {
  snapshot_id: "coinglass-xau:abc", status: "partial",
  source_url: "https://www.coinglass.com/zh/open-interest/XAU", funding_status: "partial",
  funding_coverage: { included: 12, eligible: 15, source_time_known: false },
  observed_at: "2026-12-12T16:00:00Z", retrieved_at: "2026-12-12T16:01:00Z",
  reference_market: { exchange: "Binance", instrument: "XAUUSDT" },
  metrics: { open_interest_xau: 100, open_interest_usd: 1463619782.55, open_interest_change_xau_24h: -5, futures_net_flow_24h_usd: 0 },
  positioning: { headline: "减仓，主导方未确认", detail: "价格未变。", cross_check: "主动买卖持平。" },
  distribution: { symbols: ["XAU", "GOLD"], observed_at: "2026-12-12T15:59:00Z", open_interest_usd: 1669123796.10,
    venues: [{ name: "Bybit", oi_usd: 1000, share_pct: 2, change_pct_24h: null }] },
};

function mount() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><MemoryRouter><GoldOrderflowStudy /></MemoryRouter></QueryClientProvider>);
}

const calls = vi.mocked(fetchJson);
const writes = () => calls.mock.calls.filter(([, options]) => options?.method === "POST");

describe("CoinGlass 手动快照", () => {
  it("打开和重读只查本地，采集一次后显示已落库的判读和平台口径", async () => {
    let captured = false;
    calls.mockImplementation(async (url, options) => {
      if (url.endsWith("/gate-flow")) return { snapshot: null, last_attempt: null };
      if (url.endsWith("/reading")) return { status: "unavailable", reason: "study_not_configured" };
      if (options?.method === "POST") {
        captured = true;
        return { snapshot_id: snapshot.snapshot_id, inserted: 1 };
      }
      return { snapshot: captured ? snapshot : null, last_attempt: null };
    });
    mount();
    await screen.findByText(/尚无本地快照/);
    fireEvent.click(screen.getByRole("button", { name: "重新读取" }));
    await waitFor(() => expect(calls.mock.calls.filter(([url]) => url.endsWith("/coinglass"))).toHaveLength(2));
    expect(writes()).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "采集一次" }));
    await screen.findByText(snapshot.positioning.headline);
    expect(writes()).toEqual([["/api/ingestion/sources/coinglass_xau_futures/capture",
      { method: "POST", headers: { "X-Capture-Source": "coinglass_xau_futures" } }]]);
    expect(screen.getByText("主动成交净额 Delta").nextElementSibling?.textContent).toBe("0 美元");
    expect(screen.getByText("空头强平").nextElementSibling?.textContent).toBe("—");
    expect(screen.getByText(/分钟盘口研究尚未配置/)).toBeTruthy();
    expect(screen.getByRole("link", { name: /CoinGlass/ }).getAttribute("href")).toBe(snapshot.source_url);
    expect(screen.getByText("费率覆盖 12/15 个市场")).toBeTruthy();
    fireEvent.click(screen.getByText("成交、费率与快照来源"));
    expect(screen.getByText(/费率源时间未知/)).toBeTruthy();
    fireEvent.click(screen.getByText(/平台持仓分布 · XAU \/ GOLD/));
    expect(screen.getByText(/XAU \/ GOLD 合计 16.69亿 美元.*单独统计 XAU 为 14.64亿 美元/)).toBeTruthy();
    expect(screen.getByRole("table", { name: "平台持仓分布" }).textContent).toContain("Bybit");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("采集失败仅回读一次，不清除旧快照或重试写入", async () => {
    let failed = false;
    calls.mockImplementation(async (url, options) => {
      if (url.endsWith("/gate-flow")) return { snapshot: null, last_attempt: null };
      if (url.endsWith("/reading")) return { status: "unavailable", reason: "study_not_configured" };
      if (options?.method === "POST") {
        failed = true;
        throw new Error("HTTP 502");
      }
      return { snapshot, last_attempt: failed ? { status: "failed" } : null };
    });
    mount();
    await screen.findByText(snapshot.positioning.headline);
    fireEvent.click(screen.getByRole("button", { name: "采集一次" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/采集失败.*已保存/);
    expect(screen.getByText(snapshot.positioning.headline)).toBeTruthy();
    expect(writes()).toHaveLength(1);
  });
});
