import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import type { FedWatchMeeting, FedWatchView } from "@/hooks/useFedWatch";
import type { FedWatchHistoryItem } from "@/hooks/useFedWatchHistory";
import { FedWatchContent } from "./FedWatchPanel";

function meeting(date: string): FedWatchMeeting {
  return {
    meeting_date: date, expected_rate_pct: 4.326, expected_change_bp: 20.1,
    cut_probability: 0, hold_probability: 0.196, hike_probability: 0.804,
    bins: [
      {target_low: 4, target_high: 4.25, probability: 0.196},
      {target_low: 4.25, target_high: 4.5, probability: 0.804},
    ],
    comparisons: { "1d": {expected_rate_delta_bp: 0, bin_probability_deltas_pp: [
      {target_low: 4.25, target_high: 4.5, delta_pp: 6.6},
      {target_low: 4, target_high: 4.25, delta_pp: -6.6},
    ]} },
  };
}
const next = meeting("2027-01-27");
const far = {...meeting("2027-11-17"), prob_above_current_target: 0.905, bins: [
  {target_low: 4.5, target_high: 4.75, probability: 0.45},
  {target_low: 4.75, target_high: 5, probability: 0.55},
]};
function show(overrides: Partial<FedWatchView> = {}, items: FedWatchHistoryItem[] = []) {
  const data: FedWatchView = {
    as_of: "2026-12-12T15:06:37Z", snapshot_id: "test", source_health:{status:"fresh", actionable:true},
    official_policy:{lower:4, upper:4.25, midpoint:4.125}, repricing:null, next_meeting:next, year_end:null,
    factor:{market_implied_path:{meetings:[next,far]}}, ...overrides,
  };
  return render(<MemoryRouter><FedWatchContent state={{data, loading:false, error:false}}
    historyState={{items, loading:false, error:false}} /></MemoryRouter>);
}
describe("FedWatch 会议与年末概率", () => {
  it("明确基准与期望之差，0% 保留，跨年时不拿远端会议补年底", () => {
    show({year_end:far});
    expect(screen.getByText("0.0%")).toBeTruthy();
    expect(screen.getByText("4.125%")).toBeTruthy();
    expect(screen.getByText("+20.1 bp")).toBeTruthy();
    expect(screen.getByText("本年无后续会议报价")).toBeTruthy();
    const table = within(screen.getByRole("table", {name:/目标区间概率及/}));
    expect(table.getByRole("row", {name:/4.25–4.50%/}).textContent).toContain("+6.60");
    fireEvent.click(screen.getByRole("button", {name:far.meeting_date}));
    expect(table.getByRole("row", {name:/4.75–5.00%/}).textContent).toContain("55.0%");
    expect(screen.getByText(/低于 \/ 等于 \/ 高于/).textContent).toContain("90.5%");
    expect(screen.getByText("下次会议 · 2027-01-27")).toBeTruthy();
  });
  it("年末只展示同年会后的高于基准概率，不充当全年至少一次", () => {
    show({as_of:"2027-01-01T16:00:00Z", year_end:{...meeting("2027-12-15"),prob_above_current_target:0.36}});
    expect(screen.getByText("36.0%")).toBeTruthy();
    expect(screen.getByText("年内至少一次加息").parentElement?.textContent).toContain("缺少跨会议的联合概率");
  });
  it("官方区间缺失和历史时点倒置时保留真实分布，禁止借用旧版方向", () => {
    const partial = {...next,prob_below_current_target:null,prob_at_current_target:null,prob_above_current_target:null};
    const history = ["2026-12-11","2026-12-12"].map((date,i) => ({source_as_of:date+"T16:00:00Z", as_of:"2026-12-13T01:00:00Z",
      snapshot_id:"saved"+i, status:"fresh", next_meeting:partial,year_end:null}));
    show({next_meeting:partial,official_policy:null,source_health:{status:"stale"},factor:{market_implied_path:{meetings:[partial]}}},history);
    expect(screen.getByText("过期 · 仅供历史参考")).toBeTruthy();
    expect(screen.getByText("缺少当时的官方目标区间")).toBeTruthy();
    expect(screen.getByText(/另有更晚的来源观测/)).toBeTruthy();
    expect(screen.getAllByText("80.4%").length).toBeGreaterThan(0);
    expect(screen.queryByText("0.0%")).toBeNull();
    expect(screen.getAllByRole("link",{name:"分布",hidden:true})[0].getAttribute("href")).toContain("policy_at=saved1");
  });
});
