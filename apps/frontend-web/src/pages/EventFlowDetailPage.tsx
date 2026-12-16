import { EvidenceRecordActions } from "@/components/shared/EvidenceRecordActions";
import { readerValue } from "@/lib/readerLabels";
import { ResearchDetails } from "@/components/shared/ResearchDetails";
import { ResearchPageTabs } from '@/components/shared/ResearchPageTabs';
import { readableWarning } from "@/lib/researchReading";
import { useMemo, useState } from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { Activity, ArrowRight, ExternalLink, FileText, Loader2, RefreshCw, ShieldAlert } from "lucide-react";
import { ApiError } from "@/adapters/apiClient";
import { eventTableRow, normalizeEventPricing, reviewEventFlowEvent } from "@/adapters/eventFlow";
import { eventEditionFromSearch, eventEditionIssue, withEventEdition } from "@/adapters/eventFlowEdition";
import { FACard } from "@/components/shared/FACard";
import { FAEmptyState } from "@/components/shared/FAEmptyState";
import { FASourceTraceBadge } from "@/components/shared/FASourceTraceBadge";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { EventFlowSourceRefsCard } from "@/components/event-flow/EventFlowSourceRefsCard";
import { ImpactAssets } from "@/components/event-flow/ImpactAssets";
import { RiskRadar } from "@/components/event-flow/RiskRadar";
import { formatAssetToken, formatEventWindow, formatEventFlowHeadlineSummary, formatEventFlowSourceLabel, translateEventFlowValue } from "@/components/event-flow/eventFlowFormat";
import { useEventFlow } from "@/hooks/useEventFlow";
import { useEventFlowEventEvidence } from "@/hooks/useEventFlowEventEvidence";
import { useReports } from "@/hooks/useReports";
import { ReportsReadStatus } from "@/components/reports/ReportsReadStatus";
import { formatDateTime } from "@/lib/date";
import { goldSourceLabel, researchTime } from "@/components/gold-workspace/goldPresentation";
import { priceText } from "@/components/market-monitor/format";
import { EventEvidenceCounts } from "@/components/event-flow/EventEvidenceCounts";
import { dedupeSourceRefs, normalizeSourceRefs } from "@/lib/sourceRefs";
import { CATEGORY_MAP, getReportDetailId } from "@/components/reports/reportListMeta";
import { findRelatedBriefs } from "@/components/event-flow/eventFlowMatching";
import { normalizeEventDateCandidates } from "@/components/event-flow/eventFlowDate";
import type {
  EventFlowEvidenceIdentity,
  EventFlowImpactReadModel,
  EventFlowMarketReactionReadModel,
  Jin10ArticleBrief,
  Jin10ArticleBriefBundle,
  EventFlowTimelineItem,
} from "@/types/event-flow";
import type { ReportIndexItem } from "@/types/reports";
import {
  eventEvidenceIdentityLabel,
  extractObservedEventWindowRows,
  formatObservedEventWindowValue,
  hasEventWindowEvidence,
  type EventEvidenceWindowRow,
  resolveEventPricingStatus,
} from "@/components/event-flow/eventEvidenceFormat";

function toTone(pricing: string | null | undefined): "up" | "warn" | "down" | "dim" {
  if (pricing === "已定价") return "up";
  if (pricing === "部分定价") return "warn";
  if (pricing === "未定价") return "down";
  return "dim";
}

function importanceLabel(value: string | null | undefined): string {
  return value || "低";
}

function riskTone(riskLevel: string | null | undefined): "up" | "warn" | "down" | "dim" {
  if (riskLevel === "high") return "down";
  if (riskLevel === "medium") return "warn";
  if (riskLevel === "low") return "up";
  return "dim";
}

function findRelatedReports(
  event: EventFlowTimelineItem | null,
  reports: ReportIndexItem[],
  fallbackDates: readonly string[] = [],
): ReportIndexItem[] {
  if (!event) return [];
  const dateCandidates = new Set(normalizeEventDateCandidates(event, fallbackDates));
  const assetText = `${event.assets ?? ""} ${event.original_title ?? event.title} ${event.desc}`.toLowerCase();
  const prefersGold = assetText.includes("xau") || assetText.includes("gold") || assetText.includes("黄金");

  const scored = reports
    .filter((report) => report.available && !report.type.includes("jin10"))
    .map((report) => {
      let score = 0;
      if (dateCandidates.has(report.trade_date)) score += 4;
      if (report.type === "options_report" && prefersGold) score += 2;
      return { report, score };
    })
    .filter((item) => item.score > 0)
    .sort((a, b) => {
      if (b.score !== a.score) return b.score - a.score;
      return b.report.trade_date.localeCompare(a.report.trade_date);
    });

  return scored.slice(0, 4).map((item) => item.report);
}

function normalizeFeishuMonitorDate(value: string | null | undefined): string | null {
  if (!value) return null;
  const trimmed = value.trim();
  const ymd = trimmed.match(/^(\d{4}-\d{2}-\d{2})/);
  if (ymd) return ymd[1];
  const compact = trimmed.match(/^(\d{4})(\d{2})(\d{2})$/);
  if (compact) return `${compact[1]}-${compact[2]}-${compact[3]}`;
  return null;
}

function resolveFeishuMonitorDate(bundle: Jin10ArticleBriefBundle | null | undefined): string | null {
  return normalizeFeishuMonitorDate(bundle?.date);
}

function EventRelatedBriefsCard({
  briefs,
  feishuMonitorDate,
}: {
  briefs: Jin10ArticleBrief[];
  feishuMonitorDate: string | null;
}) {
  if (briefs.length === 0) {
    return (
      <FACard
        title="关联快讯"
        eyebrow="快讯关联"
        accent="warn"
        action={
          feishuMonitorDate ? (
            <Link
              to={`/feishu-monitor?date=${encodeURIComponent(feishuMonitorDate)}`}
              className="inline-flex items-center gap-1.5 rounded-[var(--radius-md)] border border-[var(--border)] px-3 py-1.5 text-[11px] font-semibold text-[var(--fg-3)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--fg-2)]"
            >
              <span>回到当天飞书监控</span>
              <ExternalLink size={12} />
            </Link>
          ) : null
        }
      >
        <FAEmptyState
          title="当前事件暂无可匹配的快讯摘要"
          description="尚未确认此事件与研究报告的对应关系；报告仅供进一步查阅。"
        />
      </FACard>
    );
  }

  return (
    <FACard
      title="关联快讯"
      eyebrow="快讯关联"
      accent="warn"
      action={
        feishuMonitorDate ? (
          <Link
            to={`/feishu-monitor?date=${encodeURIComponent(feishuMonitorDate)}`}
            className="inline-flex items-center gap-1.5 rounded-[var(--radius-md)] border border-[var(--border)] px-3 py-1.5 text-[11px] font-semibold text-[var(--fg-3)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--fg-2)]"
          >
            <span>回到当天飞书监控</span>
            <ExternalLink size={12} />
          </Link>
        ) : null
      }
      bodyClassName="space-y-2"
    >
      <div className="divide-y divide-[var(--border-faint)]">
        {briefs.map((brief) => {
          const headline = formatEventFlowHeadlineSummary(brief.headline, 44);
          return (
            <article key={brief.brief_id} className="py-3 first:pt-0 last:pb-0">
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0 space-y-1">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <FAStatusPill tone="warn">{brief.display_bucket}</FAStatusPill>
                    <FAStatusPill tone={brief.access_status === "readable" ? "up" : "warn"}>{translateEventFlowValue(brief.access_status)}</FAStatusPill>
                  </div>
                  <div className="space-y-0.5">
                    <div className="text-[12px] font-semibold leading-5 text-[var(--fg-1)]">{headline.lead}</div>
                    {headline.subline ? (
                      <div className="text-[10px] leading-4 text-[var(--fg-4)]">{headline.subline}</div>
                    ) : null}
                  </div>
                </div>
                {brief.source_url ? (
                  <a
                    href={brief.final_url ?? brief.source_url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-[var(--radius-sm)] border border-[var(--border)] text-[var(--fg-4)] transition-colors hover:border-[var(--border-strong)] hover:text-[var(--fg-2)]"
                    title="打开来源链接"
                  >
                    <ExternalLink size={13} />
                  </a>
                ) : null}
              </div>
              {brief.analysis_summary ? (
                <div className="mt-2 text-[11px] leading-5 text-[var(--fg-2)]">{brief.analysis_summary}</div>
              ) : null}
              {brief.key_points.length > 0 ? (
                <ul className="mt-2 grid gap-1 text-[11px] leading-5 text-[var(--fg-3)]">
                  {brief.key_points.slice(0, 2).map((point) => (
                    <li key={`${brief.brief_id}-${point}`} className="flex gap-2">
                      <span className="mt-2 h-1 w-1 shrink-0 rounded-full bg-[var(--fg-5)]" />
                      <span>{point}</span>
                    </li>
                  ))}
                </ul>
              ) : null}
              {brief.detail_artifacts && Object.keys(brief.detail_artifacts).length > 0 ? (
                <div className="mt-2 grid gap-1 text-[10px] text-[var(--fg-4)]">
                  <div className="text-[10px] font-semibold text-[var(--fg-5)]">关联工件</div>
                  {Object.entries(brief.detail_artifacts)
                    .slice(0, 6)
                    .map(([key, value]) => {
                      const display = formatArtifactValue(value);
                      if (!display) return null;
                      return (
                        <div key={`${brief.brief_id}-${key}`} className="grid gap-1 sm:grid-cols-[120px_minmax(0,1fr)]">
                          <span className="text-[var(--fg-5)]">{key}</span>
                          <span className="break-all font-mono text-[var(--fg-3)]">{display}</span>
                        </div>
                      );
                    })}
                </div>
              ) : null}
            </article>
          );
        })}
      </div>
    </FACard>
  );
}

function prioritizeSelectedBrief(briefs: Jin10ArticleBrief[], briefId: string | null): Jin10ArticleBrief[] {
  if (!briefId) return briefs;
  const selected = briefs.find((brief) => brief.brief_id === briefId);
  if (!selected) return briefs;
  return [selected, ...briefs.filter((brief) => brief.brief_id !== briefId)];
}

function includeSelectedBrief(briefs: Jin10ArticleBrief[], allBriefs: Jin10ArticleBrief[] | undefined, briefId: string | null): Jin10ArticleBrief[] {
  if (!briefId) return briefs;
  const selected = allBriefs?.find((brief) => brief.brief_id === briefId);
  if (!selected) return briefs;
  return prioritizeSelectedBrief([selected, ...briefs.filter((brief) => brief.brief_id !== briefId)], briefId);
}

function eventFromBrief(brief: Jin10ArticleBrief): EventFlowTimelineItem {
  return {
    id: `brief_${brief.brief_id}`,
    time: brief.created_at ?? "",
    date: brief.created_at?.slice(0, 10) ?? "",
    title: brief.headline,
    desc: brief.analysis_summary || brief.original_excerpt,
    type: "市场事件",
    importance: brief.display_bucket.includes("快讯") ? "中" : "低",
    status: "发展中",
    impact: "未评估",
    source: "金十快讯摘要",
    assets: brief.asset_tags.join(", "),
    period: "短期",
    pricing: "未核验",
    verification_status: brief.access_status === "readable" ? "single_source" : "needs_verification",
    risk_level: "unknown",
    event_kind: brief.display_bucket,
    raw_event_type: brief.article_class,
    source_refs: normalizeSourceRefs(brief.source_refs),
  };
}

function formatArtifactValue(value: unknown): string {
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  if (value && typeof value === "object") return "暂无可提取的研究说明";
  return "";
}

function asDetailRecord(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  return value as Record<string, unknown>;
}

function displayObservedCount(value: unknown): string {
  return typeof value === "number" && Number.isFinite(value) ? String(value) : "—";
}

export function EventRelatedReportsCard({
  reports,
  isLoading,
  error,
  indexHasLoaded,
  indexReadAt,
  onRetry,
  onOpen,
}: {
  reports: ReportIndexItem[];
  isLoading: boolean;
  error: Error | null;
  indexHasLoaded: boolean;
  indexReadAt: string | null;
  onRetry: () => void;
  onOpen: (report: ReportIndexItem) => void;
}) {
  return (
    <FACard
      title={
        <div className="flex items-center gap-2">
          <FileText size={12} className="text-[var(--brand-hover)]" />
          <span>同日候选报告 · 关联未核验</span>
        </div>
      }
      eyebrow="候选报告"
      accent="brand"
    >
      <ReportsReadStatus kind="index" loading={isLoading} error={error} hasLoaded={indexHasLoaded} readAt={indexReadAt} />
      {error ? <button type="button" className="fa-workspace-toolbar-button" onClick={onRetry}>重试报告索引</button> : null}
      {isLoading && !indexHasLoaded ? (
        <div className="space-y-2">
          {Array.from({ length: 3 }).map((_, index) => (
            <div key={index} className="h-16 animate-pulse rounded-[var(--radius-md)] bg-[var(--bg-card-inner)]" />
          ))}
        </div>
      ) : error && !indexHasLoaded ? (
        <FAEmptyState title="报告索引加载失败" description={error.message} />
      ) : reports.length === 0 ? (
        <FAEmptyState
          title="暂无同日候选报告"
          description="当前仅按事件日期与黄金主题筛选候选，没有命中可跳转的报告；日期和主题筛选不构成事件依据。"
        />
      ) : (
        <div className="space-y-2">
          <div className="rounded-[var(--radius-sm)] border border-[var(--warn-border)] bg-[var(--warn-soft)] px-2.5 py-2 text-[length:var(--type-caption)] leading-5 text-[var(--fg-3)]">
            以下仅是按事件日期与黄金主题筛选出的候选报告；关联关系尚未核验，不能作为事件事实或因果依据。
          </div>
          <div className="divide-y divide-[var(--border-faint)]">
          {reports.map((report) => {
            const meta = CATEGORY_MAP[report.type] ?? { label: translateEventFlowValue(report.type), color: "#64748b" };
            const detailId = getReportDetailId(report);
            return (
              <button
                key={[report.type, report.trade_date, report.run_id].join("|")}
                type="button"
                onClick={() => detailId && onOpen(report)}
                disabled={!detailId}
                className="w-full py-3 text-left transition-colors disabled:cursor-default disabled:opacity-60"
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="flex flex-wrap items-center gap-1.5">
                      <FAStatusPill tone="info">{meta.label}</FAStatusPill>
                      <FAStatusPill tone="dim">{report.trade_date}</FAStatusPill>
                      <FAStatusPill tone="warn">关联未核验</FAStatusPill>
                    </div>
                    <div className="mt-1 text-[12px] font-semibold text-[var(--fg-2)]">同日候选 · {meta.label} · {report.trade_date}</div>
                    <div className="mt-1 text-[10px] text-[var(--fg-4)]">报告日期 {report.trade_date}</div>
                  </div>
                  {detailId ? <ArrowRight size={14} className="mt-1 shrink-0 text-[var(--fg-5)]" /> : null}
                </div>
              </button>
            );
          })}
          </div>
        </div>
      )}
    </FACard>
  );
}

function EventImpactReadModelCard({
  impact,
  error,
  isLoading,
  identity,
}: {
  impact: EventFlowImpactReadModel | null;
  error: Error | null;
  isLoading: boolean;
  identity: EventFlowEvidenceIdentity;
}) {
  const rows = impact
    ? [
        ["影响路径", impact.impact_path],
        ["黄金", impact.gold_impact],
        ["白银", impact.silver_impact],
        ["美元", impact.dollar_impact],
        ["收益率", impact.yield_impact],
        ["原油", impact.oil_impact],
      ].filter((item): item is [string, string] => Boolean(item[1]))
    : [];

  return (
    <FACard title="已有影响分析" accent="none" className="research-event-evidence" bodyClassName="space-y-3">
      {isLoading ? (
        <div className="rounded-[var(--radius-sm)] bg-[var(--bg-card-inner)] p-3 text-[length:var(--type-caption)] text-[var(--fg-3)]">正在读取事件影响分析。</div>
      ) : error ? (
        <FAEmptyState title="影响分析读取失败" description={error.message} className="py-4" />
      ) : !impact || impact.status === "unavailable" || impact.status === "error" || rows.length === 0 ? (
        <>
          {impact ? (
            <div className="rounded-[var(--radius-sm)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-2.5 py-2 text-[length:var(--type-caption)] text-[var(--fg-4)]">
              更新时间：{formatDateTime(impact.updated_at)} · {eventEvidenceIdentityLabel(identity)}
            </div>
          ) : null}
          <FAEmptyState title="暂无已有影响分析" description="当前事实尚无对应影响分析，无法仅根据标题或事件分类确认因果关系。" className="py-4" />
        </>
      ) : (
        <>
          <div className="rounded-[var(--radius-sm)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-2.5 py-2 text-[length:var(--type-caption)] text-[var(--fg-4)]">
            更新时间：{formatDateTime(impact.updated_at)}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <FAStatusPill tone={impact.status === "available" ? "up" : "warn"}>{translateEventFlowValue(impact.status)}</FAStatusPill>
            <FAStatusPill tone={identity === "verified" ? "up" : "warn"}>{eventEvidenceIdentityLabel(identity)}</FAStatusPill>
            {impact.verification_status ? <FAStatusPill tone="info">{translateEventFlowValue(impact.verification_status)}</FAStatusPill> : null}
            {identity === "verified" && impact.pricing_status ? <FAStatusPill tone="dim">简报定价 {normalizeEventPricing(impact.pricing_status)}</FAStatusPill> : identity !== "verified" ? <FAStatusPill tone="dim">未核验</FAStatusPill> : null}
          </div>
          <div className="research-event-impact-rows">
            {rows.map(([label, value]) => (
              <div key={label} className="rounded-[var(--radius-sm)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-2.5 py-2">
                <div className="fa-label font-semibold text-[var(--fg-5)]">{label}</div>
                <div className="mt-1 break-words leading-5">{translateEventFlowValue(value)}</div>
              </div>
            ))}
          </div>
          <EvidenceRecordActions record={impact} label="本事件的已保存影响分析" />
          <div className="text-[length:var(--type-caption)] text-[var(--fg-5)]">此处展示已保存的分析结果；行情是否确认该影响，请查看对应事件窗口。</div>
        </>
      )}
    </FACard>
  );
}

function MarketValidationCard({
  windowRows,
  pricingStatus,
  marketReaction,
  marketReactionError,
  isLoading,
  identity,
}: {
  windowRows: EventEvidenceWindowRow[];
  pricingStatus: string;
  marketReaction: EventFlowMarketReactionReadModel | null;
  marketReactionError: Error | null;
  isLoading: boolean;
  identity: EventFlowEvidenceIdentity;
}) {
  const validation = asDetailRecord(marketReaction?.market_validation);
  const snapshot = asDetailRecord(marketReaction?.market_snapshot ?? validation.market_snapshot);
  const confirmation = asDetailRecord(validation.confirmation_summary);
  const observedAssets = Array.isArray(snapshot.observed_assets) ? snapshot.observed_assets.map(formatAssetToken) : [];
  const missingAssets = Array.isArray(snapshot.missing_assets) ? snapshot.missing_assets.map(formatAssetToken) : [];
  const reactionStatus = marketReaction?.status;
  const hasObservedWindows = hasEventWindowEvidence(reactionStatus, windowRows.length > 0) && identity === "verified";
  const warningList = marketReaction?.warnings ?? [];

  return (
    <FACard
      title={
        <div className="flex items-center gap-2">
          <ShieldAlert size={12} className="text-[var(--warn)]" />
          <span>市场验证</span>
        </div>
      }
      className="research-event-evidence"
      accent="none"
      bodyClassName="space-y-3"
    >
      {marketReaction ? (
        <div className="rounded-[var(--radius-sm)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-2.5 py-2 text-[length:var(--type-caption)] text-[var(--fg-4)]">
          更新时间：{formatDateTime(marketReaction.updated_at)} · {eventEvidenceIdentityLabel(identity)}
        </div>
      ) : null}
      {isLoading ? (
        <div className="rounded-[var(--radius-md)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] p-3 text-[length:var(--type-caption)] text-[var(--fg-3)]">
          正在读取本事件的行情窗口…
        </div>
      ) : marketReactionError ? (
        <FAEmptyState title="行情验证读取失败" description={marketReactionError.message} className="py-4" />
      ) : !hasObservedWindows ? (
        <FAEmptyState title="行情验证不可用" description="没有与本事件匹配的可用行情窗口，定价仍待核验。" className="py-4" />
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2">
            <FAStatusPill tone="info">已有窗口样本</FAStatusPill>
            <FAStatusPill tone={pricingStatus === "已定价" ? "up" : pricingStatus === "部分定价" ? "warn" : "dim"}>{pricingStatus}</FAStatusPill>
            {reactionStatus ? <FAStatusPill tone={reactionStatus === "available" ? "up" : "warn"}>{translateEventFlowValue(reactionStatus)}</FAStatusPill> : null}
          </div>
          <div className="research-event-counts">
            {[
              { label: "确认", value: displayObservedCount(confirmation.confirmed_count) },
              { label: "背离", value: displayObservedCount(confirmation.contradicted_count) },
              { label: "观测", value: displayObservedCount(confirmation.observed_count) },
            ].map((item) => (
              <div key={item.label} className="rounded-[var(--radius-md)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] p-2">
                <div className="fa-label font-semibold text-[var(--fg-4)]">{item.label}</div>
                <div className="mt-1 font-mono text-[13px] font-semibold text-[var(--fg-1)]">{item.value}</div>
              </div>
            ))}
          </div>
          <div className="grid gap-2 text-[length:var(--type-body-sm)] text-[var(--fg-3)]">
            <div>主窗口：{formatEventWindow(String(snapshot.primary_window ?? "未返回"))}</div>
            <div>已观测资产：{observedAssets.length > 0 ? observedAssets.join(" / ") : "暂无"}</div>
            <div>缺失资产：{missingAssets.length > 0 ? missingAssets.join(" / ") : "暂无"}</div>
          </div>
          {warningList.length > 0 ? (
            <div className="rounded-[var(--radius-sm)] border border-[var(--warn-border)] bg-[var(--warn-soft)] px-2.5 py-2 text-[length:var(--type-caption)] leading-5 text-[var(--fg-2)]">
              <div className="mb-1 font-semibold text-[var(--warn)]">验证限制</div>
              {warningList.map((warning) => <div key={warning}>· {readableWarning(warning)}</div>)}
            </div>
          ) : null}
          <div className="space-y-1.5">
            {windowRows.map((row) => (
              <div
                key={`${row.window}-${row.asset}`}
                className="grid grid-cols-[52px_72px_minmax(0,1fr)] gap-2 rounded-[var(--radius-sm)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-2 py-1.5 text-[length:var(--type-caption)] text-[var(--fg-3)]"
              >
                <span className="font-mono text-[var(--fg-5)]">{formatEventWindow(row.window)}</span>
                <span className="font-semibold text-[var(--fg-2)]">{formatAssetToken(row.asset)}</span>
                <span className="fa-num">
                  {row.asset === "XAUUSD" && row.baselineClose != null && row.afterClose != null
                    ? `${priceText(row.baselineClose)} → ${priceText(row.afterClose)} 美元/盎司 · `
                    : row.direction !== "unknown" && `${translateEventFlowValue(row.direction)} · `}
                  {formatObservedEventWindowValue(row)}
                </span>
                {(row.start || row.end || row.sources.length > 0) && (
                  <span className="fa-muted-text col-span-full break-words">
                    {row.sources.map(goldSourceLabel).join(" / ")} {researchTime(row.start)} 至 {researchTime(row.end)}
                  </span>
                )}
              </div>
            ))}
          </div>
        </>
      )}
      {marketReaction && identity === "verified" && (
        <ResearchDetails label="查看本事件行情记录">
          <EvidenceRecordActions record={marketReaction} label="本事件的行情核验记录" />
        </ResearchDetails>
      )}
    </FACard>
  );
}

export function EventFlowDetailPage() {
  const { eventId } = useParams<{ eventId: string }>();
  const location = useLocation();
  const [searchParams, setSearchParams] = useSearchParams();
  const edition = eventEditionFromSearch(searchParams);
  const returnToGold = location.state?.eventReturnTo === "/gold-mainlines";
  const returnTo = returnToGold ? "/gold-mainlines" : withEventEdition(
    `/event-flow${location.state?.eventReturnSearch ? `?${location.state.eventReturnSearch}` : ''}`, edition,
  );
  const returnLabel = returnToGold ? "返回黄金主线" : "返回事件流";
  const detailSections = [{ key: 'impact', label: '影响与验证' }, { key: 'facts', label: '事实与出处' }, { key: 'reports', label: '关联报告与资料' }];
  const detailSection = detailSections.some(item => item.key === searchParams.get('section')) ? searchParams.get('section')! : 'impact';
  const navigate = useNavigate();
  const { data, isLoading, error, refetch } = useEventFlow(true, edition);
  const [reviewPending, setReviewPending] = useState(false);
  const [reviewReceipt, setReviewReceipt] = useState<{ runId: string | null; reviewId: string | null; status: string } | null>(null);
  const [reviewError, setReviewError] = useState<string | null>(null);
  const routeEventId = eventId ? decodeURIComponent(eventId) : "";
  const evidenceEventId = routeEventId && !routeEventId.startsWith("brief_") ? routeEventId : null;
  const eventEvidence = useEventFlowEventEvidence(evidenceEventId, edition);
  const selectedBriefId = searchParams.get("briefId") ?? (routeEventId.startsWith("brief_") ? routeEventId.slice("brief_".length) : null);
  const allBriefs = data?.article_briefs?.briefs;
  const selectedBrief = selectedBriefId ? allBriefs?.find((brief) => brief.brief_id === selectedBriefId) ?? null : null;
  const activeEvent =
    data?.timeline.find((item) => item.id === routeEventId) ??
    (routeEventId.startsWith("brief_") && selectedBrief ? eventFromBrief(selectedBrief) : null);
  const { indexItems, indexLoading, indexError, indexHasLoaded, indexReadAt, refetch: refetchReports } = useReports({
    enabled: detailSection === "reports" && Boolean(activeEvent), includeDates: false,
  });

  const relatedBriefs = useMemo(() => {
    const matched = findRelatedBriefs(activeEvent ?? null, data?.article_briefs?.briefs);
    return includeSelectedBrief(matched, data?.article_briefs?.briefs, selectedBriefId);
  }, [activeEvent, data?.article_briefs?.briefs, selectedBriefId]);
  const feishuMonitorDate = useMemo(() => resolveFeishuMonitorDate(data?.article_briefs), [data?.article_briefs]);

  const relatedRows = activeEvent ? [eventTableRow(activeEvent)] : [];
  const eventRefs = activeEvent?.source_refs ?? [];
  const briefRefs = useMemo(
    () => dedupeSourceRefs(relatedBriefs.flatMap((brief) => normalizeSourceRefs(brief.source_refs))),
    [relatedBriefs],
  );
  const pageRefs = data?.source_refs ?? [];
  const relatedReports = useMemo(
    () => {
      if (!activeEvent) return [];
      const fallbackDates = [
        data?.article_briefs?.date,
        ...(data?.source_refs ?? []).flatMap((ref) => [ref.trade_date, ref.dataDate, ref.asOf, ref.generated_at]),
      ].filter((value): value is string => Boolean(value));
      return findRelatedReports(activeEvent, indexItems, fallbackDates);
    },
    [activeEvent, data?.article_briefs?.date, data?.source_refs, indexItems],
  );

  if (isLoading && !data) {
    return (
      <div className="finance-page-shell">
        <div className="fa-card h-28 animate-pulse" />
        <div className="grid gap-3 lg:grid-cols-2 2xl:grid-cols-4">
          {Array.from({ length: 4 }).map((_, index) => (
            <div key={index} className="fa-card h-20 animate-pulse" />
          ))}
        </div>
        <div className="fa-card h-[420px] animate-pulse" />
      </div>
    );
  }

  if (error || !data || !activeEvent) {
    const issue = eventEditionIssue(error);
    return (
      <div className="finance-page-shell">
        <FACard title="事件详情不可用" eyebrow="事件详情" accent="down">
          <FAEmptyState
            title={error ? "事件读取失败" : "未找到对应事件"}
            description={issue ?? error?.message ?? "当前链接没有命中可展示事件，请返回事件流重新选择。"}
            action={
              <div className="flex gap-2">
                {!issue && <button
                  type="button"
                  onClick={refetch}
                  className="rounded-[var(--radius-md)] border border-[var(--border)] px-3 py-1.5 text-[11px] font-semibold text-[var(--fg-2)]"
                >
                  重试
                </button>}
                <Link
                  to={returnTo}
                  className="rounded-[var(--radius-md)] border border-[var(--border)] px-3 py-1.5 text-[11px] font-semibold text-[var(--fg-3)]"
                >
                  {returnLabel}
                </Link>
              </div>
            }
          />
        </FACard>
      </div>
    );
  }

  // A dedicated reaction can fail independently. Never substitute a different
  // observation from the overview, even when its event title matches.
  const windowRows = extractObservedEventWindowRows(eventEvidence.marketReaction?.market_validation);
  const pricing = resolveEventPricingStatus({
    status: eventEvidence.marketReaction?.status,
    rawPricingStatus: eventEvidence.marketReaction?.pricing_status,
    hasObservedWindows: windowRows.length > 0,
    identity: eventEvidence.marketReactionIdentity,
  });
  const headerMetrics = [
    { label: "类型", value: translateEventFlowValue(activeEvent.raw_event_type ?? activeEvent.type) },
    { label: "重要性", value: translateEventFlowValue(importanceLabel(activeEvent.importance)) },
    { label: "状态", value: translateEventFlowValue(activeEvent.status) },
    { label: "定价核验", value: pricing },
    { label: "来源验证", value: translateEventFlowValue(activeEvent.verification_status ?? "needs_verification") },
    { label: "资产", value: activeEvent.assets ?? "—" },
  ];
  const pageSource = formatEventFlowSourceLabel(data.source, 18).text;
  const eventSource = formatEventFlowSourceLabel(activeEvent.source ?? "—", 18).text;

  function refreshEventDetail() {
    refetch();
    eventEvidence.refetch();
    refetchReports();
  }

  async function requestReview() {
    if (!activeEvent) return;
    setReviewPending(true);
    setReviewError(null);
    try {
      const response = await reviewEventFlowEvent(activeEvent.id, {
        reason: `event ${activeEvent.id} requested manual review`,
      });
      setReviewReceipt({
        runId: response.run_id,
        reviewId: response.review_id,
        status: response.status,
      });
    } catch (cause) {
      if (cause instanceof ApiError) {
        setReviewError(cause.responseBody ?? cause.message);
      } else if (cause instanceof Error) {
        setReviewError(cause.message);
      } else {
        setReviewError("登记复核请求失败");
      }
    } finally {
      setReviewPending(false);
    }
  }

  return (
    <div className="finance-page-shell research-event-detail">
      <div className="flex min-h-full flex-col gap-4 overflow-visible">
        <FACard
          title="主线详情"
          eyebrow="事件流"
          accent="brand"
          className="research-event-header shrink-0"
          action={
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                onClick={refreshEventDetail}
                className="inline-flex items-center gap-1.5 rounded-[var(--radius-md)] border border-[var(--border)] bg-[var(--bg-card-inner)] px-3 py-1.5 text-[11px] font-semibold text-[var(--fg-2)]"
              >
                <RefreshCw size={12} />
                刷新
              </button>
              <button
                type="button"
                onClick={() => void requestReview()}
                disabled={reviewPending}
                className="inline-flex items-center gap-1.5 rounded-[var(--radius-md)] border border-[var(--warn-border)] bg-[var(--warn-soft)] px-3 py-1.5 text-[11px] font-semibold text-[var(--warn)] disabled:cursor-not-allowed disabled:opacity-60"
              >
                {reviewPending ? <Loader2 size={12} className="animate-spin" /> : <ShieldAlert size={12} />}
                登记复核
              </button>
            </div>
          }
          bodyClassName="space-y-3"
        >
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0 flex-1 space-y-2">
              <div className="flex flex-wrap items-center gap-2">
                <Link to={returnTo} className="text-[11px] font-semibold text-[var(--brand-hover)] hover:text-[var(--brand)]">
                  {returnLabel}
                </Link>
                <FAStatusPill tone={toTone(pricing)}>行情 {pricing}</FAStatusPill>
                <FAStatusPill tone={riskTone(activeEvent.risk_level)}>{translateEventFlowValue(activeEvent.risk_level ?? "unknown")}</FAStatusPill>
              </div>
              <h1 className="research-event-title break-words">{activeEvent.title}</h1>
              {activeEvent.desc && activeEvent.desc !== activeEvent.title &&
                <p className="fa-body-text break-words">{readerValue(activeEvent.desc, "正文说明待译")}</p>}
              {activeEvent.original_title && <ResearchDetails label="查看原文标题">
                <p className="fa-body-text break-words">{activeEvent.original_title}</p>
              </ResearchDetails>}
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2 text-[10px] leading-5 text-[var(--fg-4)]">
            <span>事件时间 {activeEvent.date ? [activeEvent.date, activeEvent.time].join(" ") : researchTime(activeEvent.time)}</span>
            <span>批次更新 {researchTime(data.updated_at)}</span>
            <EventEvidenceCounts event={activeEvent} />
            <span>批次来源 {pageSource}</span>
            <span>事件来源 {eventSource}</span>
            {activeEvent.assets ? <FASourceTraceBadge source={activeEvent.assets} status="asset" tone="neutral" /> : null}
          </div>

          <EvidenceRecordActions record={activeEvent} label="事件事实与引用" url={activeEvent.source_refs?.find((ref) => ref.source_url)?.source_url} />
          <div className="research-event-metadata">
            {headerMetrics.map((item) => (
              <div
                key={item.label}
                className="rounded-[var(--radius-sm)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-2.5 py-2"
              >
                <div className="text-[9px] font-semibold text-[var(--fg-5)]">{item.label}</div>
                <div className="mt-1 text-[11px] font-semibold leading-5 text-[var(--fg-2)]">{item.value}</div>
              </div>
            ))}
          </div>

          {reviewReceipt ? (
            <div className="rounded-[var(--radius-sm)] border border-[var(--warn-border)] bg-[var(--warn-soft)] px-3 py-2 text-[11px] leading-5 text-[var(--fg-2)]">
              已登记复核：{translateEventFlowValue(reviewReceipt.status)}，可在复核中心跟踪处理。
            </div>
          ) : null}
          {reviewError ? (
            <div className="rounded-[var(--radius-sm)] border border-[var(--down-border)] bg-[var(--down-soft)] px-3 py-2 text-[11px] leading-5 text-[var(--down)]">
              {readerValue(reviewError, "复核登记失败，请稍后重试。")}
            </div>
          ) : null}
        </FACard>

        <ResearchPageTabs items={detailSections} value={detailSection} label="事件研究内容" onChange={section => setSearchParams(current => { const next = new URLSearchParams(current); next.set('section', section); return next; }, { state: location.state })} />
        <div className={detailSection === 'impact' ? "research-event-evidence-grid" : "research-event-single"}>
          <div className="space-y-4">
            <div hidden={detailSection !== 'facts'}>
            <FACard
              title={
                <div className="flex items-center gap-2">
                  <Activity size={12} className="text-[var(--brand-hover)]" />
                  <span>一、事件事实与出处</span>
                </div>
              }
              eyebrow="第一分区 · 事实与验证状态"
              accent="brand"
            >
              <div className="grid gap-4 lg:grid-cols-[minmax(0,1.15fr)_minmax(0,0.85fr)]">
                <div className="space-y-2">
                  <div className="text-[11px] font-semibold text-[var(--fg-3)]">事实要素与分类</div>
                  <dl className="grid gap-x-3 gap-y-2 text-[11px] text-[var(--fg-4)] sm:grid-cols-2">
                    <div className="min-w-0">
                      <dt className="text-[var(--fg-5)]">来源</dt>
                      <dd className="mt-0.5 text-[var(--fg-2)]">{formatEventFlowSourceLabel(activeEvent.source ?? "—", 24).text}</dd>
                    </div>
                    <div className="min-w-0">
                      <dt className="text-[var(--fg-5)]">简报黄金影响</dt>
                      <dd className="mt-0.5 text-[var(--fg-2)]">{translateEventFlowValue(activeEvent.gold_impact ?? activeEvent.impact)}</dd>
                    </div>
                    <div className="min-w-0">
                      <dt className="text-[var(--fg-5)]">资产</dt>
                      <dd className="mt-0.5 text-[var(--fg-2)]">{activeEvent.assets ?? "—"}</dd>
                    </div>
                    <div className="min-w-0">
                      <dt className="text-[var(--fg-5)]">事件分类</dt>
                      <dd className="mt-0.5 text-[var(--fg-2)]">{translateEventFlowValue(activeEvent.event_kind ?? activeEvent.raw_event_type ?? "—")}</dd>
                    </div>
                  </dl>
                </div>
                <div className="space-y-2 border-t border-[var(--border-faint)] pt-4 lg:border-l lg:border-t-0 lg:pl-4 lg:pt-0">
                  <div className="text-[11px] font-semibold text-[var(--fg-3)]">链路与候选边界备注</div>
                  <div className="text-[12px] leading-6 text-[var(--fg-2)]">
                    同日候选报告尚未确认与此事件有关，不能当作事件影响依据。
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {activeEvent.verification_status ? <FAStatusPill tone="info">{translateEventFlowValue(activeEvent.verification_status)}</FAStatusPill> : null}
                    {activeEvent.event_kind ? <FAStatusPill tone="dim">{translateEventFlowValue(activeEvent.event_kind)}</FAStatusPill> : null}
                    {activeEvent.raw_event_type ? <FAStatusPill tone="dim">{translateEventFlowValue(activeEvent.raw_event_type)}</FAStatusPill> : null}
                  </div>
                </div>
              </div>
            </FACard>

            </div>
            <div hidden={detailSection !== 'impact'}><EventImpactReadModelCard
              impact={eventEvidence.impact}
              error={eventEvidence.impactError}
              isLoading={eventEvidence.impactLoading}
              identity={eventEvidence.impactIdentity}
            /></div>

            <div hidden={detailSection !== 'reports'} className="research-event-reports">
            {relatedBriefs.length > 0 ? <EventRelatedBriefsCard briefs={relatedBriefs} feishuMonitorDate={feishuMonitorDate} /> : null}
            <EventRelatedReportsCard
              reports={relatedReports}
              isLoading={indexLoading}
              error={indexError}
              indexHasLoaded={indexHasLoaded}
              indexReadAt={indexReadAt}
              onRetry={refetchReports}
              onOpen={(report) => {
                const detailId = getReportDetailId(report);
                if (detailId) navigate(`/reports/${encodeURIComponent(detailId)}`);
              }}
            />

            <Link className="v338-text-link" to={withEventEdition("/event-flow?tab=inputs", data.edition)}>
              查看本批研究输入与纳入、排除记录
            </Link>
            <ResearchDetails label="查看关联证据、来源记录与研究材料明细">
              <EventFlowSourceRefsCard eventRefs={eventRefs} briefRefs={briefRefs} pageRefs={pageRefs} />
            </ResearchDetails>
            </div>
          </div>

          <aside className="space-y-4" hidden={detailSection !== 'impact'}>
            <MarketValidationCard
              windowRows={windowRows}
              pricingStatus={pricing}
              marketReaction={eventEvidence.marketReaction}
              marketReactionError={eventEvidence.marketReactionError}
              isLoading={eventEvidence.marketReactionLoading}
              identity={eventEvidence.marketReactionIdentity}
            />
            <ImpactAssets table={relatedRows} />
            <ResearchDetails label="查看风险雷达辅助评分（非因果实证）">
              <RiskRadar radar={data.radar} />
            </ResearchDetails>
          </aside>
        </div>
      </div>
    </div>
  );
}

export default EventFlowDetailPage;
