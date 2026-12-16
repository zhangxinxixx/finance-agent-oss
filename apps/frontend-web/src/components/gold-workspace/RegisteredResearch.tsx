import { ReportArchiveLink } from "@/components/reports/ReportArchiveLink";
import type { ReactNode } from "react";
import type { GoldWorkspace } from "@/types/gold-workspace";
import { useQuery } from "@tanstack/react-query";
import { ApiError } from "@/adapters/apiClient";
import { fetchReportWorkspace } from "@/adapters/goldWorkspace";

export function RegisteredResearch({ reportId, title, children }: { reportId: string; title: string; children: (workspace: GoldWorkspace) => ReactNode }) {
  const read = useQuery({
    queryKey: ["report-workspace", reportId],
    enabled: Boolean(reportId),
    queryFn: ({ signal }) => fetchReportWorkspace(reportId, signal),
    retry: false,
    staleTime: 60_000,
  });
  if (reportId && read.data && !read.error) {
    return children(read.data);
  }
  const inputVerificationFailed = read.error instanceof ApiError && read.error.status === 409;
  let message = "正在核对所选报告…";
  if (!reportId) message = "报告链接缺少版本标识。";
  else if (inputVerificationFailed) message = "本版研究输入未通过核验。所选报告的档案仍可阅读。";
  else if (read.error) message = "本版研究资料读取失败，请重试。";
  return <section className="finance-page-shell">
    <h1 className="fa-page-title">{title}</h1>
    <p role="status">{message}</p>
    {read.error && !inputVerificationFailed && <button type="button" className="gold-text-button" onClick={() => void read.refetch()}>重读本版研究</button>}
    {reportId && <ReportArchiveLink reportId={reportId} className="gold-text-button">查看所选报告与资格 →</ReportArchiveLink>}
  </section>;
}
