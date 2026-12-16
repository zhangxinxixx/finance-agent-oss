import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { GateFlowPoint } from "@/hooks/useGateFlow";
import { GateFlowMatrix } from "./GateFlowMatrix";

const start = 1797047100;
const row: GateFlowPoint = {
  time: start, observed: true, mark_price: 3731.4, price_change: 0, open_interest: 1500, oi_change: 0,
  top_long: 240, top_long_change: -10, top_short: 155, top_short_change: 15, buy: 44, sell: 30,
  delta: 14, cvd: 14, long_users: 121, long_users_change: 2, short_users: 87, short_users_change: -3,
  long_liq: 0, short_liq: 1,
};
const points = Array.from({ length: 96 }, (_, i) => ({
  ...row, time: start + i * 900, oi_change: i === 2 ? null : 0,
}));

describe("分时热图", () => {
  it("显示 96 × 11 格并区分空头增仓、主动卖出、强平、缺测和零值", () => {
    const { container } = render(<GateFlowMatrix points={points} activeIndex={2} onPreview={vi.fn()} onPin={vi.fn()} />);
    const grid = screen.getByRole("grid");
    expect(grid.querySelectorAll('[role="gridcell"]')).toHaveLength(1056);
    expect(grid.querySelectorAll('[tabindex="0"]')).toHaveLength(1);
    const tone = (key: string) => container.querySelector(`[data-cell="${key}"]`)?.getAttribute("data-tone");
    expect(tone("0-0")).toBe("negative");
    expect(tone("1-0")).toBe("positive");
    expect(tone("2-2")).toBe("missing");
    expect(tone("2-1")).toBe("zero");
    expect(tone("4-0")).toBe("negative");
    expect(tone("10-0")).toBe("liq");
    expect(within(grid).getByText("总持仓增减").parentElement?.querySelector("output")?.textContent).toBe("—");
  });

  it("悬停预览并在离开时清除，移动键可跨行或跳到首末格", () => {
    const onPin = vi.fn(), onPreview = vi.fn();
    const { container } = render(<GateFlowMatrix points={points.slice(0, 4)} activeIndex={3}
      onPin={onPin} onPreview={onPreview} />);
    const button = container.querySelector<HTMLButtonElement>('[data-cell="0-1"]')!;
    fireEvent.pointerOver(button);
    expect(onPreview).toHaveBeenLastCalledWith(1);
    fireEvent.pointerOut(button, { relatedTarget: document.body });
    expect(onPreview).toHaveBeenLastCalledWith(null);
    fireEvent.click(button);
    expect(onPin).toHaveBeenLastCalledWith(1);
    fireEvent.keyDown(button, { key: "ArrowDown" });
    expect(document.activeElement?.getAttribute("data-cell")).toBe("1-1");
    fireEvent.keyDown(document.activeElement!, { key: "Home" });
    expect(onPin).toHaveBeenLastCalledWith(0);
    fireEvent.keyDown(document.activeElement!, { key: "End" });
    expect(onPin).toHaveBeenLastCalledWith(3);
  });
});
