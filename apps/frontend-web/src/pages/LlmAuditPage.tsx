import { useState } from "react";
import { Link } from "react-router-dom";
import { ApiError } from "@/adapters/apiClient";
import { auditPageSize, useLlmAudit } from "@/adapters/llmAudit";
import { auditStatusLabel, auditStatusTone, callerLabel, shortAuditId } from "@/components/llm-audit/llmAuditFormat";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { Button, StateNotice } from "@/components/ui/primitives";
import { formatDateTime } from "@/lib/date";

export default function LlmAuditPage() {
  const [offset, setOffset] = useState(0);
  const query = useLlmAudit(offset);
  const { data, error } = query;
  const denied = error instanceof ApiError && (error.status === 401 || error.status === 403);
  return (
    <div className="finance-page-shell space-y-4">
      <header className="flex items-center justify-between">
        <h1 className="text-xl font-semibold">模型调用审计</h1>
        <Button size="sm" onClick={() => void query.refetch()}>刷新</Button>
      </header>
      {error ? <StateNotice kind="error" title={denied ? "没有读取审计摘要的权限" : "审计摘要读取失败"}
        message={denied ? "请使用具有审计读取权限的会话。" : error.message} onRetry={() => void query.refetch()} />
        : !data ? <StateNotice kind="loading" title="正在读取调用摘要…" />
        : <section className="v338-panel space-y-3">
          <div className="flex items-center justify-between gap-3">
            <h2 className="font-semibold">调用摘要 <span className="text-sm text-[var(--ink-muted)]">共 {data.count} 条</span></h2>
            <div className="flex items-center gap-2 text-sm">
              <Button size="sm" disabled={!offset} onClick={() => setOffset(offset - auditPageSize)}>上一页</Button>
              第 {Math.floor(offset / auditPageSize) + 1} 页
              <Button size="sm" disabled={data.offset + data.limit >= data.count} onClick={() => setOffset(offset + auditPageSize)}>下一页</Button>
            </div>
          </div>
          {data.audits.length ? <div className="overflow-x-auto">
            <table className="w-full text-left text-sm [&_th]:p-2 [&_td]:p-2">
              <thead><tr>{["时间", "模型 / 调用方", "状态", "输入 / 输出字符", "耗时 (ms)", "关联记录"].map(title => <th key={title} scope="col">{title}</th>)}</tr></thead>
              <tbody className="divide-y divide-[var(--border)]">{data.audits.map(row => <tr key={row.audit_id}>
                <td><time dateTime={row.created_at ?? undefined} title={row.created_at ?? undefined}>{formatDateTime(row.created_at)}</time></td>
                <td><strong>{row.model_resolved ?? row.model_requested ?? "未记录模型"}</strong>
                  <div className="text-xs text-[var(--ink-muted)]" title={callerLabel(row.caller)}>{row.caller}</div></td>
                <td><FAStatusPill title={row.status} tone={auditStatusTone(row.status)}>{auditStatusLabel(row.status)}</FAStatusPill></td>
                <td className="tabular-nums">{row.prompt_char_count ?? "—"} / {row.response_char_count ?? "—"}</td>
                <td className="tabular-nums">{row.latency_ms ?? "—"}</td>
                <td>{row.run_id && <div title={row.run_id}>运行 {shortAuditId(row.run_id)}</div>}
                  {row.report_id && <Link className="underline" to={`/reports/${encodeURIComponent(row.report_id)}`} title={row.report_id}>报告 {shortAuditId(row.report_id)}</Link>}
                  {!row.run_id && !row.report_id && "—"}</td>
              </tr>)}</tbody>
            </table>
          </div> : <StateNotice kind="empty" title="暂无模型调用记录" />}
        </section>}
    </div>
  );
}
