import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { fetchEditionEvidence, macroDailyEditionIdentity, type EditionEvidence } from "@/adapters/editionEvidence";
import type { GoldWorkspace } from "@/types/gold-workspace";

export type EditionSelection = Pick<GoldWorkspace["research"], "report_id" | "run_id" | "snapshot_id" | "trade_date" | "as_of">;

export function useEditionEvidence(report?: EditionSelection | null) {
  const id = macroDailyEditionIdentity(report);
  const query = useQuery({
    queryKey: ["report-edition-evidence", id],
    queryFn: ({ signal }) => fetchEditionEvidence(id!, signal),
    enabled: id !== null,
    staleTime: 120_000, retry: false,
  });
  const notice = !report?.report_id?.startsWith("gold_macro_daily:") ? null
    : !id ? <p className="analysis-note">本版缺少报告、快照或研究截止标识，无法读取定量证据。</p>
    : query.error ? <p className="analysis-note" role="alert">
    {query.error.message} <button type="button" className="gold-text-button" onClick={() => void query.refetch()}>重读本版证据</button>
  </p> : !query.data ? <p className="analysis-caption" role="status">正在读取本版定量证据…</p> : null;
  return { evidence: notice ? null : query.data ?? null, notice, loading: Boolean(id && query.isPending) };
}

export function EditionEvidenceRead({ report, children }: {
  report: EditionSelection; children: (evidence: EditionEvidence) => ReactNode;
}) {
  const { evidence, notice } = useEditionEvidence(report);
  return evidence ? <>{children(evidence)}</> : notice;
}
