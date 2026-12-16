import { Link } from "react-router-dom";
import { ArrowLeft, RefreshCw } from "lucide-react";
import { taskStatusLabel, taskStatusTone, taskTypeLabel, taskTopicSummary } from "@/components/agent-tasks/agentTaskMeta";
import { FAMetricCard } from "@/components/shared/FAMetricCard";
import { FASourceTraceBadge } from "@/components/shared/FASourceTraceBadge";
import { EvidenceRecordActions } from "@/components/shared/EvidenceRecordActions";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { formatDateTime } from "@/lib/date";
import { formatNumber } from "@/lib/format";
import type { TaskReviewViewModel, TaskRunViewModel } from "@/types/agent-task";
import { operationFieldLabel, operationReadableLabel, operationStageLabel } from "@/components/operations/operationsLabels";

export function AgentTaskDetailHero({
  selectedRun,
  source,
  metrics,
  onRefresh,
  className = "",
}: {
  selectedRun: TaskRunViewModel;
  source: string;
  metrics: Array<{ label: string; value: string | number; hint: string }>;
  onRefresh: () => void;
  className?: string;
}) {
  return (
    <div className={`space-y-3 ${className}`.trim()}>
      <header className="v338-page-head !mb-0">
        <div className="space-y-1.5">
          <div className="flex flex-wrap items-center gap-1.5 text-[12px] text-[var(--ink-muted)]">
            <Link to="/scheduler" className="text-[var(--link)] hover:underline">
              调度中心
            </Link>
            <span>/</span>
            <Link to="/scheduler/tasks" className="text-[var(--link)] hover:underline">
              任务清单
            </Link>
            <span>/</span>
            <span>{selectedRun.run_id ? "运行记录已登记" : "运行标识未提供"}</span>
          </div>
          <div className="v338-page-head-title">
            <h1>{taskTypeLabel(selectedRun.task_type)}</h1>
            <div className="flex flex-wrap items-center gap-1.5">
              <FAStatusPill tone={taskStatusTone(selectedRun.status)}>{taskStatusLabel(selectedRun.status)}</FAStatusPill>
              {selectedRun.current_stage ? <FAStatusPill tone="info">{operationStageLabel(selectedRun.current_stage)}</FAStatusPill> : null}
              <FAStatusPill tone="dim">{source === "api" ? "真实接口" : source === "fixture" ? "模拟记录" : operationReadableLabel(source, "来源状态待确认")}</FAStatusPill>
            </div>
          </div>
          <p className="text-[12.5px] text-[var(--ink-3)]">{taskTopicSummary(selectedRun)}</p>
        </div>
        <div className="v338-page-head-actions">
          <Link to="/scheduler/tasks" className="v338-btn v338-btn-sm">
            <ArrowLeft size={13} aria-hidden="true" />
            返回列表
          </Link>
          <button type="button" onClick={onRefresh} className="v338-btn v338-btn-sm">
            <RefreshCw size={12.5} aria-hidden="true" />
            刷新
          </button>
        </div>
      </header>

      <section className="v338-panel space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap gap-2">
            <FASourceTraceBadge source={selectedRun.run_id ? "运行记录已登记" : "运行标识未提供"} status="运行标识" tone="info" snapshotId={selectedRun.snapshot_id ?? null} />
            {selectedRun.snapshot_id ? <FASourceTraceBadge source="输入快照已登记" status="快照标识" tone="dim" /> : null}
            {selectedRun.final_result_id ? <FASourceTraceBadge source="分析结果已登记" status="结果标识" tone="dim" /> : null}
          </div>
          <EvidenceRecordActions
            record={{ run_id: selectedRun.run_id, snapshot_id: selectedRun.snapshot_id, final_result_id: selectedRun.final_result_id }}
            label="任务标识依据"
          />
        </div>

        <div className="grid gap-3 sm:grid-cols-2 2xl:grid-cols-4">
          {metrics.map((metric) => (
            <FAMetricCard key={metric.label} label={metric.label} value={metric.value} hint={metric.hint} />
          ))}
        </div>
      </section>
    </div>
  );
}

export function AgentTaskRuntimeContext({
  selectedRun,
  reviews,
}: {
  selectedRun: TaskRunViewModel;
  reviews: TaskReviewViewModel[];
}) {
  return (
    <section className="v338-panel space-y-3">
      <div className="v338-panel-head !mb-0">
        <div className="v338-panel-title">
          <h3>运行上下文</h3>
        </div>
        <span className="text-[11.5px] text-[var(--ink-muted)]">时间与资源</span>
      </div>
      <div className="grid gap-2.5">
        <FAMetricCard label={operationFieldLabel("started_at")} value={formatDateTime(selectedRun.started_at)} hint="任务开始时间" />
        <FAMetricCard label={operationFieldLabel("ended_at")} value={formatDateTime(selectedRun.ended_at)} hint="任务结束时间" />
        <FAMetricCard label={operationFieldLabel("token_in")} value={formatNumber(selectedRun.token_in, 0)} hint="输入资源量" />
        <FAMetricCard label={operationFieldLabel("token_out")} value={formatNumber(selectedRun.token_out, 0)} hint="输出资源量" />
        <FAMetricCard label={operationFieldLabel("cost_usd")} value={formatNumber(selectedRun.total_cost_usd, 4)} hint="记录的总成本" />
        <FAMetricCard label="关联复核项" value={reviews.length} hint="需要人工关注的条目" />
      </div>
    </section>
  );
}

export function AgentTaskSourceArtifacts({
  selectedRun,
}: {
  selectedRun: TaskRunViewModel;
}) {
  return (
    <>
      <section className="v338-panel space-y-3">
        <div className="v338-panel-head !mb-0">
          <div className="v338-panel-title">
            <h3>数据溯源</h3>
          </div>
          <span className="text-[11.5px] text-[var(--ink-muted)]">来源链路</span>
        </div>
        <div className="text-[12px] text-[var(--ink-3)]">保留来源引用和产物引用，便于回查原始数据、解析结果与最终输出。</div>
        <div className="max-h-[360px] overflow-y-auto pr-1">
          {selectedRun.source_refs.length > 0 ? (
            <div className="space-y-2">
              <div className="text-[12px] text-[var(--ink-3)]">{selectedRun.source_refs.length} 条来源记录已登记，详情可复制核对。</div>
              <EvidenceRecordActions record={selectedRun.source_refs} label="来源引用依据" />
            </div>
          ) : <div className="text-[12px] text-[var(--ink-muted)]">当前任务未返回来源引用</div>}
        </div>
      </section>

      {selectedRun.artifact_refs.length > 0 ? (
        <section className="v338-panel space-y-3">
          <div className="v338-panel-head !mb-0">
            <div className="v338-panel-title">
              <h3>关联产物</h3>
            </div>
            <span className="text-[11.5px] text-[var(--ink-muted)]">产物引用</span>
          </div>
          <div className="max-h-[220px] overflow-y-auto pr-1">
            <div className="flex flex-wrap gap-2">
              {selectedRun.artifact_refs.map((artifact) => (
                <FASourceTraceBadge
                  key={`${artifact.artifact_id}-${artifact.file_path}`}
                  source={operationFieldLabel(artifact.artifact_type || "artifact_type")}
                  status="已登记"
                  tone="dim"
                />
              ))}
            </div>
          </div>
        </section>
      ) : null}
    </>
  );
}
