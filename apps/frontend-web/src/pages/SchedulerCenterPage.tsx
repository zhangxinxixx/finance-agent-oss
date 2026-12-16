import { Fragment, useMemo, useState } from "react";
import { useSchedulerOverview } from "@/hooks/useScheduler";
import {
  CATEGORY_LABELS, CATEGORY_COLORS, getStatusTone,
  formatFileSize, fetchRunDetail, fetchAgentAnalysis, agentAnalysisToTaskRun,
  type SchedulerOverviewResponse, type SchedulerCategoryStat, type SchedulerTaskRun,
  type SchedulerCronJob, type SchedulerOutputItem, type RunDetail,
  type SchedulerInputSourceMatrixItem, type SchedulerInputSourceSummary,
} from "@/adapters/scheduler";
import { RunQualificationSummary } from "@/components/shared/RunQualificationSummary";
import { FAEmptyState } from "@/components/shared/FAEmptyState";
import { FARuntimeLog, type FARuntimeLogEntry, type FARuntimeLogLevel } from "@/components/shared/FARuntimeLog";
import { Link } from "react-router-dom";
import { beijingDay } from "@/lib/date";
import {
  XCircle, RefreshCw, ChevronRight, ArrowRight,
  Search, Database, FileText, Gauge, Activity,
  Clock, Layers, X, ExternalLink, List,
} from "lucide-react";
import { EvidenceRecordActions } from "@/components/shared/EvidenceRecordActions";
import { evidenceLabel, operationEventLabel, operationReadableLabel, operationStatusLabel } from "@/components/operations/operationsLabels";
import { useEffect } from "react";

// ═══════════════════════════════════════════════════════════════
//  TYPES & CONSTANTS
// ═══════════════════════════════════════════════════════════════

type DateRange = 1 | 7;
type CategoryFilter = string;

const STAGE_ORDER = ["collector", "parser", "features", "analysis", "renderer"] as const;
type PipelineStage = (typeof STAGE_ORDER)[number];

const STAGE_META: Record<PipelineStage, { label: string; color: string; icon: string }> = {
  collector:  { label: "采集", color: "#3b82f6", icon: "📡" },
  parser:     { label: "解析", color: "#f59e0b", icon: "🔧" },
  features:   { label: "特征", color: "#8b5cf6", icon: "📊" },
  analysis:   { label: "分析", color: "#10b981", icon: "🧠" },
  renderer:   { label: "输出", color: "#06b6d4", icon: "📄" },
};

function taskTypeToStage(taskType: string): PipelineStage {
  const t = taskType.toLowerCase();
  if (t.includes("gold_perp") || t.includes("collect") || t.includes("fetch") || t.includes("data") || ["technical", "positioning", "dxy", "treasury", "fed", "fred"].includes(t)) return "collector";
  if (t.includes("parse") || t.includes("extract") || t.includes("ocr")) return "parser";
  if (t.includes("feature") || t.includes("compute") || t.includes("calculate")) return "features";
  if (t.includes("analy") || t.includes("agent") || t.includes("regime") || t.includes("impact")) return "analysis";
  if (t.includes("render") || t.includes("report") || t.includes("output") || t.includes("generate") || t.includes("strategy")) return "renderer";
  return "analysis";
}

function matchesFilter(run: SchedulerTaskRun, category: CategoryFilter, query: string): boolean {
  if (category !== "all" && run.category !== category) return false;
  if (query.trim()) {
    const q = query.toLowerCase();
    return `${run.task_name} ${run.task_type} ${run.report_label ?? ""} ${run.status}`.toLowerCase().includes(q);
  }
  return true;
}

function schedulerEventLevel(eventType: string): FARuntimeLogLevel {
  const value = eventType.toUpperCase();
  if (value.includes("FAILED") || value.includes("ERROR")) return "error";
  if (value.includes("BLOCKED") || value.includes("FALLBACK") || value.includes("DEGRADED")) return "warn";
  if (value.includes("FINISHED") || value.includes("SUCCESS") || value.includes("WRITTEN")) return "success";
  if (value.includes("STARTED") || value.includes("STATUS_CHANGED") || value.includes("EVALUATED")) return "info";
  return "debug";
}

function schedulerEventSource(event: RunDetail["events"][number]): string {
  const payload = event.payload ?? {};
  const stepName = typeof payload.step_name === "string" ? payload.step_name : null;
  const source = typeof payload.source === "string" ? payload.source : null;
  return stepName ? operationReadableLabel(stepName, "步骤已登记") : (event.task_id ? `任务${evidenceLabel(event.task_id)}` : source ? operationReadableLabel(source, "来源已登记") : "运行记录");
}

function schedulerEventMessage(event: RunDetail["events"][number]): string {
  const payload = event.payload ?? {};
  const details = [
    typeof payload.reason === "string" ? payload.reason : null,
    typeof payload.blocked_reason === "string" ? payload.blocked_reason : null,
    typeof payload.error_message === "string" ? payload.error_message : null,
    typeof payload.from_status === "string" && typeof payload.to_status === "string"
      ? `${operationStatusLabel(payload.from_status)} → ${operationStatusLabel(payload.to_status)}`
      : null,
  ].filter((item): item is string => Boolean(item));
  const eventLabel = operationEventLabel(event.event_type);
  return details.length > 0 ? `${eventLabel} · ${details.join(" · ")}` : eventLabel;
}

function schedulerEventTime(value: string | null | undefined): string {
  if (!value) return "--:--:--";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleTimeString("zh-CN", {
    timeZone: "Asia/Shanghai",
    hour12: false,
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function formatSourceUpdateTime(value: string | null | undefined): string {
  if (!value) return "暂无";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleString("zh-CN", {
    timeZone: "Asia/Shanghai",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

function formatSourceLogStatus(status: SchedulerInputSourceMatrixItem["task_log_status"]): string {
  if (status === "connected") return "任务已接入";
  if (status === "data_only") return "仅数据接入";
  return "等待接入";
}

function sourceLogTone(status: SchedulerInputSourceMatrixItem["task_log_status"]): string {
  if (status === "connected") return "var(--up)";
  if (status === "data_only") return "var(--warn)";
  return "var(--fg-5)";
}

const SOURCE_GROUP_LABELS: Record<string, string> = {
  macro: "宏观",
  cme: "CME",
  technical: "技术行情",
  positioning: "持仓",
  reports: "报告",
  news: "新闻事件",
};

const SOURCE_TYPE_LABELS: Record<string, string> = {
  api: "接口",
  pdf: "PDF",
  structured: "结构化",
  scraper: "抓取",
  mcp: "MCP 通道",
  calendar: "日历",
  webhook: "消息推送",
  rss: "订阅源",
};

const READINESS_LABELS: Record<string, string> = {
  ready: "已就绪",
  degraded: "降级可用",
  blocked: "阻塞",
  not_configured: "未配置",
};

const TASK_TYPE_LABELS: Record<string, string> = {
  gold_macro_daily_weekday_noon: "黄金宏观早报",
  gold_macro_daily_noon: "黄金宏观早报",
  gold_macro_weekly_sunday: "黄金宏观周报",
  market_risk_weekly_sunday: "市场风险周报",
  gold_macro_weekly: "黄金宏观周报",
  market_risk_weekly: "市场风险周报",
  gold_close_review: "黄金收盘复盘",
  gold_session_research: "日内综合研判",
  gold_perp: "黄金永续采集",
  gold_perp_gate_window: "Gate XAU_USDT 24 小时订单流",
  gold_perp_capture: "黄金永续行情采集",
  gold_perp_ingestion_job: "黄金永续行情入库",
  binance_gold_perp_1m: "Binance 黄金永续 · 每分钟采集",
  bybit_gold_perp_hourly: "Bybit 黄金永续 · 每小时采集",
  macro_collect: "宏观采集",
  macro_feature: "宏观特征",
  report_render: "报告产出",
  fred: "FRED 采集",
  fed: "Fed 采集",
  treasury: "财政部采集",
  dxy: "DXY 采集",
  openbb: "OpenBB 补采",
  cme_download: "CME 下载",
  cme_parse: "CME 解析",
  cme_ingest: "CME 入库",
  option_wall: "期权墙计算",
  options_analysis: "期权分析",
  cme_options: "期权结构加工",
  technical: "技术行情处理",
  positioning: "持仓处理",
  cot: "COT 持仓采集",
  news_collect: "新闻采集",
  news_feature: "新闻特征",
  news_brief: "新闻摘要",
  report_analysis: "报告分析",
  jin10_report: "金十报告加工",
  flash_article_analysis: "快讯文章分析",
  jin10_refresh_jin10_flash: "金十快讯刷新",
  jin10_refresh_jin10_quotes: "金十行情刷新",
  jin10_refresh_jin10_kline: "金十 K 线刷新",
  jin10_refresh_market_candles_daily: "市场日线补缺刷新",
  jin10_refresh_jin10_calendar: "金十日历刷新",
  feishu: "飞书消息采集",
};

const SCHEDULE_DESCRIPTIONS: Record<string, string> = {
  gold_macro_daily_weekday_noon: "工作日 10:00，复盘纽约收盘与亚洲盘，周一核对周报判断",
  gold_macro_weekly_sunday: "周日 12:10，午间新闻更新后生成，供周一早报接续",
  market_risk_weekly_sunday: "周日 12:30，更新流动性与信用数据后生成研究稿，可在综合研究中查看",
  gold_perp_ingestion_job: "采集交易所黄金永续行情并写入数仓",
  binance_gold_perp_1m: "每分钟采集行情与持仓量，每五分钟补充历史数据",
  bybit_gold_perp_hourly: "每个整点启动一小时的 Bybit 采集",
};

function formatSourceGroup(value: string): string {
  return SOURCE_GROUP_LABELS[value] ?? operationReadableLabel(value, "来源分组尚未说明");
}

function formatSourceType(value: string): string {
  return SOURCE_TYPE_LABELS[value] ?? operationReadableLabel(value, "来源类型尚未说明");
}

function formatReadinessState(value: string | null): string {
  if (!value) return "状态待确认";
  return READINESS_LABELS[value] ?? operationStatusLabel(value);
}

function formatTaskTypeLabel(value: string): string {
  const capture = /^(binance|bybit|coinglass)(?: XAU perpetual |_)(live|archive|reference)$/i.exec(value.replace(/^gold_perp_/, ""));
  if (capture) {
    const venue: Record<string, string> = { binance: "Binance", bybit: "Bybit", coinglass: "CoinGlass" };
    const mode: Record<string, string> = { live: "实时采集", archive: "历史归档", reference: "对照快照" };
    return `${venue[capture[1].toLowerCase()]} 黄金永续 · ${mode[capture[2].toLowerCase()]}`;
  }
  if (/[^\x00-\x7F]/.test(value)) return value;
  return TASK_TYPE_LABELS[value] ?? TASK_TYPE_LABELS[value.toLowerCase()] ?? operationReadableLabel(value, "任务类型尚未说明");
}

function formatExpectedTasks(tasks: string[]): string {
  if (tasks.length === 0) return "未定义";
  const labels = tasks.map(formatTaskTypeLabel);
  if (labels.length <= 3) return labels.join(" / ");
  return `${labels.slice(0, 3).join(" / ")} +${labels.length - 3}`;
}

function formatRecentTasks(source: SchedulerInputSourceMatrixItem): string {
  if (source.latest_task_run?.task_name) return formatTaskTypeLabel(source.latest_task_run.task_name);
  if (source.recent_task_types.length > 0) return source.recent_task_types.map(formatTaskTypeLabel).join(" / ");
  return "暂无";
}

// ═══════════════════════════════════════════════════════════════
//  HEADER  — Stats + Controls
// ═══════════════════════════════════════════════════════════════

function HeaderBar({
  data, onRefresh, days, setDays, query, setQuery,
}: {
  data: SchedulerOverviewResponse; onRefresh: () => void;
  days: DateRange; setDays: (d: DateRange) => void;
  query: string; setQuery: (q: string) => void;
}) {
  const { summary } = data;
  const { data_sources_ok: healthy, data_sources_total: total } = summary;
  const missingTaskStats = summary.failed_count == null || summary.success_count == null;
  const partial = data.data_completeness === "partial" || healthy == null || total == null || missingTaskStats;
  const hasFailure = (summary.failed_count ?? 0) > 0 || (healthy != null && total != null && healthy !== total);
  let status = "运行正常";
  let tone = "bg-[var(--up)]";
  if (hasFailure) {
    status = "存在异常";
    tone = "bg-[var(--down)]";
  } else if (partial) {
    status = "部分可用";
    tone = "bg-[var(--warn)]";
  } else if (total === 0) {
    status = "暂无数据源";
    tone = "bg-[var(--ink-muted)]";
  }
  const sourceHealthTone = healthy == null || total == null
    ? "text-[var(--warn)]"
    : total === 0
      ? "text-[var(--ink-muted)]"
      : healthy < total
        ? "text-[var(--impact-pressure-ink)]"
        : "text-[var(--impact-support-ink)]";

  return (
    <div className="space-y-3">
      <header className="v338-page-head !mb-0">
        <div className="v338-page-head-title">
          <h1>调度网格</h1>
          <span className="inline-flex items-center gap-1.5 rounded-full border border-[var(--border)] bg-[var(--bg-surface)] px-2.5 py-0.5 text-[11.5px] font-medium text-[var(--ink-2)]">
            <span className={`w-1.5 h-1.5 rounded-full ${tone}`} />
            {status}
          </span>
          <span className="v338-page-head-meta">按交易日与管线阶段查看采集、解析、特征、分析与报告产出</span>
        </div>
        <div className="v338-page-head-actions">
          <Link to="/scheduler" className="v338-btn v338-btn-sm">
            <Activity size={13} aria-hidden="true" />
            DAG 流程图
          </Link>
          <Link to="/scheduler/tasks" className="v338-btn v338-btn-sm">
            <List size={13} aria-hidden="true" />
            任务清单
          </Link>
          <button type="button" onClick={onRefresh} aria-label="刷新任务" className="v338-btn v338-btn-sm">
            <RefreshCw size={12.5} aria-hidden="true" />
            刷新
          </button>
        </div>
      </header>

      {partial && <p role="status" className="rounded-md bg-[var(--warn-soft)] px-4 py-2 text-[var(--warn)]">
        {data.overview_source === "dagster_fallback"
          ? "调度概览 API 读取失败，仅显示 Dagster 运行与调度记录。来源健康和产出统计缺失。"
          : [missingTaskStats ? "任务状态统计缺失。" : "",
             healthy == null || total == null ? "来源健康统计缺失。" : "",
             data.missing_sections?.includes("daily_summary") ? "每日汇总缺失。" : "",
             data.artifacts_summary == null ? "产出统计缺失。" : ""].join("") || "部分概览数据缺失。"}
      </p>}
      <div className="v338-kv-strip-4 !mb-0">
        <div className="v338-kv-cell">
          <span className="v338-kv-label">今日执行（北京时间）</span>
          <span className="v338-kv-value">{summary.today_runs ?? "缺失"}</span>
          <span className="v338-kv-sub">今天零点后创建的任务数</span>
        </div>
        <div className="v338-kv-cell">
          <span className="v338-kv-label">成功完成</span>
          <span className={`v338-kv-value ${summary.success_count == null ? "text-[var(--warn)]" : "text-[var(--impact-support-ink)]"}`}>{summary.success_count ?? "缺失"}</span>
          <span className="v338-kv-sub">所选窗口内成功记录</span>
        </div>
        <div className="v338-kv-cell">
          <span className="v338-kv-label">失败任务</span>
          <span className={`v338-kv-value ${summary.failed_count == null ? "text-[var(--warn)]" : summary.failed_count > 0 ? "text-[var(--impact-pressure-ink)]" : ""}`}>{summary.failed_count ?? "缺失"}</span>
          <span className="v338-kv-sub">点击任务胶囊可查看错误依据</span>
        </div>
        <div className="v338-kv-cell">
          <span className="v338-kv-label">数据源健康</span>
          <span className={`v338-kv-value ${sourceHealthTone}`}>{healthy == null || total == null ? "缺失" : `${healthy}/${total}`}</span>
          <span className="v338-kv-sub">已接入并正常返回的数据源</span>
        </div>
      </div>

      <div className="v338-panel !py-2.5 !px-4 flex flex-wrap items-center gap-3">
        <div className="v338-seg" role="group" aria-label="时间范围切换">
          {[{ v: 1, l: "今天" }, { v: 7, l: "近 7 天" }].map(r => (
            <button
              key={r.v}
              type="button"
              onClick={() => setDays(r.v as DateRange)}
              className={days === r.v ? "active" : ""}
            >
              {r.l}
            </button>
          ))}
        </div>

        <label className="inline-flex h-8 items-center gap-2 rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--bg-subtle)] px-2.5 w-[220px] ml-auto">
          <Search size={13} className="text-[var(--ink-muted)] shrink-0" />
          <input
            type="text"
            placeholder="搜索任务名称、类型或状态…"
            value={query}
            onChange={e => setQuery(e.target.value)}
            className="flex-1 min-w-0 bg-transparent text-[12px] text-[var(--ink-1)] outline-none placeholder:text-[var(--ink-muted)]"
          />
        </label>
      </div>
    </div>
  );
}

// ═══════════════════════════════════════════════════════════════
//  STATUS LEGEND  — Airflow-style legend bar
// ═══════════════════════════════════════════════════════════════

function StatusLegend({ stats }: { stats: Record<string, SchedulerCategoryStat> }) {
  const entries = Object.entries(stats).filter(([, s]) => s.total > 0);
  if (!entries.length) return null;
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-2.5 text-[11.5px] bg-[var(--bg-subtle)] border-b border-[var(--border)]">
      <span className="text-[var(--ink-muted)] font-semibold">分类统计</span>
      {entries.map(([k, s]) => {
        const color = CATEGORY_COLORS[k] ?? "#94a3b8";
        const pct = s.total > 0 ? Math.round((s.success / s.total) * 100) : 0;
        return (
          <div key={k} className="flex items-center gap-1.5">
            <div className="w-2.5 h-2.5 rounded-sm shrink-0" style={{ background: color }} />
            <span className="text-[var(--ink-2)] font-medium">{CATEGORY_LABELS[k] ?? "分类待确认"}</span>
            <span className="font-mono text-[var(--ink-muted)] fa-num">{s.success}/{s.total}</span>
            <div className="w-12 h-1.5 rounded-full bg-[var(--bg-hover)] overflow-hidden">
              <div className="h-full rounded-full transition-all" style={{ width: `${pct}%`, background: color }} />
            </div>
          </div>
        );
      })}
    </div>
  );
}

// ═══════════════════════════════════════════════════════════════
//  PIPELINE GRID  — GitLab CI + dbt lineage hybrid
// ═══════════════════════════════════════════════════════════════

function PipelineGrid({
  runs, onSelectRun, selectedRunId,
}: {
  runs: SchedulerTaskRun[]; onSelectRun: (id: string) => void; selectedRunId: string | null;
}) {
  // Group by date
  const byDate = new Map<string, SchedulerTaskRun[]>();
  for (const r of runs) {
    const d = r.trade_date || "日期未知";
    if (!byDate.has(d)) byDate.set(d, []);
    byDate.get(d)!.push(r);
  }
  const dates = [...byDate.keys()].sort((a, b) => b.localeCompare(a));

  if (!dates.length) return <FAEmptyState title="暂无数据" description="当前时间窗口内暂无管线运行记录" className="py-16" />;

  return (
    <div className="flex-1 overflow-auto">
      {/* Stage header row */}
      <div className="flex items-stretch sticky top-0 z-10 bg-[var(--bg-subtle)] border-b border-[var(--border-strong)]">
        {/* Date label column */}
        <div className="shrink-0 w-[124px] flex items-center px-3.5 py-2.5">
          <span className="text-[11.5px] font-semibold text-[var(--ink-muted)]">交易日</span>
        </div>
        {/* Stage columns */}
        <div className="flex flex-1 min-w-0">
          {STAGE_ORDER.map((stage, i) => {
            const m = STAGE_META[stage];
            const isLast = i === STAGE_ORDER.length - 1;
            return (
              <div key={stage} className="flex-1 min-w-[148px] px-3 py-2.5 border-l border-[var(--border)]">
                <div className="flex items-center gap-1.5">
                  <span className="w-2 h-2 rounded-full shrink-0" style={{ background: m.color }} />
                  <span className="text-[12px] font-semibold text-[var(--ink-1)]">{m.label}</span>
                  {!isLast && (
                    <ArrowRight size={12} className="ml-auto text-[var(--ink-muted)]" />
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* Date rows */}
      {dates.map(date => {
        const dateRuns = byDate.get(date)!;
        // Group by stage
        const stageMap = new Map<PipelineStage, SchedulerTaskRun[]>();
        for (const r of dateRuns) {
          const s = r.report_label ? "renderer" : taskTypeToStage(r.task_type);
          if (!stageMap.has(s)) stageMap.set(s, []);
          stageMap.get(s)!.push(r);
        }

        return (
          <div key={date} className="flex items-stretch group border-b border-[var(--border)] min-h-[64px]">
            {/* Date label */}
            <div className="shrink-0 w-[124px] flex flex-col justify-center px-3.5 py-2 bg-[var(--bg-surface)] group-hover:bg-[var(--bg-subtle)] transition-colors">
              <span className="text-[12.5px] font-mono font-semibold text-[var(--ink-1)] fa-num">{date}</span>
              <span className="text-[11px] text-[var(--ink-muted)] mt-0.5">{dateRuns.length} 个任务</span>
            </div>

            {/* Stage cells */}
            <div className="flex flex-1 min-w-0">
              {STAGE_ORDER.map((stage, i) => {
                const stageRuns = stageMap.get(stage) || [];
                const m = STAGE_META[stage];
                const isLast = i === STAGE_ORDER.length - 1;
                const nextStage = !isLast ? STAGE_ORDER[i + 1] : null;
                const nextRuns = nextStage ? (stageMap.get(nextStage) || []) : [];
                // 当前阶段有任务且下一阶段也有任务时才画连线
                const hasFlow = stageRuns.length > 0 && nextRuns.length > 0;

                return (
                  <Fragment key={stage}>
                    <div className="flex-1 min-w-[148px] p-2 border-l border-[var(--border)] bg-[var(--bg-surface)] group-hover:bg-[var(--bg-subtle)] transition-colors relative">
                      {stageRuns.length === 0 ? (
                        <div className="h-full flex items-center justify-center">
                          <div className="w-2 h-2 rounded-full bg-[var(--border-strong)]" title="无任务" />
                        </div>
                      ) : (
                        <div className="flex flex-col gap-1.5">
                          {stageRuns.map(run => {
                            const tone = getStatusTone(run.status);
                            const isSelected = selectedRunId === run.run_id;
                            const dotColor = tone === "up" ? "var(--up)" : tone === "down" ? "var(--down)" : tone === "warn" ? "var(--warn)" : "var(--ink-muted)";
                            const bg = tone === "up" ? "var(--color-up-subtle)" : tone === "down" ? "var(--color-down-subtle)" : "var(--bg-subtle)";

                            return (
                              <button
                                key={run.run_id}
                                type="button"
                                title={run.run_id}
                                onClick={() => onSelectRun(run.run_id)}
                                className="flex items-center gap-2 rounded-[var(--radius-sm)] px-2.5 py-1.5 text-left border transition-all hover:border-[var(--border-strong)] w-full"
                                style={{
                                  borderColor: isSelected ? m.color : "var(--border)",
                                  background: isSelected ? "var(--gold-soft)" : bg,
                                  boxShadow: isSelected ? `0 0 0 1px ${m.color}40` : "none",
                                }}
                              >
                                <div className="w-2 h-2 rounded-full shrink-0" style={{ background: dotColor }} />
                                <div className="min-w-0 flex-1">
                                  <div className="text-[12px] font-medium text-[var(--ink-1)] truncate leading-snug">{run.report_label ?? formatTaskTypeLabel(run.task_name)}</div>
                                  {!run.report_label && <div className="text-[10.5px] text-[var(--ink-muted)] truncate">{formatTaskTypeLabel(run.task_type)}</div>}
                                </div>
                                {isSelected && <ChevronRight size={13} className="text-[var(--ink-2)] shrink-0" />}
                              </button>
                            );
                          })}
                        </div>
                      )}
                      {/* 数据流箭头 → 下一阶段 */}
                      {hasFlow && (
                        <ArrowRight size={13} className="absolute -right-[7px] top-1/2 -translate-y-1/2 text-[var(--gold-accent)] opacity-55 z-10 pointer-events-none" />
                      )}
                    </div>
                  </Fragment>
                );
              })}
            </div>
          </div>
        );
      })}
    </div>
  );
}

// ═══════════════════════════════════════════════════════════════
//  TASK DETAIL DRAWER  — Prefect-style slide-out panel
// ═══════════════════════════════════════════════════════════════

export function TaskDetailDrawer({ runId, runType, onClose }: { runId: string; runType: "task" | "agent"; onClose: () => void }) {
  const [detail, setDetail] = useState<RunDetail | null>(null);
  const [loading, setLoading] = useState(runType === "task");
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (runType === "agent") { setLoading(false); return; }
    setLoading(true); setError(null);
    let current = true;
    setDetail(null);
    fetchRunDetail(runId)
      .then(result => { if (current) setDetail(result); })
      .catch(cause => { if (current) setError(cause.message); })
      .finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, [runId, runType]);

  return (
    <aside className="v338-panel !p-0 shrink-0 w-[380px] overflow-auto flex flex-col">
      {/* Header */}
      <div className="flex items-center gap-2 px-4 py-3 border-b border-[var(--border)] sticky top-0 bg-[var(--bg-surface)] z-10">
        <h3 className="text-[13.5px] font-semibold text-[var(--ink-1)] flex-1 truncate">任务详情</h3>
        {runType !== "agent" && (
        <a
          href={`/agent-tasks/${runId}`}
          target="_blank"
          rel="noopener noreferrer"
          className="v338-btn v338-btn-sm !h-7 !px-2.5 !text-[11.5px]"
        >
          全屏 <ExternalLink size={11.5} />
        </a>
        )}
        <button type="button" onClick={onClose} aria-label="关闭详情" className="rounded-[var(--radius-sm)] p-1 hover:bg-[var(--bg-hover)] text-[var(--ink-muted)] hover:text-[var(--ink-1)]">
          <X size={14} />
        </button>
      </div>

      {/* Content */}
      <div className="p-4">
        {loading && <div className="flex justify-center py-8"><RefreshCw size={18} className="animate-spin text-[var(--ink-muted)]" /></div>}
        {error && <div className="space-y-2 py-4 text-center text-[12px] text-[var(--down)]"><div>任务详情读取失败。</div><EvidenceRecordActions record={error} label="读取错误依据" /></div>}
        {runType === "agent" && !loading && (
          <div className="space-y-3 text-[12px]">
            <div className="rounded-[var(--radius-md)] border border-[var(--border)] px-3 py-2.5 bg-[var(--bg-subtle)]">
              <span className="text-[11px] text-[var(--ink-muted)]">来源</span>
              <div className="mt-0.5 font-semibold text-[var(--ink-1)]">智能体分析产出</div>
              <div className="text-[var(--ink-3)] mt-1 leading-relaxed">此条目为智能体分析产出，非任务管线调度条目</div>
            </div>
          </div>
        )}

        {detail && (
          <div className="space-y-4 text-[12px]">
            {/* Meta grid */}
            <div className="grid grid-cols-2 gap-2">
              {[
                { l: "运行标识", v: detail.run_id },
                { l: "类型", v: formatTaskTypeLabel(detail.task_type) },
                { l: "状态", v: operationStatusLabel(detail.status) },
                { l: "交易日", v: detail.trade_date || "—" },
                { l: "耗时", v: (detail.started_at && detail.ended_at ? ((new Date(detail.ended_at).getTime() - new Date(detail.started_at).getTime()) / 1000).toFixed(1) + "s" : "—") },
                { l: "步骤数", v: `${detail.steps.length}` },
              ].map(({ l, v }) => (
                <div key={l} className="rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--bg-subtle)] px-2.5 py-2">
                  <div className="text-[11px] text-[var(--ink-muted)] mb-0.5">{l}</div>
                  <div className="font-mono text-[12px] font-semibold text-[var(--ink-1)] truncate fa-num" title={v}>{v}</div>
                </div>
              ))}
            </div>

            {detail.qualification ? <RunQualificationSummary qualification={detail.qualification} showRunStatus={false} /> : null}

            {/* Error banner */}
            {(detail.error_summary || detail.error) && (
              <div className="rounded-[var(--radius-md)] border border-[var(--down-border)] bg-[var(--down-soft)] px-3 py-2.5 text-[12px] text-[var(--down)]">
                {operationReadableLabel(detail.error_summary || detail.error, "任务执行返回错误说明。")}
                <div className="mt-2"><EvidenceRecordActions record={detail.error_summary || detail.error} label="任务错误依据" /></div>
              </div>
            )}

            {/* Steps pipeline */}
            {detail.steps.length > 0 && (
              <div>
                <div className="flex items-center gap-1.5 mb-2.5">
                  <Layers size={13} className="text-[var(--gold-accent)]" />
                  <span className="text-[12px] font-semibold text-[var(--ink-2)]">执行步骤</span>
                </div>
                <div className="space-y-2.5">
                  {detail.steps.map((step, idx) => {
                    const executionStatus = step.execution_status ?? step.status;
                    const sc = (() => {
                      const s = executionStatus.toLowerCase();
                      if (s === "success") return "var(--up)";
                      if (s === "failed") return "var(--down)";
                      if (s === "running") return "var(--warn)";
                      return "var(--ink-muted)";
                    })();
                    const taskName = step.name || (step as any).task_name || `步骤 ${idx + 1}`;
                    const allRefs = [...(step.source_refs || []), ...(step.input_refs || []), ...(step.output_refs || []), ...((step as any).artifact_refs || [])];

                    return (
                      <div key={step.step_id || idx} className="flex gap-2.5">
                        {/* Step connector */}
                        <div className="flex flex-col items-center">
                          <div className="w-2.5 h-2.5 rounded-full shrink-0 mt-1.5" style={{ background: sc }} />
                          {idx < detail.steps.length - 1 && <div className="w-px flex-1 mt-1 bg-[var(--border)]" />}
                        </div>
                        {/* Step card */}
                        <div className="flex-1 rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--bg-subtle)] px-3 py-2 min-w-0">
                          <div className="flex items-center gap-1.5 mb-1">
                            <span className="text-[12px] font-semibold text-[var(--ink-1)] truncate">{formatTaskTypeLabel(taskName)}</span>
                            {step.stage && <span className="text-[11px] text-[var(--ink-muted)]">[{formatTaskTypeLabel(step.stage)}]</span>}
                            <span className="flex-1" />
                            <span className="text-[11px] font-medium text-[var(--ink-3)]">{executionStatus === "unknown" ? "执行状态未知" : operationStatusLabel(executionStatus)}</span>
                          </div>

                          {/* Refs */}
                          {allRefs.length > 0 && (
                            <div className="space-y-1 text-[11px] mt-1.5">
                              {step.source_refs && step.source_refs.length > 0 && (
                                <div className="text-[var(--ink-3)]">
                                  <span className="text-[var(--ink-muted)]">来源：</span>
                                  {step.source_refs.slice(0, 3).map((r: any, i: number) => <div key={i} className="mt-0.5 ml-2"><EvidenceRecordActions record={r} url={r.url} label="来源依据" /></div>)}
                                </div>
                              )}
                              {step.output_refs && step.output_refs.length > 0 && (
                                <div className="text-[var(--gold-accent)]">
                                  <span className="text-[var(--ink-muted)]">产出：</span>
                                  {step.output_refs.slice(0, 3).map((r: any, i: number) => <div key={i} className="mt-0.5 ml-2"><EvidenceRecordActions record={r} url={r.url} label="产出依据" /></div>)}
                                </div>
                              )}
                              {((step as any).artifact_refs) && ((step as any).artifact_refs).length > 0 && (
                                <div className="text-[var(--warn)]">
                                  <span className="text-[var(--ink-muted)]">产物：</span>
                                  {((step as any).artifact_refs).slice(0, 3).map((r: any, i: number) => <div key={i} className="mt-0.5 ml-2"><EvidenceRecordActions record={r} label="产物依据" /></div>)}
                                </div>
                              )}
                            </div>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            )}

            {detail.events.length > 0 && (
              <div>
                <div className="flex items-center gap-1.5 mb-2">
                  <Activity size={13} className="text-[var(--gold-accent)]" />
                  <span className="text-[12px] font-semibold text-[var(--ink-2)]">事件时间线</span>
                  <span className="text-[11px] text-[var(--ink-muted)] fa-num">{detail.events.length} 条</span>
                </div>
                <FARuntimeLog
                  className="max-h-[240px] overflow-y-auto"
                  emptyText="暂无事件时间线"
                  entries={detail.events.map((event): FARuntimeLogEntry => ({
                    id: event.id,
                    time: schedulerEventTime(event.created_at),
                    level: schedulerEventLevel(event.event_type),
                    source: schedulerEventSource(event),
                    message: schedulerEventMessage(event),
                  }))}
                />
              </div>
            )}

            {/* Empty steps */}
            {detail.steps.length === 0 && detail.events.length === 0 && (
              <div className="text-[12px] text-[var(--ink-muted)] text-center py-4">暂无步骤或事件数据</div>
            )}
          </div>
        )}
      </div>
    </aside>
  );
}

// ═══════════════════════════════════════════════════════════════
//  MAIN PAGE
// ═══════════════════════════════════════════════════════════════

export function SchedulerCenterPage() {
  const [days, setDays] = useState<DateRange>(7);
  const [category] = useState<CategoryFilter>("all");
  const [query, setQuery] = useState("");
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [selectedRunType, setSelectedRunType] = useState<"task" | "agent">("task");
  const [agentRuns, setAgentRuns] = useState<SchedulerTaskRun[]>([]);
  const { data, isLoading, isError, error, refresh } = useSchedulerOverview(days);

  // 拉取 Agent Analysis 数据并合并为管线任务（后端按 trade_date 参数被忽略，取一次即可）
  useEffect(() => {
    if (!data || data.overview_source === "dagster_fallback") return;
    // 只拉一次最新 30 天的 agent 分析
    fetchAgentAnalysis("latest").then(items => {
      const merged = items.filter(a => a.agent_name).map(agentAnalysisToTaskRun);
      setAgentRuns(merged);
    }).catch(() => {});
  }, [data]);

  function handleSelectRun(runId: string) {
    const isAgent = agentRuns.some(r => r.run_id === runId);
    setSelectedRunId(runId);
    setSelectedRunType(isAgent ? "agent" : "task");
  }

  const filteredRuns = useMemo(() => {
    if (!data) return [];
    // Date cutoff based on selected range
    const cutoffStr = beijingDay(new Date(Date.now() - days * 86_400_000));
    const byDate = (r: SchedulerTaskRun) => {
      if (!r.trade_date) return true; // 无日期的任务保留
      return r.trade_date >= cutoffStr;
    };
    const taskRuns = data.task_runs.filter(r => matchesFilter(r, category, query) && byDate(r));
    const agentFiltered = data.overview_source === "dagster_fallback" ? [] : agentRuns.filter(r => matchesFilter(r, category, query) && byDate(r));

    // 去重：同一 (日期, 任务类型) 只保留最新一条（按 started_at 降序）
    function dedupByDateType(runs: SchedulerTaskRun[]): SchedulerTaskRun[] {
      const seen = new Map<string, SchedulerTaskRun>();
      // 先按 started_at 降序排列，保证最新在前
      const sorted = [...runs].sort((a, b) => {
        const ta = a.started_at ?? "";
        const tb = b.started_at ?? "";
        return tb.localeCompare(ta);
      });
      for (const r of sorted) {
        const key = `${r.trade_date || "nodate"}::${r.task_type}`;
        if (!seen.has(key)) seen.set(key, r);
      }
      return [...seen.values()];
    }

    const dedupedTasks = dedupByDateType(taskRuns);
    const dedupedAgents = dedupByDateType(agentFiltered);
    const taskIds = new Set(dedupedTasks.map(r => r.run_id));
    const uniqueAgent = dedupedAgents.filter(r => !taskIds.has(r.run_id));
    return [...dedupedTasks, ...uniqueAgent];
  }, [data, category, query, agentRuns, days]);

  if (isLoading)
    return <PageShell><div className="flex justify-center py-20"><RefreshCw size={20} className="animate-spin text-[var(--fg-5)]" /></div></PageShell>;
  if (isError)
    return <PageShell><div className="flex flex-col items-center py-20"><XCircle size={28} className="mb-2 text-[var(--down)]" /><span className="text-sm text-[var(--fg-3)]">调度概览读取失败。</span>{error ? <div className="mt-3"><EvidenceRecordActions record={error.message} label="读取错误依据" /></div> : null}<button onClick={refresh} className="mt-2 rounded border px-3 py-1 text-xs">重试</button></div></PageShell>;
  if (!data) return null;

  const { category_stats, data_source_status, cron_jobs, artifacts_summary } = data;

  return (
    <PageShell>
      <div className="flex flex-1 flex-col gap-4 min-h-0">
        <HeaderBar data={data} onRefresh={refresh} days={days} setDays={setDays} query={query} setQuery={setQuery} />

        <div className="flex-1 flex gap-4 min-h-0">
          {/* Pipeline grid (left) */}
          <section className="v338-panel !p-0 flex-1 flex flex-col min-w-0 overflow-hidden">
            <StatusLegend stats={category_stats} />
            <PipelineGrid runs={filteredRuns} onSelectRun={handleSelectRun} selectedRunId={selectedRunId} />
          </section>

          {/* Detail drawer (right, when selected) */}
          {selectedRunId && <TaskDetailDrawer key={`${selectedRunType}:${selectedRunId}`} runId={selectedRunId} runType={selectedRunType} onClose={() => setSelectedRunId(null)} />}

          {/* Sidebar (right, when no selection) */}
          {!selectedRunId && (
            <aside className="shrink-0 w-[360px] overflow-auto">
              <SidePanel
                dataSource={data_source_status}
                sourceSummary={data.input_source_summary}
                sourceMatrix={data.input_source_matrix}
                cronJobs={cron_jobs}
                cronJobsSource={data.cron_jobs_source}
                cronJobsError={data.cron_jobs_error}
                outputs={artifacts_summary?.recent_outputs}
              />
            </aside>
          )}
        </div>
      </div>
    </PageShell>
  );
}

function SidePanel({
  dataSource,
  sourceSummary,
  sourceMatrix,
  cronJobs,
  cronJobsSource,
  cronJobsError,
  outputs,
}: {
  dataSource: SchedulerOverviewResponse["data_source_status"];
  sourceSummary: SchedulerInputSourceSummary | null;
  sourceMatrix: SchedulerInputSourceMatrixItem[] | null;
  cronJobs: SchedulerCronJob[];
  cronJobsSource?: string;
  cronJobsError?: string | null;
  outputs?: SchedulerOutputItem[];
}) {
  const coverageTone = !dataSource
    ? "text-[var(--warn)]"
    : dataSource.total === 0
      ? "text-[var(--ink-muted)]"
      : dataSource.ok < dataSource.total
        ? "text-[var(--impact-pressure-ink)]"
        : "text-[var(--impact-support-ink)]";
  const coverageBarTone = !dataSource || dataSource.total === 0
    ? "bg-[var(--ink-muted)]"
    : dataSource.ok < dataSource.total
      ? "bg-[var(--impact-pressure-ink)]"
      : "bg-[var(--impact-support-ink)]";

  return (
    <div className="flex flex-col gap-3">
      <section className="v338-panel !p-4">
        <div className="flex items-center gap-2 mb-2.5">
          <Database size={13.5} className="text-[var(--gold-accent)]" />
          <span className="text-[13px] font-semibold text-[var(--ink-1)]">数据源覆盖</span>
          <span className={`ml-auto text-[12px] font-mono font-semibold ${coverageTone} fa-num`}>{dataSource ? `${dataSource.ok}/${dataSource.total}` : "未获取"}</span>
        </div>
        {dataSource && <div className="h-1.5 rounded-full bg-[var(--bg-subtle)] overflow-hidden">
          <div className={`h-full rounded-full ${coverageBarTone} transition-all`} style={{ width: `${(dataSource.ok / Math.max(dataSource.total, 1)) * 100}%` }} />
        </div>}
      </section>

      <section className="v338-panel !p-4">
        <div className="flex items-center justify-between gap-2 mb-3">
          <div className="flex items-center gap-2">
            <Gauge size={13.5} className="text-[var(--gold-accent)]" />
            <span className="text-[13px] font-semibold text-[var(--ink-1)]">输入源接入矩阵</span>
          </div>
          <span className="text-[11.5px] text-[var(--ink-muted)] fa-num">{sourceSummary ? `${sourceSummary.total} 个源` : "未获取"}</span>
        </div>
        {sourceSummary && <div className="grid grid-cols-3 gap-2">
          {[
            { label: "任务已接入", value: sourceSummary.connected, color: "var(--up)" },
            { label: "仅数据接入", value: sourceSummary.data_only, color: "var(--warn)" },
            { label: "等待接入", value: sourceSummary.waiting, color: "var(--ink-3)" },
          ].map((item) => (
            <div key={item.label} className="rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--bg-subtle)] px-2.5 py-2">
              <div className="text-[11px] text-[var(--ink-muted)]">{item.label}</div>
              <div className="mt-0.5 text-[15px] font-mono font-bold fa-num" style={{ color: item.color }}>{item.value}</div>
            </div>
          ))}
        </div>}
        <div className="mt-3 space-y-2 max-h-[520px] overflow-y-auto pr-1">
          {sourceMatrix == null && sourceSummary != null && "未获取"}
          {sourceMatrix?.map((source) => {
            const tone = sourceLogTone(source.task_log_status);
            return (
              <div key={source.source_key} className="rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--bg-subtle)] px-3 py-2.5">
                <div className="flex items-start gap-2">
                  <div className="mt-1.5 h-2 w-2 rounded-full shrink-0" style={{ background: tone }} />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <span className="truncate text-[12.5px] font-semibold text-[var(--ink-1)]">{source.source_label}</span>
                      <span className="rounded-full px-2 py-0.5 text-[10.5px] font-semibold shrink-0" style={{ background: `${tone}16`, color: tone }}>
                        {formatSourceLogStatus(source.task_log_status)}
                      </span>
                    </div>
                    <div className="mt-1 text-[11px] text-[var(--ink-muted)]">
                      {formatSourceGroup(source.source_group)} · {formatSourceType(source.source_type)}
                    </div>
                    <div className="mt-1.5 grid grid-cols-2 gap-x-2 gap-y-1 text-[11px] text-[var(--ink-3)]">
                      <div>最新：{formatSourceUpdateTime(source.latest_update_time)}</div>
                      <div>就绪：{formatReadinessState(source.readiness_state)}</div>
                      <div className="col-span-2 truncate">预期：{formatExpectedTasks(source.expected_task_types)}</div>
                      <div className="col-span-2 truncate">最近：{formatRecentTasks(source)}</div>
                    </div>
                    {source.notes && (
                      <div className="mt-1.5 line-clamp-2 text-[11px] text-[var(--ink-muted)]">{source.notes}</div>
                    )}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      </section>

      {(cronJobs.length > 0 || cronJobsError) && (
        <section className="v338-panel !p-4">
          <div className="mb-2.5 flex items-center gap-2">
            <Clock size={13.5} className="text-[var(--gold-accent)]" />
            <span className="text-[13px] font-semibold text-[var(--ink-1)]">定时调度规则</span>
            {cronJobsSource && <span className="text-[11px] text-[var(--ink-muted)] ml-auto">来源已登记</span>}
          </div>
          {cronJobsError && (
            <div className="text-[11.5px] mb-2.5 rounded-[var(--radius-sm)] border border-[var(--warn-border)] bg-[var(--warn-soft)] p-2.5 text-[var(--warn)]">
              调度状态不可用，具体原因已登记。
              <div className="mt-2"><EvidenceRecordActions record={cronJobsError} label="调度错误依据" /></div>
            </div>
          )}
          <div className="space-y-2.5">
            {cronJobs.map(j => (
              <div key={j.job_id || j.name} className="flex items-start gap-2 rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--bg-subtle)] px-2.5 py-2">
                <div className={`mt-1.5 w-2 h-2 rounded-full shrink-0 ${j.enabled ? "bg-[var(--up)]" : "bg-[var(--ink-muted)]"}`} />
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <span className="text-[12px] font-medium flex-1 truncate text-[var(--ink-1)]">{formatTaskTypeLabel(j.name)}</span>
                    <span className="text-[length:var(--type-label)] text-[var(--ink-muted)]">
                      {j.enabled ? "已启用" : j.status === "STOPPED" ? "已停用" : "状态待核"}
                    </span>
                  </div>
                  <div className="text-[11px] text-[var(--ink-muted)] mt-0.5">
                    {SCHEDULE_DESCRIPTIONS[j.name] ?? "调度规则已登记"}
                    {j.execution_timezone ? ` · ${j.execution_timezone}` : ""}
                    {j.next_run_at ? ` · 下次 ${formatSourceUpdateTime(j.next_run_at)}` : ""}
                  </div>
                  <div className="mt-1.5"><EvidenceRecordActions record={j} label="调度规则依据" /></div>
                </div>
              </div>
            ))}
          </div>
        </section>
      )}

      {outputs && outputs.length > 0 && (
        <section className="v338-panel !p-4">
          <div className="flex items-center gap-2 mb-2.5">
            <FileText size={13.5} className="text-[var(--gold-accent)]" />
            <span className="text-[13px] font-semibold text-[var(--ink-1)]">最近产出</span>
          </div>
          <div className="space-y-1.5">
            {outputs.slice(0, 8).map(o => (
              <div key={o.path} className="flex items-center gap-2 text-[11.5px] py-1 border-b border-[var(--border)] last:border-b-0">
                <span className="flex-1 truncate text-[var(--ink-2)]">产出已登记</span>
                <span className="font-mono text-[var(--ink-muted)] fa-num">{formatFileSize(o.size)}</span>
                <EvidenceRecordActions record={o} label="产出依据" />
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}

function PageShell({ children }: { children: React.ReactNode }) {
  return <div className="finance-page-shell flex flex-col h-full">{children}</div>;
}

export default SchedulerCenterPage;
