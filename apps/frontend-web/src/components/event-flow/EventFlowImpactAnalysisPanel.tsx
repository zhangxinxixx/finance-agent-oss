import { AlertTriangle, GitBranch, ShieldAlert, Target, Waves } from "lucide-react";
import { FACard } from "@/components/shared/FACard";
import { FAEmptyState } from "@/components/shared/FAEmptyState";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { EvidenceRecordActions } from "@/components/shared/EvidenceRecordActions";
import { ResearchDetails } from "@/components/shared/ResearchDetails";
import type {
  EventFlowChainStep,
  EventFlowRadarAxis,
  EventFlowSentimentItem,
  EventFlowTableRow,
  EventFlowTimelineItem,
} from "@/types/event-flow";
import {
  formatGoldMainlineLabel,
  formatGoldNetBiasLabel,
  formatTransmissionPathLabel,
  goldNetBiasTone,
} from "@/components/shared/goldMainlineFormat";
import { EventChainAnalysis } from "./EventChainAnalysis";
import { EventGoldMainlineTrace } from "./EventGoldMainlineTrace";
import { formatAssetToken, formatEventWindow, formatEventFlowHeadlineSummary, translateEventFlowValue } from "./eventFlowFormat";
import { ImpactAssets } from "./ImpactAssets";
import { RiskRadar } from "./RiskRadar";
import { SentimentMetrics } from "./SentimentMetrics";
import { extractObservedEventWindowRows, formatObservedEventWindowValue, hasEventWindowEvidence, resolveEventPricingStatus } from "./eventEvidenceFormat";

function asRecord(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  return value as Record<string, unknown>;
}

function stringifyValue(value: unknown): string {
  if (typeof value === "string" && value.trim()) return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return "";
}

function observationCounts(summary: Record<string, unknown>): string {
  return [
    ["观测", summary.observed_count], ["确认", summary.confirmed_count], ["背离", summary.contradicted_count],
  ].flatMap(([label, n]) => typeof n === "number" && Number.isFinite(n) ? [`${label} ${n}`] : []).join(" · ");
}

function marketValidationRows(events: EventFlowTimelineItem[]) {
  return events.map((event) => {
    const validation = asRecord(event.market_validation);
    const snapshot = asRecord(event.market_snapshot ?? validation.market_snapshot);
    const confirmation = asRecord(validation.confirmation_summary);
    const windows = extractObservedEventWindowRows(validation);
    const hasObservedWindows = windows.length > 0;
    const validationStatus = stringifyValue(validation.status);
    const pricing = resolveEventPricingStatus({
      status: validationStatus,
      rawPricingStatus: stringifyValue(validation.pricing_status),
      hasObservedWindows,
    });
    const missingAssets = Array.isArray(snapshot.missing_assets) ? snapshot.missing_assets.map(formatAssetToken) : [];
    return {
      id: event.id,
      title: event.title,
      pricing,
      primaryWindow: stringifyValue(snapshot.primary_window),
      windows,
      confirmation,
      missingAssets,
      hasValidation: hasEventWindowEvidence(validationStatus, hasObservedWindows),
      failed: validationStatus === "error",
      record: { event, validation, snapshot },
      verificationStatus: translateEventFlowValue(event.verification_status ?? "unavailable"),
    };
  });
}

type ValidationRows = ReturnType<typeof marketValidationRows>;

function MarketValidationSummary({ rows }: { rows: ValidationRows }) {
  const allMissing = rows.length > 0 && rows.every(row => !row.hasValidation && !row.failed);
  return (
    <FACard
      title={<div className="flex items-center gap-2">
        <Waves size={14} className="text-[var(--warn)]" />
        <span>行情验证摘要</span>
      </div>}
      accent="warn"
    >
      {!rows.length && <FAEmptyState title="暂无验证对象" description="当前没有事件可用于行情验证摘要。" className="py-6" />}
      {allMissing && <p className="fa-muted-text">本批 {rows.length} 组事件均没有可核验的行情窗口，来源验证单独列示。</p>}
      <div className="divide-y divide-[var(--border-faint)]">
        {rows.map(row => (
          <article key={row.id} className="grid items-baseline gap-x-3 gap-y-1 py-2 lg:grid-cols-[minmax(0,1fr)_auto_auto]">
            <div className="fa-body-text break-words">{row.title}</div>
            <div className="flex flex-wrap gap-2">
              <FAStatusPill tone="neutral" dot={false}>来源 {row.verificationStatus}</FAStatusPill>
              {row.hasValidation && <FAStatusPill tone="info" dot={false}>行情 {row.pricing}</FAStatusPill>}
            </div>
            <ResearchDetails label="查看本事件验证记录" className="open:col-span-full">
              <EvidenceRecordActions record={row.record} label="事件及行情验证记录" />
            </ResearchDetails>
            {row.hasValidation ? (
              <div className="col-span-full flex flex-wrap items-baseline gap-x-4 gap-y-1">
                {row.windows.map(window => (
                  <span className="fa-num" key={window.window + "-" + window.asset}>
                    {formatAssetToken(window.asset)} {formatEventWindow(window.window)} {formatObservedEventWindowValue(window)}
                  </span>
                ))}
                <span className="fa-muted-text">
                  {row.primaryWindow && row.windows.length > 1 && `主窗口 ${formatEventWindow(row.primaryWindow)} · `}
                  {observationCounts(row.confirmation)}
                </span>
              </div>
            ) : !allMissing && <p className="fa-muted-text col-span-full">{row.failed ? "行情窗口读取失败" : "没有可核验的行情窗口"}</p>}
            {row.missingAssets.length > 0 && <p className="fa-muted-text col-span-full">缺失资产 {row.missingAssets.join(" / ")}</p>}
          </article>
        ))}
      </div>
    </FACard>
  );
}

function SummaryTiles({
  rows,
  timeline,
  sentiment,
}: {
  rows: ValidationRows;
  timeline: EventFlowTimelineItem[];
  sentiment: EventFlowSentimentItem[];
}) {
  const observed = rows.filter((row) => row.hasValidation);
  const checked = observed.map(row => row.confirmation.contradicted_count)
    .filter((count): count is number => typeof count === "number" && Number.isFinite(count));
  const contradictedCount = checked.filter(count => count > 0).length;
  const watchCount = timeline.filter((event) => {
    const status = event.verification_status ?? "";
    return (
      (event.verification_needed ?? []).length > 0 ||
      status.includes("verification") ||
      status.includes("single_source") ||
      status.includes("unverified")
    );
  }).length;
  const highImportanceCount = timeline.filter((event) => event.importance === "高").length;
  const sentimentSummary = sentiment[0]?.label;

  return (
    <div className="space-y-2">
      <div className="rounded-[var(--radius-sm)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-3 py-2 text-[11px] leading-5 text-[var(--fg-3)]">
        来源核对与市场反应分开判断。行情窗口只记录实际观测，不能单独证明因果。
      </div>
      <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
        {[
          { icon: AlertTriangle, label: "事件样本", value: String(timeline.length), hint: `其中 ${highImportanceCount} 条高重要性` },
          { icon: Waves, label: "有行情观测", value: timeline.length ? `${observed.length}/${timeline.length}` : "—", hint: "有可用行情窗口的事件数 / 全部事件数" },
          { icon: ShieldAlert, label: "窗口背离", value: checked.length ? `${contradictedCount}/${checked.length}` : "—", hint: "有背离的事件数 / 已核对方向的事件数" },
          { icon: Target, label: "待验证条件", value: String(watchCount), hint: sentimentSummary ? `含待验证或单源标记 · 首要情绪 ${sentimentSummary}` : "含待验证或单源标记" },
        ].map((item) => (
          <div key={item.label} className="rounded-[var(--radius-md)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] p-3">
            <div className="flex items-center gap-2 text-[10px] font-semibold tracking-[0.04em] text-[var(--fg-5)]">
              <item.icon size={11} className="text-[var(--brand-hover)]" />
              <span>{item.label}</span>
            </div>
            <div className="mt-2 text-[13px] font-semibold text-[var(--fg-1)]">{item.value}</div>
            <div className="mt-1 text-[10px] leading-4 text-[var(--fg-4)]">{item.hint}</div>
          </div>
        ))}
      </div>
    </div>
  );
}

function uniqueStrings(values: Array<string | null | undefined>): string[] {
  const result: string[] = [];
  const seen = new Set<string>();
  values.forEach((value) => {
    if (!value || seen.has(value)) return;
    seen.add(value);
    result.push(value);
  });
  return result;
}

function mainlineEvents(timeline: EventFlowTimelineItem[]): EventFlowTimelineItem[] {
  return timeline.filter((event) => (
    event.primary_mainline ||
    (event.mainlines ?? []).length > 0 ||
    (event.transmission_chains ?? []).length > 0 ||
    event.net_effect ||
    (event.verification_needed ?? []).length > 0
  ));
}

function MainlineAttributionSummary({ timeline }: { timeline: EventFlowTimelineItem[] }) {
  const attributed = mainlineEvents(timeline);
  const changedCount = attributed.filter((event) => event.changed_dominant_theme).length;
  const mixedCount = attributed.filter((event) => event.net_effect === "mixed" || event.impact.includes("混合")).length;
  const verificationCount = attributed.filter((event) => (event.verification_needed ?? []).length > 0).length;
  const paths = uniqueStrings(attributed.flatMap((event) => event.transmission_chains ?? []));
  const mainlineCounts = new Map<string, number>();

  attributed.forEach((event) => {
    const ids = uniqueStrings([event.primary_mainline, ...(event.mainlines ?? [])]);
    ids.forEach((id) => mainlineCounts.set(id, (mainlineCounts.get(id) ?? 0) + 1));
  });

  const topMainlines = Array.from(mainlineCounts.entries()).sort((left, right) => right[1] - left[1]).slice(0, 5);
  const featuredEvents = attributed
    .filter((event) => event.changed_dominant_theme || event.net_effect === "mixed" || (event.verification_needed ?? []).length > 0)
    .slice(0, 4);

  return (
    <FACard
      title={
        <div className="flex items-center gap-2">
          <GitBranch size={12} className="text-[var(--brand-hover)]" />
          <span>主线归因摘要</span>
        </div>
      }
      eyebrow="九主线证据"
      accent="brand"
      bodyClassName="space-y-3"
    >
      {attributed.length === 0 ? (
        <FAEmptyState title="暂无主线归因" description="当前事件流未提供主线标签与传导证据。" className="py-6" />
      ) : (
        <>
          <div className="grid gap-2 sm:grid-cols-4">
            {[
              { label: "已归因事件", value: `${attributed.length}/${timeline.length}` },
              { label: "多空混合", value: String(mixedCount) },
              { label: "改变主导因素", value: String(changedCount) },
              { label: "待验证事件", value: String(verificationCount) },
            ].map((item) => (
              <div key={item.label} className="rounded-[var(--radius-sm)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-2.5 py-2">
                <div className="text-[9px] font-semibold text-[var(--fg-5)]">{item.label}</div>
                <div className="fa-num mt-1 text-[14px] font-semibold text-[var(--fg-1)]">{item.value}</div>
              </div>
            ))}
          </div>

          <div className="grid gap-3 lg:grid-cols-[minmax(0,0.82fr)_minmax(0,1.18fr)]">
            <div className="grid content-start gap-3">
              <div>
                <div className="text-[10px] font-semibold text-[var(--fg-5)]">主线覆盖</div>
                <div className="mt-1.5 flex flex-wrap gap-1.5">
                  {topMainlines.length ? topMainlines.map(([id, count]) => (
                    <FAStatusPill key={id} tone="info" dot={false}>
                      {formatGoldMainlineLabel(id)} · {count}
                    </FAStatusPill>
                  )) : <span className="text-[11px] text-[var(--fg-4)]">未返回主线标签</span>}
                </div>
              </div>
              <div>
                <div className="text-[10px] font-semibold text-[var(--fg-5)]">传导链</div>
                <div className="mt-1.5 flex flex-wrap gap-1.5">
                  {paths.length ? paths.slice(0, 5).map((path) => (
                    <FAStatusPill key={path} tone="warn" dot={false}>{formatTransmissionPathLabel(path)}</FAStatusPill>
                  )) : <span className="text-[11px] text-[var(--fg-4)]">未返回传导链</span>}
                </div>
              </div>
            </div>

            <div className="space-y-2">
              {featuredEvents.length ? featuredEvents.map((event) => (
                <div key={event.id} className="rounded-[var(--radius-sm)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-2.5 py-2">
                  <div className="mb-1.5 flex items-start justify-between gap-2">
                    <div className="line-clamp-1 text-[11px] font-semibold text-[var(--fg-2)]">{formatEventFlowHeadlineSummary(event.title).lead}</div>
                    {event.net_effect ? (
                      <FAStatusPill tone={goldNetBiasTone(event.net_effect)} dot={false}>{formatGoldNetBiasLabel(event.net_effect)}</FAStatusPill>
                    ) : null}
                  </div>
                  <EventGoldMainlineTrace event={event} density="compact" />
                </div>
              )) : (
                <div className="text-[11px] leading-5 text-[var(--fg-4)]">当前没有多空混合、改变主导因素或待验证事件。</div>
              )}
            </div>
          </div>
        </>
      )}
    </FACard>
  );
}

export function EventFlowImpactAnalysisPanel({
  chain,
  sentiment,
  radar,
  timeline,
  table,
}: {
  chain: EventFlowChainStep[];
  sentiment: EventFlowSentimentItem[];
  radar: EventFlowRadarAxis[];
  timeline: EventFlowTimelineItem[];
  table: EventFlowTableRow[];
}) {
  const rows = marketValidationRows(timeline);
  const activeEvent = timeline[0] ?? null;

  return (
    <div className="space-y-4">
      <SummaryTiles rows={rows} timeline={timeline} sentiment={sentiment} />
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1.22fr)_minmax(0,0.78fr)]">
        <div className="space-y-4">
          <MarketValidationSummary rows={rows} />
          <EventChainAnalysis chain={chain} activeEvent={activeEvent} />
        </div>
        <div className="space-y-4">
          <ImpactAssets table={table} />
          <MainlineAttributionSummary timeline={timeline} />
        </div>
      </div>
      <ResearchDetails label="查看风险雷达与情绪辅助指标（模型评分参考，不替代行情验证）">
        <div className="grid gap-4 xl:grid-cols-2">
          <RiskRadar radar={radar} />
          <SentimentMetrics sentiment={sentiment} />
        </div>
      </ResearchDetails>
    </div>
  );
}
