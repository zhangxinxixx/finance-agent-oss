import { useState } from "react";
import { Link } from "react-router-dom";
import { useSchedulerOverview } from "@/hooks/useScheduler";
import {
  CATEGORY_LABELS, CATEGORY_COLORS, formatStatus, getStatusTone,
  type SchedulerTaskRun, type SchedulerTaskSortDirection, type TaskStatusGroup,
} from "@/adapters/scheduler";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { FAEmptyState } from "@/components/shared/FAEmptyState";
import { EvidenceRecordActions } from "@/components/shared/EvidenceRecordActions";
import { operationReadableLabel, operationStatusLabel, evidenceLabel } from "@/components/operations/operationsLabels";
import {
  CheckCircle, XCircle, RefreshCw, Search, ChevronUp, ChevronDown,
  ArrowLeft, Activity, ExternalLink,
} from "lucide-react";

type SortField = "task_name" | "task_type" | "trade_date" | "status" | "started_at" | "step_count";
type SortDir = SchedulerTaskSortDirection;


// ── Helpers ──

function statusFilterOptions(): { value: TaskStatusGroup; label: string }[] {
  return [
    { value: "all", label: "全部" },
    { value: "success", label: "成功" },
    { value: "failed", label: "失败 / 阻塞" },
    { value: "running", label: "运行中" },
    { value: "pending", label: "等待中" },
  ];
}

const taskClock = new Intl.DateTimeFormat("sv-SE", {
  timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit",
  hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
});
function formatTime(iso: string | null): string {
  if (!iso) return "—";
  const time = new Date(iso);
  return Number.isNaN(time.getTime()) ? "时间无效" : taskClock.format(time);
}

function taskTypeLabel(value: string, fallback = "任务类型尚未说明"): string {
  const labels: Record<string, string> = {
    macro_collect: "宏观采集",
    macro_feature: "宏观特征",
    report_render: "报告输出",
    cme_download: "CME 下载",
    cme_parse: "CME 解析",
    cme_ingest: "CME 入库",
    option_wall: "期权墙计算",
    options_analysis: "期权分析",
    technical: "技术行情处理",
    positioning: "持仓处理",
    news_collect: "新闻采集",
    news_feature: "新闻特征",
    report_analysis: "报告分析",
  };
  return labels[value] ?? operationReadableLabel(value, fallback);
}

// ═══════════════════════════════════════════════════════════════
//  HEADER
// ═══════════════════════════════════════════════════════════════

function ListHeader({
  query, setQuery, statusFilter, setStatusFilter,
  onRefresh,
  matchedCount,
}: {
  query: string; setQuery: (q: string) => void;
  statusFilter: TaskStatusGroup; setStatusFilter: (s: TaskStatusGroup) => void;
  onRefresh: () => void;
  matchedCount: number;
}) {
  const [draft, setDraft] = useState(query);
  return (
    <div className="v338-panel !py-3 !px-4 flex flex-wrap items-center gap-3">
      {/* Status filter pills */}
      <div className="v338-seg" role="group" aria-label="任务状态筛选">
        {statusFilterOptions().map(o => (
          <button
            key={o.value}
            type="button"
            onClick={() => setStatusFilter(o.value)}
            aria-pressed={statusFilter === o.value}
            className={statusFilter === o.value ? "active" : ""}
          >
            {o.label}
          </button>
        ))}
      </div>

      {/* Search */}
      <form role="search" onSubmit={event => { event.preventDefault(); setQuery(draft.trim()); }} className="inline-flex h-8 items-center gap-2 rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--bg-subtle)] px-2.5 w-[220px] ml-auto">
        <input
          type="text"
          placeholder="搜索任务名称、类型或日期…"
          aria-label="任务名称、类型或日期"
          value={draft}
          onChange={e => setDraft(e.target.value)}
          className="flex-1 min-w-0 bg-transparent text-[12px] text-[var(--ink-1)] outline-none placeholder:text-[var(--ink-muted)]"
        />
        <button type="submit" aria-label="搜索任务"><Search size={14} /></button>
      </form>

      <span className="text-[12px] text-[var(--ink-muted)] fa-num shrink-0">{matchedCount} 条匹配</span>

      <button type="button" onClick={onRefresh} className="v338-btn v338-btn-sm">
        <RefreshCw size={12.5} aria-hidden="true" />
        刷新
      </button>
    </div>
  );
}

// ═══════════════════════════════════════════════════════════════
//  SORT ICON
// ═══════════════════════════════════════════════════════════════

function SortIcon({ field, current, dir }: { field: SortField; current: SortField; dir: SortDir }) {
  if (field !== current) return <span className="w-3" />;
  return dir === "asc" ? <ChevronUp size={12} className="text-[var(--gold-accent)]" /> : <ChevronDown size={12} className="text-[var(--gold-accent)]" />;
}

// ═══════════════════════════════════════════════════════════════
//  TABLE
// ═══════════════════════════════════════════════════════════════

function TaskTable({
  runs, sortField, sortDir, onSort,
}: {
  runs: SchedulerTaskRun[]; sortField: SortField; sortDir: SortDir; onSort: (f: SortField) => void;
}) {
  const columns: { field: SortField; label: string; className: string }[] = [
    { field: "task_name", label: "任务名称", className: "min-w-[220px]" },
    { field: "task_type", label: "类型", className: "min-w-[140px]" },
    { field: "trade_date", label: "交易日", className: "min-w-[100px]" },
    { field: "status", label: "状态", className: "min-w-[96px]" },
    { field: "started_at", label: "开始时间", className: "min-w-[160px]" },
    { field: "step_count", label: "步骤", className: "min-w-[64px] text-right" },
  ];

  if (!runs.length) {
    return (
      <section className="v338-panel">
        <FAEmptyState title="无匹配任务" description="调整筛选条件重试" className="py-12" />
      </section>
    );
  }

  return (
    <section className="v338-panel !p-0 flex-1 overflow-auto">
      <table className="w-full text-left border-collapse">
        {/* Header */}
        <thead className="sticky top-0 z-10 bg-[var(--bg-subtle)]">
          <tr className="border-b border-[var(--border)]">
            {columns.map(col => (
              <th
                key={col.field}
                scope="col"
                aria-sort={sortField === col.field ? (sortDir === "asc" ? "ascending" : "descending") : undefined}
                className={`px-4 py-2.5 text-[11.5px] font-semibold text-[var(--ink-muted)] ${col.className}`}
              >
                <button type="button" onClick={() => onSort(col.field)}
                  className={`flex w-full items-center gap-1 hover:text-[var(--ink-1)] ${col.field === "step_count" ? "justify-end" : ""}`}>
                  {col.label}
                  <SortIcon field={col.field} current={sortField} dir={sortDir} />
                </button>
              </th>
            ))}
            <th className="w-[48px] px-3 py-2.5 text-right text-[11.5px] font-semibold text-[var(--ink-muted)]">详情</th>
          </tr>
        </thead>

        {/* Body */}
        <tbody className="divide-y divide-[var(--border)]">
          {runs.map((run) => {
            const tone = getStatusTone(run.status);
            const color = CATEGORY_COLORS[run.category] ?? "#94a3b8";
            const time = formatTime(run.started_at);

            return (
              <tr
                key={run.run_id}
                className="bg-[var(--bg-surface)] hover:bg-[var(--bg-subtle)] transition-colors"
              >
                <td className="px-4 py-3">
                  <div className="flex items-center gap-2.5">
                    <div className="w-1 h-7 rounded-full shrink-0" style={{ background: color }} />
                    <div className="min-w-0">
                      <div className="text-[13px] font-semibold text-[var(--ink-1)] truncate max-w-[260px]" title={run.task_name}>{run.report_label ?? taskTypeLabel(run.task_name, run.task_name || "未命名任务")}</div>
                      <div className="text-[11px] text-[var(--ink-muted)] mt-0.5">运行记录 {evidenceLabel(run.run_id)}</div>
                    </div>
                  </div>
                </td>
                <td className="px-4 py-3">
                  <span className="inline-flex rounded-full px-2 py-0.5 text-[11px] font-semibold" style={{ background: `${color}18`, color }}>
                    {CATEGORY_LABELS[run.category] ?? "分类待确认"}
                  </span>
                  {!run.report_label && <div className="text-[11px] text-[var(--ink-muted)] mt-1">{taskTypeLabel(run.task_type)}</div>}
                </td>
                <td className="px-4 py-3">
                  <span className="text-[12.5px] font-mono text-[var(--ink-2)] fa-num">{run.trade_date || "—"}</span>
                </td>
                <td className="px-4 py-3">
                  <FAStatusPill tone={tone}>{operationStatusLabel(run.status) || formatStatus(run.status)}</FAStatusPill>
                </td>
                <td className="px-4 py-3">
                  <div className="text-[12px] font-mono text-[var(--ink-2)] fa-num">{time}</div>
                  {run.ended_at && run.started_at && (
                    <div className="text-[11px] font-mono text-[var(--ink-muted)] mt-0.5 fa-num">
                      耗时 {((new Date(run.ended_at).getTime() - new Date(run.started_at).getTime()) / 1000).toFixed(1)}s
                    </div>
                  )}
                </td>
                <td className="px-4 py-3 text-right">
                  <span className="text-[12.5px] font-mono text-[var(--ink-2)] fa-num">{run.step_count == null ? "—" : run.step_count}</span>
                </td>
                <td className="px-3 py-3 text-right">
                  <Link
                    to={`/agent-tasks/${run.run_id}`}
                    className="inline-flex items-center justify-center w-7 h-7 rounded-[var(--radius-sm)] border border-transparent hover:border-[var(--border)] hover:bg-[var(--bg-hover)] text-[var(--ink-3)] hover:text-[var(--gold-accent)] transition-colors"
                    title="查看详情"
                    aria-label="查看任务详情"
                  >
                    <ExternalLink size={13.5} />
                  </Link>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </section>
  );
}

// ═══════════════════════════════════════════════════════════════
//  PAGE
// ═══════════════════════════════════════════════════════════════

export function TaskScheduleListPage() {
  const [query, setQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState<TaskStatusGroup>("all");
  const [sortField, setSortField] = useState<SortField>("started_at");
  const [sortDir, setSortDir] = useState<SortDir>("desc");
  const [offset, setOffset] = useState(0);
  const { data, isLoading, isError, error, refresh } = useSchedulerOverview(30, {
    offset, statusGroup: statusFilter, search: query, sortBy: sortField, sortDir,
  });

  function handleSort(field: SortField) {
    if (sortField === field) {
      setSortDir(d => d === "asc" ? "desc" : "asc");
    } else {
      setSortField(field);
      setSortDir(field === "task_name" ? "asc" : "desc");
    }
    setOffset(0);
  }

  if (isLoading)
    return <PageShell><div className="flex justify-center py-20"><RefreshCw size={20} className="animate-spin text-[var(--fg-5)]" /></div></PageShell>;
  if (isError)
    return <PageShell><div className="flex flex-col items-center py-20"><XCircle size={28} className="mb-2 text-[var(--down)]" /><span className="text-sm text-[var(--fg-3)]">任务清单读取失败。</span>{error ? <div className="mt-3"><EvidenceRecordActions record={error.message} label="读取错误依据" /></div> : null}<button onClick={refresh} className="mt-2 rounded border px-3 py-1 text-xs">重试</button></div></PageShell>;
  if (!data) return null;

  const stats = {
    total: data.overview_source === "dagster_fallback" ? null : data.summary.total_runs,
    success: data.summary.success_count,
    failed: data.summary.failed_count,
    running: data.summary.running_count,
  };
  const detailLabel = query.trim() || statusFilter !== "all" ? "已载入" : "已展示";

  return (
    <PageShell>
      <header className="v338-page-head">
        <div className="v338-page-head-title">
          <h1>任务清单</h1>
          <span className="v338-page-head-meta">近 30 天管线与采集运行记录</span>
        </div>
        <div className="v338-page-head-actions">
          <Link to="/scheduler" className="v338-btn v338-btn-sm">
            <ArrowLeft size={13} aria-hidden="true" />
            返回 DAG 流程图
          </Link>
          <Link to="/scheduler/grid" className="v338-btn v338-btn-sm">
            <Activity size={13} aria-hidden="true" />
            管线网格视图
          </Link>
        </div>
      </header>

      {data.data_completeness === "partial" && (
        <p role="status" className="rounded-md bg-[var(--warn-soft)] px-4 py-2 text-[var(--warn)]">
          {data.overview_source === "dagster_fallback"
            ? "部分可用。仅显示 Dagster 运行记录，来源健康和产出统计缺失。状态计数仅覆盖已读取的作业运行记录。"
            : "部分可用。调度概览有统计数据缺失。"}
        </p>
      )}
      <div className="v338-kv-strip-4">
        <div className="v338-kv-cell">
          <span className="v338-kv-label">近 30 日运行总数</span>
          <span className="v338-kv-value">{stats.total ?? "缺失"}</span>
          <span className="v338-kv-sub">
            今日执行（北京时间）{data.summary.today_runs ?? "缺失"} · {detailLabel} {data.task_runs.length}{stats.total == null ? " 条明细" : ` / 共 ${stats.total} 条`}
          </span>
        </div>
        <div className="v338-kv-cell">
          <span className="v338-kv-label">成功完成</span>
          <span className={`v338-kv-value flex items-center gap-1.5 ${stats.success == null ? "text-[var(--warn)]" : "text-[var(--impact-support-ink)]"}`}>
            <CheckCircle size={15} aria-hidden="true" />
            {stats.success ?? "缺失"}
          </span>
          <span className="v338-kv-sub">含部分成功</span>
        </div>
        <div className="v338-kv-cell">
          <span className="v338-kv-label">失败 / 阻塞</span>
          <span className={`v338-kv-value flex items-center gap-1.5 ${stats.failed == null ? "text-[var(--warn)]" : stats.failed > 0 ? "text-[var(--impact-pressure-ink)]" : ""}`}>
            <XCircle size={15} aria-hidden="true" />
            {stats.failed ?? "缺失"}
          </span>
          <span className="v338-kv-sub">需关注错误日志与重跑</span>
        </div>
        <div className="v338-kv-cell">
          <span className="v338-kv-label">近 30 日标记为运行中的记录</span>
          <span className={`v338-kv-value flex items-center gap-1.5 ${stats.running == null ? "text-[var(--warn)]" : stats.running > 0 ? "text-[var(--impact-mixed-ink)]" : ""}`}>
            {stats.running ?? "缺失"}
          </span>
          <Link className="v338-kv-sub hover:underline" to="/scheduler">查看实时任务 →</Link>
        </div>
      </div>

      <div className="flex flex-1 flex-col gap-3 min-h-0">
        <ListHeader
          query={query} setQuery={value => { setQuery(value); setOffset(0); }}
          statusFilter={statusFilter} setStatusFilter={value => { setStatusFilter(value); setOffset(0); }}
          onRefresh={refresh}
          matchedCount={data.filtered_total}
        />

        <TaskTable runs={data.task_runs} sortField={sortField} sortDir={sortDir} onSort={handleSort} />
        {(offset > 0 || data.has_more) && (
          <nav aria-label="任务明细分页" className="flex shrink-0 items-center justify-end gap-3 text-xs">
            <button className="v338-btn v338-btn-sm" disabled={offset === 0}
              onClick={() => setOffset(Math.max(0, offset - data.limit))}>上一页</button>
            <span>第 {Math.floor(offset / data.limit) + 1} 页</span>
            <button className="v338-btn v338-btn-sm" disabled={!data.has_more}
              onClick={() => setOffset(offset + data.limit)}>下一页</button>
          </nav>
        )}
      </div>
    </PageShell>
  );
}

function PageShell({ children }: { children: React.ReactNode }) {
  return <div className="finance-page-shell flex flex-col h-full">{children}</div>;
}

export default TaskScheduleListPage;
