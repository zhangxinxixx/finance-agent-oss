import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { focusManager, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";
import { useSchedulerActivity, type ActivityItem, type SchedulerActivity } from "@/adapters/dailyPipeline";
import DailyPipelineMap from "./DailyPipelineMap";
import { SchedulerActivityPanel } from "./SchedulerActivityPanel";

const snapshot: SchedulerActivity = {
  checked_at: "2026-12-14T16:02:03Z", timezone: "Asia/Shanghai", status: "ok",
  sources: [{ source: "dagster", status: "ok", reason: null }], items: [],
};
const item: ActivityItem = {
  id: "1", run_id: "actual-run", name: "快讯更新", kind: "collection", status: "running",
  stage: "写入", source: "dagster", started_at: "2026-12-14T16:01:00Z",
  updated_at: snapshot.checked_at, ended_at: null, detail: null,
};
const active = { ...snapshot, items: [item] };

afterEach(() => {
  cleanup();
  focusManager.setFocused(undefined);
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("调度中心实时任务", () => {
  it("运行与排队、未核实、最近结果分开，详情保留来源、阶段和运行号", () => {
    render(<SchedulerActivityPanel error={null} data={{ ...snapshot, items: [
      item,
      { ...item, id: "2", name: "周报", kind: "analysis", status: "queued", started_at: null },
      { ...item, id: "3", name: "旧采集", status: "unconfirmed", detail: "缺少心跳" },
      { ...item, id: "4", name: "历史分析", kind: "analysis", status: "failed", ended_at: snapshot.checked_at, detail: "输入缺失" },
      { ...item, id: "5", name: "早报", kind: "analysis" },
    ] }} />);
    for (const count of ["运行中 2", "采集中 1", "分析中 1", "排队 1", "未核实 1"]) {
      expect(screen.getByText(count)).toBeTruthy();
    }
    expect(screen.getByText(/北京时间 核对 12[月/]15日? 00:02:03/)).toBeTruthy();
    const current = within(screen.getByRole("region", { name: "当前任务" }));
    expect(current.queryByText("历史分析")).toBeNull();
    fireEvent.click(current.getByText("快讯更新"));
    const row = current.getByText("快讯更新").closest("details")!;
    expect(row.open).toBe(true);
    expect(row.textContent).toContain("快讯更新 · 写入");
    expect(row.textContent).toContain("Dagster · actual-run");
    const results = within(screen.getByRole("region", { name: "最近结果" }));
    expect(results.getByText(/1 项异常/)).toBeTruthy();
    expect(results.getByText(/^结束 12[月/]15日? 00:02:03$/)).toBeTruthy();
    expect(results.getByText("输入缺失")).toBeTruthy();
    fireEvent.click(results.getByRole("button", { name: "1 项异常" }));
    expect(results.getByText("历史分析")).toBeTruthy();
    fireEvent.click(results.getByRole("button", { name: "查看全部" }));
    fireEvent.click(screen.getByRole("button", { name: "收起" }));
    expect(screen.getByRole("button", { name: "展开" }).getAttribute("aria-expanded")).toBe("false");
  });

  it("部分失联仅给出下限，全部失联与核实为空分开", () => {
    const sources: SchedulerActivity["sources"] = [{ source: "systemd", status: "unavailable", reason: "查询超时" }];
    const view = render(<SchedulerActivityPanel error={null} data={{ ...active, status: "partial", sources }} />);
    expect(screen.getByText("运行中 ≥1")).toBeTruthy();
    expect(screen.getByText("分析中 未知")).toBeTruthy();
    expect(screen.getByText(/systemd（查询超时）/)).toBeTruthy();
    view.rerender(<SchedulerActivityPanel error={null} data={{ ...snapshot, status: "unavailable", sources }} />);
    expect(screen.getByText(/当前状态未知/)).toBeTruthy();
    expect(screen.queryByText("运行中 0")).toBeNull();
    view.rerender(<SchedulerActivityPanel error={null} data={snapshot} />);
    expect(screen.getByText("运行中 0")).toBeTruthy();
    expect(screen.getByText("暂无已确认运行或排队的任务")).toBeTruthy();
    expect(screen.getByText("暂无结束记录")).toBeTruthy();
  });

  it("每十秒读取，隐藏暂停，恢复后立即核实，失联不沿用旧状态", async () => {
    vi.useFakeTimers();
    const request = vi.fn<typeof fetch>().mockResolvedValueOnce(Response.json(active))
      .mockResolvedValueOnce(new Response(null, { status: 503 })).mockResolvedValueOnce(Response.json(snapshot));
    vi.stubGlobal("fetch", request);
    function LiveView() {
      const query = useSchedulerActivity();
      return <SchedulerActivityPanel data={query.data} error={query.error} />;
    }
    const client = new QueryClient({ defaultOptions: { queries: { refetchOnWindowFocus: false, staleTime: 30_000 } } });
    render(<QueryClientProvider client={client}><LiveView /></QueryClientProvider>);
    expect(screen.getByText(/正在核对实时任务/)).toBeTruthy();
    await act(() => vi.advanceTimersByTimeAsync(100));
    expect(screen.getByText("运行中 1")).toBeTruthy();
    await act(() => vi.advanceTimersByTimeAsync(10_000));
    expect(screen.getByText(/实时任务读取失败.*503/)).toBeTruthy();
    expect(screen.queryByText("快讯更新")).toBeNull();
    focusManager.setFocused(false);
    await act(() => vi.advanceTimersByTimeAsync(30_000));
    expect(request).toHaveBeenCalledTimes(2);
    await act(async () => { focusManager.setFocused(true); await vi.advanceTimersByTimeAsync(100); });
    expect(screen.getByText("运行中 0")).toBeTruthy();
    expect(request).toHaveBeenCalledTimes(3);
  });

  it("切到历史日期也只查独立的实时接口，已启用计划和旧记录不计入运行中", async () => {
    vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
    const history = { day: "2026-01-01", checked_at: snapshot.checked_at, unavailable: [], timers: [],
      tasks: [{ run_id: "old", status: "running", name: "历史任务", kind: "other" }],
      dagster: { clocks: [{ status: "RUNNING", name: "premarket_daily" }], runs: [] } };
    const request = vi.fn(async (path: string) => Response.json(path === "/api/scheduler/activity" ? snapshot
      : path.startsWith("/api/scheduler/day-map") ? history : { day: history.day, calls: [], items: [] }));
    vi.stubGlobal("fetch", request);
    render(<QueryClientProvider client={new QueryClient()}><MemoryRouter initialEntries={["/scheduler?day=2026-01-01"]}>
      <DailyPipelineMap />
    </MemoryRouter></QueryClientProvider>);
    expect(await screen.findByText("运行中 0")).toBeTruthy();
    expect(await screen.findByText(/Dagster 已启用计划 1/)).toBeTruthy();
    expect(request.mock.calls.map(([path]) => path)).toContain("/api/scheduler/day-map?day=2026-01-01");
    fireEvent.click(screen.getByRole("button", { name: "刷新记录" }));
    expect(request.mock.calls.filter(([path]) => path === "/api/scheduler/activity")).toHaveLength(2);
  });
});
