import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { sessionView } from "@/adapters/sessionStrategy";
import { SessionPaChart } from "./SessionPaChart";

const candle = { t: "2026-12-12T02:30:00+08:00", o: 90, h: 103, l: 88, c: 99, gap: false };
const frame = { judgment: "收盘", candles: [candle, { ...candle, t: "2026-12-12T02:45:00+08:00", c: 101 }], evidence: [] };
const source = { schema: "session_pa.v1", report_id: "a", historical: true, execution_ready: false,
  frames: { "4h": { ...frame, candles: [] }, "1h": frame, "15m": frame, "5m": frame },
  plans: [{ direction: "long", entry_low: "99", entry_high: "100", stop: "95", tp1: "110", tp2: "120", trade_permission: false },
    { direction: "short", entry_low: "98", entry_high: "99", stop: "101", tp1: "94", tp2: "92", trade_permission: false }] };

afterEach(() => vi.unstubAllGlobals());

it("binds charts to one registered, non-executable research revision", () => {
  expect(sessionView(source, "b")).toBeNull();
  expect(sessionView({ ...source, execution_ready: true }, "a")).toBeNull();
  expect(sessionView({ ...source, plans: [{ trade_permission: true }] }, "a")).toBeNull();
  expect(sessionView(undefined, "a")).toBeNull();
});

it("switches direction overlays, reads closed bars by keyboard and shows missing frames", () => {
  vi.stubGlobal("ResizeObserver", class { observe() {} disconnect() {} });
  render(<SessionPaChart data={sessionView(source, "a")!} />);
  screen.getByText("历史复盘 · 预案已过期");
  screen.getByText("TP2 120.00");
  fireEvent.click(screen.getByRole("button", { name: "空头预案" }));
  screen.getByText("TP1 94.00");
  fireEvent.click(screen.getByRole("button", { name: "仅 K 线" }));
  expect(screen.queryByText(/TP1/)).toBeNull();
  screen.getByText("四个周期的最新收盘");
  fireEvent.keyDown(screen.getByRole("img"), { key: "ArrowLeft" });
  screen.getByText("12-12 02:30");
  fireEvent.click(screen.getByRole("button", { name: "4H" }));
  screen.getByText("该周期缺少已收盘行情。");
  expect(screen.queryByRole("img")).toBeNull();
});
