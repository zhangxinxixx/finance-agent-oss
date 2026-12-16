import { useQuery, useQueryClient } from "@tanstack/react-query";
import { type FormEvent } from "react";
import { Link, useParams } from "react-router-dom";
import { ApiError } from "@/adapters/apiClient";
import { fetchGoldMacroDailyDraft, hasDraftAuditReaderToken, setDraftAuditReaderToken } from "@/adapters/goldWorkspace";
import { researchTime } from "@/components/gold-workspace/goldPresentation";
import { readingErrorMessage } from "@/components/reading/readingFormat";
import { MarkdownViewer } from "@/components/reports/MarkdownViewer";
import { ReaderToc, ReportReader } from "@/components/research/ReportReader";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { ResearchDetails } from "@/components/shared/ResearchDetails";
import { StateNotice } from "@/components/ui/primitives";

const DRAFT_QUERY_KEY = ["gold-macro-daily-draft"];

export default function GoldMacroDraftPage() {
  const { taskId = "" } = useParams<{ taskId: string }>();
  const client = useQueryClient();
  const query = useQuery({
    queryKey: [...DRAFT_QUERY_KEY, taskId],
    queryFn: ({ signal }) => fetchGoldMacroDailyDraft(taskId, signal),
    gcTime: 0,
    retry: false,
  });
  const draft = query.isError ? undefined : query.data;
  const status = query.error instanceof ApiError ? query.error.status : null;

  function updateToken(value: string) {
    setDraftAuditReaderToken(value);
    void client.resetQueries({ queryKey: DRAFT_QUERY_KEY });
  }

  function submitToken(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const value = String(new FormData(event.currentTarget).get("auditToken") ?? "").trim();
    event.currentTarget.reset();
    if (value) updateToken(value);
  }

  return (
    <ReportReader>
      <div className="v338-reader-page">
        <Link to="/dashboard" className="v338-text-link self-start">← 市场总览</Link>
        {hasDraftAuditReaderToken() && (
          <button type="button" className="v338-btn v338-btn-sm self-start" onClick={() => updateToken("")}>
            清除会话令牌
          </button>
        )}
        {draft ? (
          <>
            <header className="v338-reader-masthead">
              <div className="v338-reader-title-row">
                <h1 className="v338-reader-title">{draft.trade_date} 黄金宏观日报原稿</h1>
                <FAStatusPill tone="warn">
                  {draft.review_issues.length > 0 ? "复核未通过 · 未发布" : "未发布原稿"}
                </FAStatusPill>
              </div>
              <p className="v338-reader-dek">
                研究截止 <time dateTime={draft.as_of}>{researchTime(draft.as_of)}</time> · {draft.model}
              </p>
              {draft.review_issues.length > 0 && (
                <details className="v338-reader-notice">
                  <summary className="cursor-pointer">查看 {draft.review_issues.length} 条复核意见</summary>
                  <ol className="list-decimal space-y-2 py-2 pl-5">
                    {draft.review_issues.map((reason, index) => <li key={index}>{reason}</li>)}
                  </ol>
                </details>
              )}
              {draft.method_markdown && <ResearchDetails label="查看本次发送的日报提示词">
                <div className="whitespace-pre-wrap break-words">{draft.method_markdown}</div>
              </ResearchDetails>}
            </header>
            <div className="v338-reader-layout">
              <aside className="v338-reader-rail"><ReaderToc content={draft.body_markdown} /></aside>
              <div className="v338-reader-main">
                <section className="v338-reader-sheet" aria-label="模型原稿正文">
                  <MarkdownViewer content={draft.body_markdown} readingMode="full" />
                </section>
              </div>
            </div>
          </>
        ) : query.isPending ? (
          <StateNotice kind="loading" title="正在读取研究原稿…" />
        ) : status === 403 ? (
          <>
            <StateNotice kind="error" title="需要审计读取权限" message="请输入审计读取令牌后重试。" />
            <form onSubmit={submitToken} className="flex flex-wrap items-end gap-2">
              <label className="flex flex-col gap-1 text-sm">
                审计读取令牌
                <input type="password" name="auditToken" autoComplete="off" required
                  className="v338-input w-64 rounded border border-[var(--border)] bg-[var(--bg-panel)] px-2 py-1.5" />
              </label>
              <button type="submit" className="v338-btn">重新读取原稿</button>
            </form>
          </>
        ) : (
          <StateNotice kind="error" title="无法读取这份研究原稿"
            message={status === 503 ? "当前访问方式无法读取研究原稿。请联系系统管理员。"
              : readingErrorMessage(query.error, "未能取得本次研究的已核验原文。")}
            onRetry={() => void query.refetch()} />
        )}
      </div>
    </ReportReader>
  );
}
