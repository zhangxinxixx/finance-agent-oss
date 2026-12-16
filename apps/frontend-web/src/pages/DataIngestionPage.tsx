import { useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Database, ExternalLink, RefreshCw, RotateCcw, Search } from "lucide-react";

import { triggerIngestionRetry } from "@/adapters/dataIngestion";
import { FACard } from "@/components/shared/FACard";
import { FAEmptyState } from "@/components/shared/FAEmptyState";
import { FAPageScaffold } from "@/components/shared/FAPageScaffold";
import { FAStatusPill, type FAStatusTone } from "@/components/shared/FAStatusPill";
import { FAWarningBanner } from "@/components/shared/FAWarningBanner";
import { FAWorkspaceHeader } from "@/components/shared/FAWorkspaceHeader";
import { LoadingSkeleton } from "@/components/shared/LoadingSkeleton";
import { useDataIngestion } from "@/hooks/useDataIngestion";
import { formatDateTime } from "@/lib/date";
import type { DataSourceStatusViewModel, DownstreamStatus } from "@/types/data-ingestion";

const consumptionStates = {
  READY: { label: "输入可用", detail: "输入已就绪", tone: "up" },
  DEGRADED: { label: "输入降级", detail: "部分可用", tone: "warn" },
  BLOCKED: { label: "输入阻断", detail: "输入尚未就绪", tone: "down" },
  UNKNOWN: { label: "未知 / 待核验", detail: "输入状态待核验", tone: "dim" },
} as const satisfies Record<DownstreamStatus, { label: string; detail: string; tone: FAStatusTone }>;

const consumptionFilters = Object.keys(consumptionStates) as DownstreamStatus[];

function statusLabel(status: DataSourceStatusViewModel["status"]): string {
  if (status === "available") return "可用";
  if (status === "partial") return "部分可用";
  if (status === "error") return "异常";
  return "不可用";
}

function officialSourceUrl(source: DataSourceStatusViewModel): string | null {
  const candidate = source.source_refs.find((ref) => ref.source_url)?.source_url ?? null;
  if (!candidate) return null;
  try {
    const url = new URL(candidate);
    return url.protocol === "https:" || url.protocol === "http:" ? url.href : null;
  } catch {
    return null;
  }
}

function formatFreshnessReason(reason: string): string {
  const normalized = reason.trim();
  if (normalized === "ttl_exceeded") return "超过更新时效（ttl_exceeded）";
  if (normalized === "missing_timestamp") return "缺少更新时间戳（missing_timestamp）";
  return reason;
}

type SourceStatusFilter = "all" | DownstreamStatus;

function SourceSummaryCard({ source, retrying, onRetry }: {
  source: DataSourceStatusViewModel;
  retrying: boolean;
  onRetry: (source: DataSourceStatusViewModel) => void;
}) {
  const officialUrl = officialSourceUrl(source);
  const { downstreamStatus, downstreamReason } = source.pipeline_health;
  const { label, detail, tone } = consumptionStates[downstreamStatus];

  return (
    <FACard
      title={source.label}
      eyebrow={source.group}
      accent={tone === "dim" ? "none" : tone}
      action={<FAStatusPill tone={tone}>{label}</FAStatusPill>}
      bodyClassName="space-y-3"
    >
      <div className="grid gap-2 sm:grid-cols-3">
        <div className="rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--bg-subtle)] px-3 py-2">
          <div className="fa-label text-[var(--fg-5)]">分析输入</div>
          <div className="mt-1 fa-body-text">{detail}</div>
        </div>
        <div className="rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--bg-subtle)] px-3 py-2">
          <div className="fa-label text-[var(--fg-5)]">数据源状态</div>
          <div className="mt-1 fa-body-text">{statusLabel(source.status)}</div>
        </div>
        <div className="rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--bg-subtle)] px-3 py-2">
          <div className="fa-label text-[var(--fg-5)]">更新时间</div>
          <div className="mt-1 fa-body-text">{formatDateTime(source.latest_update_time)}</div>
        </div>
      </div>
      {downstreamReason && <p className="fa-muted-text">消费状态依据：{downstreamReason}</p>}
      {(source.freshness_reason || source.status_reason || source.error_message) ? (
        <p className="fa-muted-text">
          {formatFreshnessReason(source.error_message || source.freshness_reason || source.status_reason || "")}
        </p>
      ) : null}
      <div className="flex flex-wrap items-center gap-2">
        {officialUrl ? (
          <a href={officialUrl} target="_blank" rel="noreferrer" className="fa-label inline-flex items-center gap-1 text-[var(--brand)] underline">
            来源网站 <ExternalLink size={11} />
          </a>
        ) : <span className="fa-faint-text">未提供来源链接</span>}
        {source.status !== "available" ? (
          <button type="button" disabled={retrying} onClick={() => onRetry(source)} className="fa-workspace-toolbar-button">
            <RotateCcw size={11} />{retrying ? "已登记…" : "登记重试"}
          </button>
        ) : null}
      </div>
    </FACard>
  );
}

export function DataIngestionPage() {
  const ingestion = useDataIngestion();
  const [params, setParams] = useSearchParams();
  const sourceId = params.get("source_id");
  const [statusFilter, setStatusFilter] = useState<SourceStatusFilter>("all");
  const [query, setQuery] = useState("");
  const [retryingSource, setRetryingSource] = useState<string | null>(null);
  const [actionMessage, setActionMessage] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  async function handleRetry(source: DataSourceStatusViewModel) {
    setRetryingSource(source.id);
    setActionMessage(null);
    setActionError(null);
    try {
      const result = await triggerIngestionRetry(source.id, { actor: "frontend", reason: `从数据可用性摘要登记重试 ${source.label}` });
      setActionMessage(`${source.label}：${result.status === "accepted" ? "重试已登记" : result.status}`);
    } catch (cause) {
      setActionError(cause instanceof Error ? cause.message : "重试登记失败");
    } finally {
      setRetryingSource(null);
    }
  }

  const sources = ingestion.data?.view_model.sources ?? [];
  const filteredSources = useMemo(() => {
    const q = query.trim().toLowerCase();
    return sources.filter((source) => {
      if (statusFilter !== "all" && source.pipeline_health.downstreamStatus !== statusFilter) return false;
      if (sourceId) return source.id === sourceId;
      if (!q) return true;
      return (
        source.label.toLowerCase().includes(q) ||
        source.group.toLowerCase().includes(q) ||
        source.id.toLowerCase().includes(q)
      );
    });
  }, [query, sourceId, sources, statusFilter]);

  if (ingestion.isLoading && !ingestion.data) return <FAPageScaffold><LoadingSkeleton variant="page" /></FAPageScaffold>;

  if (ingestion.isError || !ingestion.data) {
    return <FAPageScaffold><FAWarningBanner title="数据可用性摘要不可用" description={ingestion.error?.message ?? "运行摘要暂时无法读取。"} tone="down" action={<button type="button" onClick={ingestion.refetch} className="fa-workspace-toolbar-button">重试</button>} /></FAPageScaffold>;
  }

  const { view_model: viewModel } = ingestion.data;
  const counts = { READY: 0, DEGRADED: 0, BLOCKED: 0, UNKNOWN: 0 };
  for (const source of sources) counts[source.pipeline_health.downstreamStatus]++;

  return (
    <FAPageScaffold
      toolbar={(
        <div className="fa-page-stack">
          <FAWorkspaceHeader
            icon={Database}
            title="数据可用性"
            actions={<button type="button" onClick={ingestion.refetch} className="fa-workspace-toolbar-button"><RefreshCw size={12} />刷新</button>}
            primaryLabel="输入概况"
            primaryItems={[{ label: "可用", value: `${counts.READY}/${sources.length}` }, { label: "阻断", value: counts.BLOCKED }]}
            secondaryLabel="运行摘要"
            secondaryItems={viewModel.system_status?.latest_run_created_at ? [{ label: "最近运行", value: formatDateTime(viewModel.system_status.latest_run_created_at) }] : []}
          />
          <div className="v338-panel flex flex-wrap items-center justify-between gap-3 px-3.5 py-2.5">
            <div className="v338-seg" role="tablist" aria-label="数据源状态筛选">
              {(
                [
                  ["all", `全部 (${sources.length})`],
                  ...consumptionFilters.map(key => [key, `${consumptionStates[key].label} (${counts[key]})`] as const),
                ] as const
              ).map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  role="tab"
                  aria-selected={statusFilter === key}
                  className={statusFilter === key ? "active" : ""}
                  onClick={() => setStatusFilter(key)}
                >
                  {label}
                </button>
              ))}
            </div>
            <label className="relative min-w-[220px] max-w-[320px] flex-1">
              <Search size={13} className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--ink-muted)]" />
              <input
                type="text"
                aria-label="筛选数据源"
                value={sourceId || query}
                onChange={(event) => {
                  if (sourceId) {
                    const next = new URLSearchParams(params);
                    next.delete("source_id");
                    setParams(next, { replace: true });
                  }
                  setQuery(event.target.value);
                }}
                placeholder="按名称、分组或标识筛选…"
                className="h-8 w-full rounded-full border border-[var(--border)] bg-[var(--bg-subtle)] pl-8 pr-3 text-[12px] text-[var(--ink-1)] placeholder:text-[var(--ink-muted)] focus:border-[var(--gold-border)] focus:outline-none"
              />
            </label>
          </div>
        </div>
      )}
      bodyClassName="fa-page-stack"
    >
      <p className="fa-muted-text">查看数据时点、质量与分析输入状态。研究是否可用，以对应报告的验证结果为准。</p>
      {actionMessage ? <FAWarningBanner title="操作已登记" description={actionMessage} tone="info" /> : null}
      {actionError ? <FAWarningBanner title="操作失败" description={actionError} tone="down" /> : null}
      {filteredSources.length > 0 ? (
        <div className="grid gap-3 xl:grid-cols-2">
          {filteredSources.map((source) => <SourceSummaryCard key={source.id} source={source} retrying={retryingSource === source.id} onRetry={(item) => { void handleRetry(item); }} />)}
        </div>
      ) : <FAEmptyState title="暂无匹配的数据源" description="可切换状态分组或清空搜索词后查看全部数据源。" />}
    </FAPageScaffold>
  );
}

export default DataIngestionPage;
