import { createElement, type PropsWithChildren } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { fetchReportWorkspace, normalizeGoldWorkspace } from "@/adapters/goldWorkspace";
import type { ReportItem } from "@/types/dashboard";
import { useDashboardEdition } from "./useDashboardEdition";

vi.mock("@/adapters/goldWorkspace", async importOriginal => ({
  ...await importOriginal<typeof import("@/adapters/goldWorkspace")>(),
  fetchReportWorkspace: vi.fn(),
}));

const current = normalizeGoldWorkspace({
  schema_version: "gold_workspace.v1", generated_at: "2026-12-12T01:00:00Z",
  price: { status: "unavailable" }, factors: [], read_status: { research: "completed" },
  research: { status: "unavailable" },
});
const archive = {
  title: "宏观候选", type: "gold_macro_daily", status: "ready", trade_date: "2026-12-11",
  run_id: "run-1", report_id: "gold_macro_daily:run-1", snapshot_id: "snap-1",
  analysis_cutoff: "2026-12-11T10:35:00.123456+08:00",
} as const;
const identity = { ...archive, data_as_of: "2026-12-11T02:35:00.123456Z", schema_version: "research_identity.v1" };
const frozen = normalizeGoldWorkspace({
  ...current, research: {
    ...archive, status: "historical", latest_status: "available", as_of: identity.data_as_of,
    summary: "候选结论", narrative: "归档正文", output_mode: "candidate", research_identity: identity,
  },
});

function setup(reports: ReportItem[], workspace = current, readFailed = false) {
  const client = new QueryClient();
  return renderHook(props => useDashboardEdition(props.workspace, props.reports, props.readFailed), {
    initialProps: { reports, workspace, readFailed },
    wrapper: ({ children }: PropsWithChildren) => createElement(QueryClientProvider, { client }, children),
  });
}

describe("首页历史研究", () => {
  it("按列表顺序选择可读档案，切版和重读失败后立即隐藏旧结论", async () => {
    vi.mocked(fetchReportWorkspace).mockResolvedValueOnce(frozen);
    const replay = { ...archive, output_mode: "historical_replay" };
    const other = { ...archive, report_id: "gold_macro_daily:run-2", run_id: "run-2" };
    const { result, rerender } = setup([
      { ...archive, type: "options_report" }, { ...archive, status: "pending" }, replay, archive, other,
    ]);
    await waitFor(() => expect(result.current.archivedResearch).toEqual(frozen.research));
    expect(fetchReportWorkspace).toHaveBeenCalledExactlyOnceWith(archive.report_id, expect.anything());
    expect(result.current.archive).toEqual(archive);
    expect(current.research.status).toBe("unavailable");

    vi.mocked(fetchReportWorkspace).mockRejectedValueOnce(new Error("offline"));
    act(() => result.current.refetch());
    await waitFor(() => expect(result.current.error).toContain("读取"));
    expect(result.current.archivedResearch).toBeNull();

    vi.mocked(fetchReportWorkspace).mockResolvedValueOnce(frozen);
    rerender({ reports: [other], workspace: current, readFailed: false });
    expect(result.current.archivedResearch).toBeNull();
    await waitFor(() => expect(result.current.error).toContain("版本"));
    expect(result.current.archivedResearch).toBeNull();
  });

  it("已缓存档案仍须匹配列表快照、微秒截止时间和完整身份", async () => {
    vi.mocked(fetchReportWorkspace).mockResolvedValue(frozen);
    const { result, rerender } = setup([archive]);
    await waitFor(() => expect(result.current.archivedResearch).toBeTruthy());
    for (const changed of [
      { ...archive, snapshot_id: "different" },
      { ...archive, analysis_cutoff: "2026-12-11T02:35:00.123457Z" },
      { ...archive, analysis_cutoff: null },
      { ...archive, research_identity: { ...frozen.research.research_identity!, run_id: "wrong" } },
    ]) {
      rerender({ reports: [changed], workspace: current, readFailed: false });
      expect(result.current.archivedResearch).toBeNull();
      expect(result.current.error).toContain("版本");
    }
    expect(fetchReportWorkspace).toHaveBeenCalledTimes(1);
  });

  it("本期可读、已有原稿、读取失败、超时或列表为空时手动刷新也不发请求", () => {
    const draft = { ...current.research, has_model_draft: true, latest_run_id: "draft",
      latest_trade_date: "2026-12-12", latest_reason: "research_draft_needs_revision" };
    const { result, rerender } = setup([], current);
    act(() => result.current.refetch());
    for (const props of [
      { workspace: frozen, readFailed: false },
      { workspace: { ...current, research: draft }, readFailed: false },
      { workspace: current, readFailed: true },
      { workspace: { ...current, read_status: { ...current.read_status!, research: "timeout" as const } }, readFailed: false },
    ]) {
      rerender({ ...props, reports: [archive] });
      act(() => result.current.refetch());
      expect(result.current.archive).toBeNull();
      expect(result.current.archivedResearch).toBeNull();
    }
    expect(fetchReportWorkspace).not.toHaveBeenCalled();
  });
});
