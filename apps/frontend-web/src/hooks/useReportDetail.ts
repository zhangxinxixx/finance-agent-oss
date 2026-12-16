import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchReportDetailView, fetchReportEvidence, invalidatesReportDetail } from "@/adapters/reports";
import type { ReportDetailView } from "@/types/reports";

interface ReportDetailState {
  data: ReportDetailView | null;
  isLoading: boolean;
  isRefreshing: boolean;
  loadingAttachments: boolean;
  isError: boolean;
  error: Error | null;
  refetch: () => void;
}

export function useReportDetail(reportId: string | undefined): ReportDetailState {
  const cache = useQueryClient();
  const [loadingAttachments, setLoadingAttachments] = useState(false);
  const [result, setResult] = useState<{ reportId: string; data: ReportDetailView } | null>(null);
  const resultRef = useRef<typeof result>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<Error | null>(null);
  const [reloadToken, setReloadToken] = useState(0);
  const pending = useRef<string | null>(reportId ?? null);

  useEffect(() => {
    let cancelled = false;
    const controller = new AbortController();

    async function load() {
      if (!reportId) {
        setResult(null);
        resultRef.current = null;
        setError(new Error("缺少 reportId"));
        setIsLoading(false);
        return;
      }

      pending.current = reportId;
      setIsLoading(true);
      setLoadingAttachments(false);
      setError(null);
      try {
        const initialRead = resultRef.current?.reportId !== reportId;
        const nextData = await fetchReportDetailView(reportId, controller.signal, {
          view: "article",
          cache,
          forceRead: !initialRead,
          onPrimaryRead: initialRead ? data => {
            if (cancelled) return;
            setResult({ reportId, data });
            setLoadingAttachments(true);
            setIsLoading(false);
          } : undefined,
        });
        if (!cancelled) {
          const nextResult = { reportId, data: nextData };
          resultRef.current = nextResult;
          setResult(nextResult);
        }
      } catch (cause) {
        if (!cancelled) {
          if (resultRef.current?.reportId !== reportId || invalidatesReportDetail(cause)) {
            resultRef.current = null;
            setResult(null);
          }
          setError(cause instanceof Error ? cause : new Error("加载报告详情失败"));
        }
      } finally {
        if (!cancelled) {
          setLoadingAttachments(false);
          pending.current = null;
          setIsLoading(false);
        }
      }
    }

    void load();

    return () => {
      cancelled = true;
      controller.abort();
      pending.current = null;
    };
  }, [cache, reportId, reloadToken]);

  return {
    // A route change must never expose the previous report under a new ID,
    // even in the render before the loading effect starts.
    data: result && result.reportId === reportId ? result.data : null,
    isLoading: isLoading || (error === null && result?.reportId !== reportId),
    isRefreshing: isLoading && result !== null && result.reportId === reportId,
    loadingAttachments: loadingAttachments && result?.reportId === reportId,
    isError: error !== null,
    error,
    refetch: () => {
      if (!reportId || pending.current === reportId) return;
      pending.current = reportId;
      setReloadToken((value) => value + 1);
    },
  };
}

/** Reuse the selected evidence across tab changes only while its original reader is mounted. */
export function useReportEvidence(reportId: string, artifactIds: string[], active: boolean) {
  return useQuery({
    queryKey: ["reports", "evidence", reportId, artifactIds],
    queryFn: ({ signal }) => fetchReportEvidence(reportId, artifactIds, signal),
    enabled: active,
    staleTime: Infinity,
    gcTime: 0,
    retry: false,
  });
}

export default useReportDetail;
