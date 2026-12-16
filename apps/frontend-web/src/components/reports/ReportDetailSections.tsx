import { ExternalLink } from "lucide-react";
import { Link } from "react-router-dom";
import { reportEditionLink } from "./reportEditionLink";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { RunQualificationSummary } from "@/components/shared/RunQualificationSummary";
import { ReportEvidenceDialog } from "./ReportEvidenceDialog";
import { modelDisplayLabel } from "@/components/llm-audit/llmAuditFormat";
import { formatGoldMainlineLabel, formatGoldNetBiasLabel, goldNetBiasTone, normalizeGoldMainlineId } from "@/components/shared/goldMainlineFormat";
import { getReportDetailStatus, reportFamilyLabel, reportTitleLabel, reviewStatusLabel, statusTone } from "@/components/reports/reportDetailMeta";
import { getDataStatusLabel } from "@/lib/status";
import type { FATabOption } from "@/components/shared/FATabBar";
import type { ReportMacroSummary } from "@/types/reports";
import type { ReportArtifactTabKey, ReportDetailView } from "@/types/reports";

function InlineMetaItem({ label, value }: { label: string; value: string }) {
  return (
    <span className="inline-flex min-w-0 items-center gap-1 text-[length:var(--type-caption)] text-[var(--fg-4)]">
      <span className="shrink-0 text-[var(--fg-5)]">{label}</span>
      <span className="max-w-[11rem] truncate font-semibold text-[var(--fg-2)]">{value}</span>
    </span>
  );
}

function rankingMainlineId(item: ReportMacroSummary["theme_rankings"][number]): string | null {
  return normalizeGoldMainlineId(item.mainline_id ?? item.mainline);
}

function formatScore(value: number | null | undefined): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "-";
  return value <= 1 ? String(Math.round(value * 100)) : String(Math.round(value));
}

function formatOptionalCount(value: unknown): string {
  return typeof value === "number" && Number.isFinite(value) ? String(value) : "未提供";
}

function payloadString(value: unknown): string {
  if (typeof value === "string") return value;
  if (value == null) return "";
  try {
    return JSON.stringify(value);
  } catch {
    return "";
  }
}

function formatAuditStatus(value: unknown): string {
  const status = typeof value === "string" ? value : "";
  if (status === "pass" || status === "accepted") return "通过";
  if (status === "needs_review") return "需复核";
  if (status === "missing_assets") return "缺资产";
  if (status === "untracked") return "未归档";
  return status ? "未解释状态（技术值见详情）" : "未知";
}

function auditTone(value: unknown): "info" | "neutral" | "warn" {
  const status = typeof value === "string" ? value : "";
  if (status === "pass" || status === "accepted" || status === "tracked") return "info";
  if (status === "needs_review" || status === "missing_assets" || status === "untracked") return "warn";
  return "neutral";
}

function ReportDetailCompactTabs({
  tabs,
  activeTab,
  onTabChange,
}: {
  tabs: FATabOption<ReportArtifactTabKey>[];
  activeTab: ReportArtifactTabKey;
  onTabChange: (value: ReportArtifactTabKey) => void;
}) {
  if (tabs.length === 0) return null;
  return (
    <div className="v338-seg v338-reader-tabs" role="tablist" aria-label="报告内容切换">
      {tabs.map((tab) => {
        const active = tab.value === activeTab;
        return (
          <button
            key={tab.value}
            type="button"
            role="tab"
            aria-selected={active}
            aria-pressed={active}
            disabled={tab.disabled}
            onClick={() => onTabChange(tab.value)}
            className={active ? "active" : undefined}
          >
            {tab.label}
          </button>
        );
      })}
    </div>
  );
}

export function ReportGoldMacroOverviewCard({ data, overview, title, reportId }: {
  data: ReportDetailView; overview: ReportMacroSummary; title: string; reportId?: string;
}) {
  const reportType = typeof data.structured_payload?.report_type === "string" ? data.structured_payload.report_type : "";
  const isMarketObservation = data.meta.family === "jin10_market_observation_report" || reportType === "market_observation";
  if (isMarketObservation) return null;
  const topRankings = [...(overview.theme_rankings ?? [])]
    .sort((left, right) => left.rank - right.rank)
    .slice(0, 3);
  const rankingTotal = overview.theme_rankings?.length ?? 0;
  const pendingVerification = (overview.verification_matrix ?? []).filter((item) => {
    const status = String(item.status ?? "").toLowerCase();
    return status === "pending" || status === "missing" || status === "unverified" || status.includes("needed");
  }).length;

  return (
    <section className="v338-reader-side-card" aria-label={title}>
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <span className="shrink-0 text-[length:var(--type-caption)] font-semibold uppercase tracking-[0.12em] text-[var(--warn)]">
          {title}
        </span>
        <FAStatusPill tone={goldNetBiasTone(overview.net_bias)} dot={false} className="text-[length:var(--type-caption)]">
          {formatGoldNetBiasLabel(overview.net_bias)}
        </FAStatusPill>
        <FAStatusPill tone="info" dot={false} className="text-[length:var(--type-caption)]">
          {formatGoldMainlineLabel(overview.dominant_mainline)}
        </FAStatusPill>
        {overview.one_line_conclusion && <p className="min-w-[18rem] flex-1 truncate text-[length:var(--type-caption)] leading-5 text-[var(--fg-3)]">
          {overview.one_line_conclusion}
        </p>}
        <span className="fa-num rounded-[var(--radius-pill)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-2 py-0.5 text-[length:var(--type-caption)] text-[var(--fg-4)]">
          风险 {formatScore(overview.risk_score)}/100
        </span>
        <span className="rounded-[var(--radius-pill)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-2 py-0.5 text-[length:var(--type-caption)] text-[var(--fg-4)]">
          待验证 {pendingVerification}
        </span>
        <span className="fa-num text-[length:var(--type-caption)] text-[var(--fg-5)]">{overview.as_of?.slice(0, 10) || "日期未知"}</span>
        <Link
          to={reportEditionLink("/dashboard/analysis", reportId)}
          className="rounded-[var(--radius-pill)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-2 py-0.5 text-[length:var(--type-caption)] font-semibold text-[var(--fg-3)] hover:border-[var(--border)] hover:text-[var(--fg-1)]"
        >
          {reportId ? "查看本版综合研究" : "打开综合研究"}
        </Link>
      </div>
      {topRankings.length > 0 ? (
        <div className="mt-1.5 flex flex-wrap items-center gap-1.5 border-t border-[var(--border-faint)] pt-1.5">
          <span className="shrink-0 text-[length:var(--type-caption)] text-[var(--fg-5)]">排序</span>
          {topRankings.map((item) => (
            <span
              key={`${rankingMainlineId(item) ?? item.label ?? "mainline"}-${item.rank}`}
              className="inline-flex max-w-[16rem] items-center gap-1 rounded-[var(--radius-pill)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-2 py-0.5 text-[length:var(--type-caption)] text-[var(--fg-4)]"
              title={item.label || formatGoldMainlineLabel(rankingMainlineId(item))}
            >
              <span className="fa-num text-[var(--fg-5)]">#{item.rank}</span>
              <span className="truncate font-semibold text-[var(--fg-2)]">
                {item.label || formatGoldMainlineLabel(rankingMainlineId(item))}
              </span>
              <span className="text-[var(--fg-5)]">{formatGoldNetBiasLabel(item.direction)}</span>
              <span className="fa-num font-semibold text-[var(--fg-2)]">{formatScore(item.score)}</span>
            </span>
          ))}
        </div>
      ) : null}
      {rankingTotal > topRankings.length ? <p className="mt-1 text-[length:var(--type-caption)] text-[var(--fg-5)]">另有 {rankingTotal - topRankings.length} 条主线排序未在摘要展开。</p> : null}
    </section>
  );
}

export function ReportMarketObservationCard({ data }: { data: ReportDetailView }) {
  const reportType = typeof data.structured_payload?.report_type === "string" ? data.structured_payload.report_type : "";
  const isMarketObservation = data.meta.family === "jin10_market_observation_report" || reportType === "market_observation";
  if (!isMarketObservation) return null;

  const contentText = `${data.meta.title ?? ""} ${payloadString(data.structured_payload)}`;
  const hasOddsTable = /市场赔率|赔率表|odds/i.test(contentText);
  const hasVipObservation = /VIP每日市场观察|每日市场观察|market observation/i.test(contentText);
  const originalUrl = data.original_url;

  return (
    <section className="v338-reader-side-card">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5">
        <span className="shrink-0 text-[length:var(--type-caption)] font-semibold uppercase tracking-[0.12em] text-[var(--fg-4)]">
          市场观察
        </span>
        <FAStatusPill tone="info" dot={false} className="text-[length:var(--type-caption)]">
          辅助证据
        </FAStatusPill>
        <FAStatusPill tone="neutral" dot={false} className="text-[length:var(--type-caption)]">
          单源观察
        </FAStatusPill>
        {hasVipObservation ? (
          <span className="rounded-[var(--radius-pill)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-2 py-0.5 text-[length:var(--type-caption)] text-[var(--fg-4)]">
            VIP每日市场观察
          </span>
        ) : null}
        {hasOddsTable ? (
          <span className="rounded-[var(--radius-pill)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-2 py-0.5 text-[length:var(--type-caption)] text-[var(--fg-4)]">
            市场赔率表
          </span>
        ) : null}

        <span className="fa-num rounded-[var(--radius-pill)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-2 py-0.5 text-[length:var(--type-caption)] text-[var(--fg-4)]">
          {data.meta.trade_date ?? "日期未知"}
        </span>
        <span className="min-w-[14rem] flex-1 truncate text-[length:var(--type-caption)] text-[var(--fg-4)]">
          {reportTitleLabel(data.meta.title)}
        </span>
        {originalUrl ? (
          <a
            href={originalUrl}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1 rounded-[var(--radius-pill)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-2 py-0.5 text-[length:var(--type-caption)] font-semibold text-[var(--fg-3)] hover:border-[var(--border)] hover:text-[var(--fg-1)]"
          >
            原文
            <ExternalLink size={10} />
          </a>
        ) : null}
      </div>
    </section>
  );
}

export function ReportGenerationTraceCard({
  data,
  onTabChange,
}: {
  data: ReportDetailView;
  onTabChange: (value: ReportArtifactTabKey) => void;
}) {
  const trace = data.generation_trace;
  if (!trace) return null;
  const assetAudit = trace.asset_audit;
  const qualityAudit = trace.quality_audit;
  const strategyHandoff = trace.strategy_handoff;
  const semanticStatus = qualityAudit?.semantic_review_status;
  const chartIssueCount = qualityAudit?.chart_text_issue_count ?? 0;
  const chartIssues = qualityAudit?.chart_text_issues ?? [];
  const assetCountIssues = assetAudit?.count_issues ?? [];
  const scenarioCount = strategyHandoff?.scenario_paths?.length;
  const implicationCount = strategyHandoff?.trading_implications?.length;

  return (
    <section className="rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--bg-card)] px-3 py-2">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1.5">
        <span className="shrink-0 text-[length:var(--type-caption)] font-semibold uppercase tracking-[0.12em] text-[var(--fg-4)]">
          生成链
        </span>
        <FAStatusPill tone={trace.llm?.model ? "info" : "warn"} dot={false} className="text-[length:var(--type-caption)]">
          文本模型：{modelDisplayLabel(trace.llm?.model)}
        </FAStatusPill>
        <FAStatusPill tone={auditTone(trace.vlm?.status)} dot={false} className="text-[length:var(--type-caption)]">
          视觉模型：{trace.vlm?.model ? modelDisplayLabel(trace.vlm.model) : formatAuditStatus(trace.vlm?.status)}
        </FAStatusPill>
        {trace.vlm?.vision_layout_status ? (
          <FAStatusPill tone={auditTone(trace.vlm.vision_layout_status === "present" ? "pass" : "needs_review")} dot={false} className="text-[length:var(--type-caption)]">
            图文布局：{formatAuditStatus(trace.vlm.vision_layout_status === "present" ? "pass" : "needs_review")}
          </FAStatusPill>
        ) : null}
        {data.source_refs.length > 0 ? (
          <span className="rounded-[var(--radius-pill)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-2 py-0.5 text-[length:var(--type-caption)] text-[var(--fg-4)]">
            引用 {data.source_refs.length}
          </span>
        ) : null}
        <span className="rounded-[var(--radius-pill)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-2 py-0.5 text-[length:var(--type-caption)] text-[var(--fg-4)]">
          原图 {trace.source_counts?.original_images ?? "-"}
        </span>
        <FAStatusPill tone={auditTone(assetAudit?.status)} dot={false} className="text-[length:var(--type-caption)]">
          切图 {formatOptionalCount(assetAudit?.figure_files)}/{formatOptionalCount(assetAudit?.chart_image_refs)}
          {typeof assetAudit?.parser_figures_total === "number" ? ` 解析图形 ${assetAudit.parser_figures_total}` : ""} {formatAuditStatus(assetAudit?.status)}
        </FAStatusPill>
        <FAStatusPill tone={auditTone(semanticStatus)} dot={false} className="text-[length:var(--type-caption)]">
          图文语义 {formatAuditStatus(semanticStatus)}{chartIssueCount ? ` ${chartIssueCount}` : ""}
        </FAStatusPill>
        <span className="min-w-[14rem] flex-1 truncate text-[length:var(--type-caption)] text-[var(--fg-4)]">
          后续策略：{formatOptionalCount(scenarioCount)} 条剧本、{formatOptionalCount(implicationCount)} 条操作含义，可到策略卡核对适用条件。
        </span>
        {(data.deferred_evidence_ids || data.available_tabs.includes("evidence")) ? (
          <button
            type="button"
            onClick={() => onTabChange("evidence")}
            className="rounded-[var(--radius-pill)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-2 py-0.5 text-[length:var(--type-caption)] font-semibold text-[var(--fg-3)] hover:border-[var(--border)] hover:text-[var(--fg-1)]"
          >
            证据包
          </button>
        ) : null}
        <Link
          to="/strategy"
          className="rounded-[var(--radius-pill)] border border-[var(--brand-dim)] bg-[var(--bg-active)] px-2 py-0.5 text-[length:var(--type-caption)] font-semibold text-[var(--brand-hover)]"
        >
          进入策略中心
        </Link>
      </div>
      {trace.vlm?.reason || chartIssues.length > 0 || assetCountIssues.length > 0 ? (
        <div className="mt-1.5 flex flex-wrap items-center gap-1.5 border-t border-[var(--border-faint)] pt-1.5 text-[length:var(--type-caption)] text-[var(--fg-4)]">
          {trace.vlm?.reason ? (
            <span className="rounded-[var(--radius-md)] border border-[var(--warn-border)] bg-[var(--warn-soft)] px-2 py-0.5 font-semibold text-[var(--warn)]">
              {trace.vlm.reason}
            </span>
          ) : null}
          {assetCountIssues.slice(0, 4).map((issue, index) => (
            <span
              key={`${String(issue.code ?? "asset-count")}-${index}`}
              className="inline-flex max-w-[24rem] items-center gap-1 rounded-[var(--radius-md)] border border-[var(--warn-border)] bg-[var(--warn-soft)] px-2 py-0.5 text-[var(--warn)]"
              title={payloadString(issue)}
            >
              <span className="font-semibold">资产数量需复核</span>
            </span>
          ))}
          {chartIssues.slice(0, 4).map((issue) => (
            <span
              key={`${issue.figure_id ?? issue.image_path ?? "chart"}-${issue.text_len ?? 0}`}
              className="inline-flex max-w-[21rem] items-center gap-1 rounded-[var(--radius-md)] border border-[var(--warn-border)] bg-[var(--warn-soft)] px-2 py-0.5 text-[var(--warn)]"
              title={issue.sample ?? undefined}
            >
              <span className="font-semibold">图表文本需复核</span>
              <span className="truncate">{issue.title ?? "标题缺失"}</span>
              <span className="fa-num">{issue.text_len ?? 0}字</span>
            </span>
          ))}
          {chartIssues.length > 4 ? <span>+{chartIssues.length - 4} 项</span> : null}
          {assetCountIssues.length > 4 ? <span>另有 {assetCountIssues.length - 4} 项资产计数问题</span> : null}
        </div>
      ) : null}
    </section>
  );
}

export function ReportDetailHero({
  data,
  metrics,
  onRefresh,
  tabs,
  activeTab,
  onTabChange,
  summaryChips = [],
  returnTo = "/reports",
  isRefreshing = false,
  qualificationPending = false,
}: {
  data: ReportDetailView;
  metrics: Array<{ label: string; value: string }>;
  onRefresh: () => void;
  tabs: FATabOption<ReportArtifactTabKey>[];
  activeTab: ReportArtifactTabKey;
  onTabChange: (value: ReportArtifactTabKey) => void;
  summaryChips?: string[];
  returnTo?: string;
  isRefreshing?: boolean;
  qualificationPending?: boolean;
}) {
  const familyLabel = reportFamilyLabel(data.meta.family);
  const titleLabel = reportTitleLabel(data.meta.title);
  const anchorTradeDate =
    typeof data.structured_payload?.anchor_trade_date === "string" ? data.structured_payload.anchor_trade_date : null;
  const isSupplementalReport =
    data.meta.family === "macro_event_followup_supplement" || String(data.meta.title ?? "").includes("宏观事件跟进补充");
  const originalUrl = data.original_url;
  const qualification = getReportDetailStatus(data);
  const compactOptions = data.meta.family === "cme_options_research_markdown" && data.data_status === "available"
    && data.meta.output_mode === "research" && data.meta.publish_allowed === false
    && !qualificationPending && data.meta.review_status === "not_required";
  const observationOnly =
    data.meta.report_identity?.authority === "observation_only" ||
    data.meta.report_identity?.output_mode === "observe";

  return (
    <header className="v338-reader-masthead">
      <div className="v338-reader-kicker">
        <Link to={returnTo} className="v338-text-link">← 返回报告中心</Link>
        {!compactOptions && familyLabel !== "-" ? <span className="v338-reader-chip">{familyLabel}</span> : null}
        {!compactOptions && metrics.map((metric) => (
          <InlineMetaItem key={metric.label} label={metric.label} value={metric.value} />
        ))}
        {anchorTradeDate ? <span className="v338-reader-chip">锚定 {anchorTradeDate}</span> : null}
        {isSupplementalReport ? <span className="v338-reader-chip v338-reader-chip-warn">补充分析</span> : null}
        {!compactOptions && <FAStatusPill tone={statusTone(data.data_status)} className="text-[length:var(--type-caption)]">
          {getDataStatusLabel(data.data_status)}
        </FAStatusPill>}
        {(qualificationPending || !data.meta.qualification) ? <FAStatusPill tone="neutral" className="text-[length:var(--type-caption)]">
          {compactOptions ? "仅供研究" : qualificationPending ? "资格待重新核验" : qualification.label}
        </FAStatusPill> : null}
        {!compactOptions && !qualificationPending && data.meta.review_status ? (
          <FAStatusPill tone="info" className="text-[length:var(--type-caption)]">
            复核：{reviewStatusLabel(data.meta.review_status)}
          </FAStatusPill>
        ) : null}
        {observationOnly ? (
          <FAStatusPill tone="warn" className="text-[length:var(--type-caption)]">
            研究观察
          </FAStatusPill>
        ) : null}
      </div>
      <div className="v338-reader-title-row">
        <h1 className="v338-reader-title">{titleLabel}</h1>
        <div className="v338-reader-actions">
          <ReportEvidenceDialog key={data.report_id} data={data} retained={qualificationPending} />
          {originalUrl ? (
            <a href={originalUrl} target="_blank" rel="noreferrer" className="v338-reader-tool" title="打开原始链接">
              原文
              <ExternalLink size={12} />
            </a>
          ) : null}
          <button type="button" onClick={onRefresh} disabled={isRefreshing} className="v338-reader-tool">
            {isRefreshing ? "读取中" : "刷新"}
          </button>
        </div>
      </div>
      {qualificationPending ? <p className="v338-reader-dek">正在重新核对，先显示上次读到的正文。</p> : null}
      {!qualificationPending && data.meta.qualification ? <RunQualificationSummary qualification={data.meta.qualification} /> : null}
      <div className="v338-reader-masthead-foot">
        <ReportDetailCompactTabs tabs={tabs} activeTab={activeTab} onTabChange={onTabChange} />
        {summaryChips.length > 0 ? (
          <div className="v338-reader-chips">
            {summaryChips.map((chip) => (
              <span key={chip} className="v338-reader-chip">{chip}</span>
            ))}
          </div>
        ) : null}
      </div>
    </header>
  );
}
