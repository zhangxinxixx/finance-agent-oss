import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import { fetchJson } from "@/adapters/apiClient";
import { SessionStrategyDesk } from "./SessionStrategyDesk";

vi.mock("@/adapters/apiClient", () => ({ fetchJson: vi.fn(), ApiError: class extends Error {} }));

const frame = { judgment: "收盘", candles: [], evidence: [] };
const reportId = "gold_session_research:session";
const source = {
  schema: "session_pa.v1", report_id: reportId, revision: "revision-001", historical: false, execution_ready: false,
  frames: { "4h": frame, "1h": frame, "15m": frame, "5m": frame }, plans: [],
  report_cutoff: "2026-12-11T16:30:00+08:00", market_close: "2026-12-12T06:00:00+08:00",
  chart_at: "2026-12-11T16:30:00+08:00", strategy_at: "2026-12-11T16:30:00+08:00",
};

async function mount(id: string | null) {
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-12-11T16:34:00+08:00"));
  const cache = new QueryClient();
  const ui = render(<QueryClientProvider client={cache}><MemoryRouter>
    <SessionStrategyDesk reportId={id} />
  </MemoryRouter></QueryClientProvider>);
  await act(async () => { await vi.advanceTimersByTimeAsync(50); });
  return ui;
}

afterEach(() => {
  vi.useRealTimers();
  vi.resetAllMocks();
});

it("updates the default strategy tab without changing the selected period", async () => {
  vi.mocked(fetchJson).mockResolvedValueOnce(source).mockResolvedValueOnce({
    ...source, revision: "revision-002", chart_at: "2026-12-11T16:35:00+08:00",
  });
  const ui = await mount(null);
  screen.getByText("5m 图表 12-11 16:30");
  fireEvent.click(screen.getByRole("button", { name: "5m" }));
  await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
  expect(fetchJson).toHaveBeenCalledTimes(2);
  screen.getByText("5m 图表 12-11 16:35");
  screen.getByText("15m 策略 12-11 16:30");
  expect(screen.getByRole("button", { name: "5m" }).getAttribute("aria-pressed")).toBe("true");
  ui.unmount();
});

it("keeps the report link pinned and does not poll an archived strategy", async () => {
  vi.mocked(fetchJson).mockResolvedValue({ ...source, historical: true });
  const ui = await mount(reportId);
  await act(async () => { await vi.advanceTimersByTimeAsync(120_000); });
  expect(fetchJson).toHaveBeenCalledTimes(1);
  expect(vi.mocked(fetchJson).mock.calls[0][0]).toBe("/api/live-strategy/session-pa?report_id=" + encodeURIComponent(reportId));
  expect(screen.getByRole("link", { name: /查看本期综合研判/ }).getAttribute("href")).toBe("/reports/" + encodeURIComponent(reportId));
  ui.unmount();
});
