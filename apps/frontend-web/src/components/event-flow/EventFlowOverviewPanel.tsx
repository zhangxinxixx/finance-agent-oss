import { readableWarning } from "@/lib/researchReading";
import { ResearchDetails } from "@/components/shared/ResearchDetails";
import {
  AlertTriangle,
  FileStack,
  GitBranch,
  Layers3,
  Radar,
  ShieldAlert,
} from "lucide-react";
import { FACard } from "@/components/shared/FACard";
import { FAEmptyState } from "@/components/shared/FAEmptyState";
import { FASourceTraceBadge } from "@/components/shared/FASourceTraceBadge";
import { FAStatusPill, type FAStatusTone } from "@/components/shared/FAStatusPill";
import { EventEvidenceCounts } from "@/components/event-flow/EventEvidenceCounts";
import { formatDateTime } from "@/lib/date";
import type { SourceRef } from "@/types/common";
import type {
  EventFlowTimelineItem,
  EventFlowViewModel,
} from "@/types/event-flow";
import {
  formatGoldDriverLabel,
  formatGoldMainlineLabel,
  formatTransmissionPathLabel,
} from "@/components/shared/goldMainlineFormat";
import { EventGoldMainlineTrace } from "./EventGoldMainlineTrace";
import {
  aggregateEventAssets,
  isUnsettledMainline,
  formatEventFlowHeadline,
  formatEventFlowHeadlineSummary,
  formatEventFlowSourceLabel,
  formatEventFlowTagLabel,
  translateEventFlowValue,
} from "./eventFlowFormat";

interface EventFlowOverviewPanelProps {
  data: EventFlowViewModel;
  onOpenDetail?: (id: string) => void;
  className?: string;
}

interface OverviewStatusMeta {
  label: string;
  tone: FAStatusTone;
  description: string;
}

interface ResearchLine {
  body: string;
  tags: string[];
}

interface OngoingMainlineItem {
  key: string;
  title: ReturnType<typeof formatEventFlowHeadlineSummary>;
  desc?: ReturnType<typeof formatEventFlowHeadline>;
  source: string;
  meta: string;
  tone: FAStatusTone;
  label: string;
  impact?: string | null;
  eventId?: string;
}

const SECTION_TONE: Record<string, FAStatusTone> = {
  available: "up",
  partial: "warn",
  error: "down",
  unavailable: "dim",
  mock: "warn",
  fallback: "warn",
};

function eventTimestamp(event: EventFlowTimelineItem): number {
  const candidates = [event.time, event.date].filter(Boolean);
  for (const candidate of candidates) {
    const parsed = Date.parse(candidate);
    if (Number.isFinite(parsed)) return parsed;
  }
  return -1;
}

function eventWeight(event: EventFlowTimelineItem): number {
  let score = 0;
  if (event.importance === "高") score += 40;
  else if (event.importance === "中") score += 24;
  else score += 8;
  if (event.risk_level === "high") score += 18;
  else if (event.risk_level === "medium") score += 10;
  if (event.pricing === "未定价" || event.pricing === "未核验") score += 12;
  else if (event.pricing === "部分定价") score += 6;
  if (event.verification_status === "needs_verification") score += 4;
  if (event.event_kind === "confirmed_event") score += 8;
  return score + Math.max(eventTimestamp(event), 0) / 1_000_000_000_000;
}

function uniqueStrings(values: Array<string | null | undefined>, limit: number): string[] {
  const result: string[] = [];
  const seen = new Set<string>();
  for (const value of values) {
    const normalized = value?.trim();
    if (!normalized) continue;
    if (seen.has(normalized)) continue;
    seen.add(normalized);
    result.push(normalized);
    if (result.length >= limit) break;
  }
  return result;
}

function parseResearchLine(value: string): ResearchLine {
  const segments = value
    .split("|")
    .map((segment) => segment.trim())
    .filter(Boolean);

  if (segments.length === 0) {
    return { body: value, tags: [] };
  }

  const [body, ...tags] = segments;
  return {
    body,
    tags: uniqueStrings(tags.map(formatEventFlowTagLabel), 3),
  };
}

function collectResearchItems(
  values: Array<string | null | undefined>,
  limit: number,
  seenDisplayKeys: Set<string>,
): string[] {
  const result: string[] = [];
  for (const value of values) {
    const normalized = value?.trim();
    if (!normalized) continue;

    const parsed = parseResearchLine(normalized);
    const display = formatEventFlowHeadline(parsed.body, 96);
    const displayText = display.text;
    const key = normalizedMainlineKey(displayText);
    if (!key || seenDisplayKeys.has(key)) continue;

    seenDisplayKeys.add(key);
    result.push(normalized);
    if (result.length >= limit) break;
  }
  return result;
}

function collectTopEvents(data: EventFlowViewModel, timeline: EventFlowTimelineItem[]): EventFlowTimelineItem[] {
  if (timeline.length > 0) {
    return [...timeline]
      .sort((a, b) => eventWeight(b) - eventWeight(a))
      .slice(0, 4);
  }

  return (data.article_briefs?.briefs ?? [])
    .slice(0, 5)
    .map((brief) => ({
      id: `brief_${brief.brief_id}`,
      time: brief.created_at ?? "",
      date: brief.created_at?.slice(0, 10) ?? "",
      title: brief.headline,
      desc: brief.analysis_summary || brief.original_excerpt,
      type: "市场事件",
      importance: "中",
      status: "发展中",
      impact: "未评估",
      source: "金十快讯摘要",
      assets: brief.asset_tags.join(", "),
      pricing: "未核验",
      source_refs: [],
      affected_assets: brief.asset_tags,
    }));
}

function summarizeRadar(data: EventFlowViewModel) {
  const axes = data.radar ?? [];
  if (axes.length === 0) return null;
  const sorted = [...axes].sort((a, b) => b.value - a.value);
  const average = Math.round(sorted.reduce((sum, axis) => sum + axis.value, 0) / sorted.length);
  return {
    average,
    primary: sorted[0],
    secondary: sorted[1] ?? null,
  };
}

function resolveOverviewStatus(data: EventFlowViewModel): OverviewStatusMeta {
  const source = data.source.toLowerCase();
  if (data.status === "error") {
    return { label: "异常", tone: "down", description: "当前视图存在接口或映射错误，仅保留只读摘要。" };
  }
  if (data.status === "unavailable" || source.includes("unavailable")) {
    return { label: "不可用", tone: "dim", description: "事件流接口当前不可用，面板不输出真实市场结论。" };
  }
  if (source.includes("mock")) {
    return { label: "占位", tone: "warn", description: "当前视图含模拟数据，只用于占位展示。" };
  }
  if (data.status === "partial" || source.includes("fallback")) {
    return { label: "部分返回", tone: "warn", description: "当前只返回部分输入，总览按已到达数据只读展示。" };
  }
  return { label: "实时", tone: "up", description: "当前总览基于已返回的事件流读模型。" };
}

function resolveRadarStatus(data: EventFlowViewModel): OverviewStatusMeta {
  if (data.event_impact_summary?.riskRadar && Object.keys(data.event_impact_summary.riskRadar).length > 0) {
    return { label: "推导", tone: "info", description: "风险雷达为当前读模型的摘要视图。" };
  }
  if ((data.radar?.length ?? 0) > 0) {
    return { label: "占位", tone: "warn", description: "风险雷达当前仍是占位/回退数据，不能视为真实风控结论。" };
  }
  return { label: "不可用", tone: "dim", description: "当前没有可展示的风险雷达数据。" };
}

function collectSourceRefs(data: EventFlowViewModel): SourceRef[] {
  const merged = [
    ...(data.source_refs ?? []),
    ...data.timeline.flatMap((event) => event.source_refs ?? []),
  ];
  const seen = new Set<string>();
  return merged.filter((ref) => {
    const key = [ref.source_ref, ref.snapshot_id, ref.artifact_path, ref.run_id].filter(Boolean).join("|");
    if (!key || seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

function pillTone(value: string | null | undefined): FAStatusTone {
  const normalized = value?.toLowerCase();
  if (!normalized) return "neutral";
  if (normalized.includes("high") || normalized.includes("error")) return "down";
  if (normalized.includes("medium") || normalized.includes("partial") || normalized.includes("warn")) return "warn";
  if (normalized.includes("low") || normalized.includes("ok") || normalized.includes("available")) return "up";
  return "info";
}

function impactTone(impact: string): string {
  if (impact === "利多黄金") return "text-[var(--up)]";
  if (impact === "利空黄金") return "text-[var(--down)]";
  return "text-[var(--warn)]";
}

function normalizedMainlineKey(value: string): string {
  return value
    .toLowerCase()
    .replace(/\s+/g, "")
    .replace(/[，。,.、:：/|()[\]（）]/g, "")
    .slice(0, 42);
}

function collectOngoingMainlines(
  timeline: EventFlowTimelineItem[],
  watchItems: string[],
  riskItems: string[],
  primary: string,
): OngoingMainlineItem[] {
  const items: OngoingMainlineItem[] = [];
  const seen = new Set([normalizedMainlineKey(primary)]);

  const addItem = (item: OngoingMainlineItem) => {
    if (!item.key || seen.has(item.key)) return;
    seen.add(item.key);
    items.push(item);
  };

  for (const event of [...timeline].filter(isUnsettledMainline).sort((a, b) => eventWeight(b) - eventWeight(a)).slice(0, 3)) {
    const title = formatEventFlowHeadlineSummary(event.title, 54);
    addItem({
      key: normalizedMainlineKey(title.raw),
      title,
      desc: event.desc && event.desc !== event.title ? formatEventFlowHeadline(event.desc, 58) : undefined,
      source: formatEventFlowSourceLabel(event.source ?? "事件流", 16).text,
      meta: event.date || formatDateTime(event.time),
      tone: pillTone(event.pricing ?? event.risk_level),
      label: event.pricing ? `简报定价 ${translateEventFlowValue(event.pricing)}` : "待落地",
      impact: translateEventFlowValue(event.gold_impact ?? event.impact),
      eventId: event.id,
    });
  }

  for (const [index, raw] of watchItems.entries()) {
    const parsed = parseResearchLine(raw);
    const title = formatEventFlowHeadlineSummary(parsed.body, 54);
    addItem({
      key: normalizedMainlineKey(title.raw),
      title,
      source: "跟踪清单",
      meta: parsed.tags[0] ?? "待验证",
      tone: "info",
      label: index === 0 ? "待落地" : "跟踪中",
    });
  }

  for (const raw of riskItems) {
    const parsed = parseResearchLine(raw);
    const title = formatEventFlowHeadlineSummary(parsed.body, 54);
    addItem({
      key: normalizedMainlineKey(title.raw),
      title,
      source: "风险清单",
      meta: parsed.tags[0] ?? "条件未落地",
      tone: "warn",
      label: "待定价",
    });
  }

  return items.slice(0, 5);
}

interface CountItem {
  id: string;
  count: number;
}

function hasGoldEvidence(event: EventFlowTimelineItem): boolean {
  return Boolean(
    event.primary_mainline ||
    (event.mainlines ?? []).length > 0 ||
    (event.transmission_chains ?? []).length > 0 ||
    event.net_effect ||
    (event.verification_needed ?? []).length > 0 ||
    event.changed_dominant_theme,
  );
}

function collectMainlineIds(event: EventFlowTimelineItem): string[] {
  return uniqueStrings([
    event.primary_mainline,
    ...(event.mainlines ?? []),
  ], 12);
}

function countById(values: string[]): CountItem[] {
  const counts = new Map<string, number>();
  values.forEach((value) => counts.set(value, (counts.get(value) ?? 0) + 1));
  return Array.from(counts.entries())
    .map(([id, count]) => ({ id, count }))
    .sort((left, right) => right.count - left.count || left.id.localeCompare(right.id, "zh-CN"));
}

function needsVerification(event: EventFlowTimelineItem): boolean {
  const status = (event.verification_status ?? "").toLowerCase();
  return (
    (event.verification_needed ?? []).length > 0 ||
    status.includes("verification") ||
    status.includes("single_source") ||
    status.includes("unverified")
  );
}

function collectEvidenceEvents(timeline: EventFlowTimelineItem[]): EventFlowTimelineItem[] {
  return timeline.filter(hasGoldEvidence);
}

function collectFeaturedEvidenceEvents(events: EventFlowTimelineItem[]): EventFlowTimelineItem[] {
  return [...events]
    .sort((left, right) => {
      const rightScore =
        (right.changed_dominant_theme ? 80 : 0) +
        (needsVerification(right) ? 40 : 0) +
        (right.net_effect === "mixed" || right.impact.includes("混合") ? 20 : 0) +
        eventWeight(right);
      const leftScore =
        (left.changed_dominant_theme ? 80 : 0) +
        (needsVerification(left) ? 40 : 0) +
        (left.net_effect === "mixed" || left.impact.includes("混合") ? 20 : 0) +
        eventWeight(left);
      return rightScore - leftScore;
    })
    .slice(0, 3);
}

function GoldEvidenceOverview({
  timeline,
  onOpenDetail,
}: {
  timeline: EventFlowTimelineItem[];
  onOpenDetail?: (id: string) => void;
}) {
  const evidenceEvents = collectEvidenceEvents(timeline);
  const mainlineCounts = countById(evidenceEvents.flatMap(collectMainlineIds)).slice(0, 6);
  const pathCounts = countById(evidenceEvents.flatMap((event) => event.transmission_chains ?? [])).slice(0, 6);
  const verificationItems = countById(evidenceEvents.flatMap((event) => event.verification_needed ?? [])).slice(0, 6);
  const changedCount = evidenceEvents.filter((event) => event.changed_dominant_theme).length;
  const mixedCount = evidenceEvents.filter((event) => event.net_effect === "mixed" || event.impact.includes("混合")).length;
  const verificationCount = evidenceEvents.filter(needsVerification).length;
  const featuredEvents = collectFeaturedEvidenceEvents(evidenceEvents);

  return (
    <FACard
      title={
        <div className="flex items-center gap-2">
          <GitBranch size={12} className="text-[var(--brand-hover)]" />
          <span>事件层摘要</span>
        </div>
      }
      eyebrow="主线证据"
      accent="brand"
      className="xl:col-span-12"
      bodyClassName="space-y-3"
    >
      {evidenceEvents.length === 0 ? (
        <FAEmptyState title="暂无主线归因" description="当前事件流还没有返回主线标签、传导链或待验证字段。" className="py-5" />
      ) : (
        <>
          <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-5">
            {[
              { label: "已归因事件", value: `${evidenceEvents.length}/${timeline.length}` },
              { label: "覆盖主线", value: `${mainlineCounts.length}/9` },
              { label: "传导链", value: String(pathCounts.length) },
              { label: "待验证", value: String(verificationCount) },
              { label: "改变主导", value: String(changedCount) },
            ].map((item) => (
              <div key={item.label} className="rounded-[var(--radius-sm)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-3 py-2">
                <div className="text-[length:var(--type-caption)] font-semibold text-[var(--fg-5)]">{item.label}</div>
                <div className="fa-num mt-1 text-[15px] font-semibold text-[var(--fg-1)]">{item.value}</div>
              </div>
            ))}
          </div>

          <div className="grid gap-3 xl:grid-cols-[minmax(0,0.9fr)_minmax(0,1.1fr)]">
            <div className="grid content-start gap-3 rounded-[var(--radius-sm)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-3 py-3">
              <div>
                <div className="text-[length:var(--type-caption)] font-semibold tracking-[0.04em] text-[var(--fg-5)]">主线覆盖</div>
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {mainlineCounts.length > 0 ? mainlineCounts.map((item) => (
                    <FAStatusPill key={item.id} tone="info" dot={false}>
                      {formatGoldMainlineLabel(item.id)} · {item.count}
                    </FAStatusPill>
                  )) : <span className="text-[length:var(--type-caption)] text-[var(--fg-5)]">未返回</span>}
                </div>
              </div>
              <div>
                <div className="text-[length:var(--type-caption)] font-semibold tracking-[0.04em] text-[var(--fg-5)]">传导链</div>
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {pathCounts.length > 0 ? pathCounts.map((item) => (
                    <FAStatusPill key={item.id} tone="warn" dot={false}>
                      {formatTransmissionPathLabel(item.id)} · {item.count}
                    </FAStatusPill>
                  )) : <span className="text-[length:var(--type-caption)] text-[var(--fg-5)]">未返回</span>}
                </div>
              </div>
              <div>
                <div className="text-[length:var(--type-caption)] font-semibold tracking-[0.04em] text-[var(--fg-5)]">待验证项</div>
                <div className="mt-2 flex flex-wrap gap-1.5">
                  {verificationItems.length > 0 ? verificationItems.map((item) => (
                    <FAStatusPill key={item.id} tone="warn" dot={false}>
                      {formatGoldDriverLabel(item.id)} · {item.count}
                    </FAStatusPill>
                  )) : <span className="text-[length:var(--type-caption)] text-[var(--fg-5)]">未返回</span>}
                </div>
              </div>
              {mixedCount > 0 ? (
                <div className="rounded-[var(--radius-sm)] border border-[var(--warn-border)] bg-[var(--warn-soft)] px-2.5 py-2 text-[length:var(--type-caption)] leading-5 text-[var(--warn)]">
                  多空混合事件 {mixedCount} 条，需要在影响页继续拆分利多和利空驱动。
                </div>
              ) : null}
            </div>

            <div className="space-y-2">
              {featuredEvents.map((event) => {
                const headline = formatEventFlowHeadlineSummary(event.title);
                return (
                  <button
                    key={event.id}
                    type="button"
                    onClick={onOpenDetail ? () => onOpenDetail(event.id) : undefined}
                    disabled={!onOpenDetail}
                    className="block w-full rounded-[var(--radius-sm)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-3 py-2 text-left transition-colors hover:bg-[var(--bg-hover)] disabled:cursor-default"
                  >
                    <div className="mb-1.5 flex items-start justify-between gap-2">
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-1.5">
                          <div className="line-clamp-1 text-[length:var(--type-body-sm)] font-semibold text-[var(--fg-2)]">
                            {headline.foreign ? (headline.raw || "事件标题待确认") : (headline.lead || headline.raw)}
                          </div>
                          {headline.foreign ? (
                            <span className="inline-flex h-4 shrink-0 items-center rounded-[var(--radius-pill)] border border-[var(--border-faint)] px-1 text-[length:var(--type-caption)] font-medium text-[var(--fg-5)]">
                              原文
                            </span>
                          ) : null}
                        </div>
                        <div className="mt-0.5 flex flex-wrap items-center gap-2 text-[length:var(--type-caption)] text-[var(--fg-5)]">
                          <span>{event.source ?? "事件流"}</span>
                          <span>{event.date || formatDateTime(event.time)}</span>
                          {headline.foreign ? <span>· 中文标题待补</span> : null}
                        </div>
                      </div>
                      <FAStatusPill tone={needsVerification(event) ? "warn" : "info"} dot={false}>
                        {needsVerification(event) ? "待验证" : "已归因"}
                      </FAStatusPill>
                    </div>
                    <EventGoldMainlineTrace event={event} density="compact" />
                  </button>
                );
              })}
            </div>
          </div>
        </>
      )}
    </FACard>
  );
}

function traceTitle(ref: SourceRef): string {
  const raw = ref.label?.trim() || ref.provider?.trim() || ref.source_ref?.trim() || ref.endpoint?.trim() || "未命名来源";
  return formatEventFlowSourceLabel(raw).text;
}

function traceMeta(ref: SourceRef): string[] {
  return [
    ref.provider ? formatEventFlowSourceLabel(ref.provider).text : null,
    ref.trade_date?.trim() || ref.dataDate?.trim() || ref.asOf?.trim(),

  ].filter((value): value is string => Boolean(value));
}

function ResearchList({
  title,
  items,
  emptyText,
  warn = false,
}: {
  title: string;
  items: string[];
  emptyText: string;
  warn?: boolean;
}) {
  return (
    <section className="space-y-2">
      <div className={`text-[length:var(--type-caption)] font-semibold tracking-[0.04em] ${warn ? "text-[var(--warn)]" : "text-[var(--fg-5)]"}`}>
        {title}
      </div>
      {items.length > 0 ? (
        <div className={warn ? "space-y-2" : "space-y-0.5"}>
          {items.map((item, index) => {
            const parsed = parseResearchLine(item);
            return (
              <div
                key={`${title}-${index}`}
                className={
                  warn
                    ? "rounded-[var(--radius-sm)] border border-[var(--border)] bg-[rgba(17,33,54,0.58)] px-3 py-2.5"
                    : "border-b border-[var(--border-faint)] px-0 py-2.5 last:border-b-0"
                }
              >
                {(() => {
                  const body = formatEventFlowHeadline(parsed.body, warn ? 88 : 96);
                  return (
                    <div className="text-[length:var(--type-body-sm)] leading-5 text-[var(--fg-2)]" >
                      {body.foreign ? "原文条目（见来源）" : body.text}
                    </div>
                  );
                })()}
                {parsed.tags.length > 0 ? (
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {parsed.tags.map((tag) => (
                      <span
                        key={`${title}-${index}-${tag}`}
                        className={`rounded-[var(--radius-pill)] border px-2 py-0.5 text-[length:var(--type-caption)] font-semibold ${
                          warn
                            ? "border-[var(--warn-border)] bg-[var(--warn-soft)] text-[var(--warn)]"
                            : "border-[var(--border-faint)] bg-[var(--bg-card-inner)] text-[var(--fg-5)]"
                        }`}
                      >
                        {tag}
                      </span>
                    ))}
                  </div>
                ) : null}
              </div>
            );
          })}
        </div>
      ) : (
        <div className="px-0 py-2 text-[length:var(--type-caption)] leading-5 text-[var(--fg-4)]">
          {emptyText}
        </div>
      )}
    </section>
  );
}

export function EventFlowOverviewPanel({
  data,
  onOpenDetail,
  className = "",
}: EventFlowOverviewPanelProps) {
  const { timeline, table, brief_summary: summary } = data;
  const overviewStatus = resolveOverviewStatus(data);
  const radarStatus = resolveRadarStatus(data);
  const topEvents = collectTopEvents(data, timeline);
  const radarSummary = summarizeRadar(data);
  const assets = aggregateEventAssets(table).slice(0, 5);
  const traceRefs = collectSourceRefs(data);
  const researchDisplayKeys = new Set<string>();
  const highlightItems = collectResearchItems(summary?.newsHighlights ?? [], 2, researchDisplayKeys);
  const watchItems = collectResearchItems(summary?.watchlist ?? [], 2, researchDisplayKeys);
  const riskItems = collectResearchItems(summary?.riskPoints ?? [], Math.max(1, summary?.riskPoints.length ?? 0), researchDisplayKeys);
  const mainHeadline = formatEventFlowHeadlineSummary(summary?.headline ?? topEvents[0]?.title ?? "事件主线待补充", 72);
  const mainSummary = formatEventFlowHeadline(summary?.summary ?? topEvents[0]?.desc ?? overviewStatus.description, 92);
  const mainSource = formatEventFlowSourceLabel(data.source, 18);
  const ongoingMainlines = collectOngoingMainlines(timeline, watchItems, riskItems, mainHeadline.raw);
  const latestEventDate =
    data.daily_analysis_triggers?.date ||
    timeline.map((event) => event.date || event.time?.slice(0, 10)).filter((val): val is string => Boolean(val && /^\d{4}-\d{2}-\d{2}/.test(val))).sort().slice(-1)[0] ||
    data.updated_at?.slice(0, 10) ||
    "";
  const pendingVerificationDrivers = countById(timeline.flatMap((event) => event.verification_needed ?? [])).slice(0, 4);
  const topEventTitles = topEvents.map((event) => {
    const rawDate = event.date || event.time?.slice(0, 10) || "";
    const isFreshToday = Boolean(latestEventDate && rawDate && rawDate.startsWith(latestEventDate));
    return {
      ...event,
      isFreshToday,
      displayTitle: formatEventFlowHeadlineSummary(event.title, 58),
      displaySource: formatEventFlowSourceLabel(event.source ?? "事件流", 18),
      displayDesc: formatEventFlowHeadline(event.desc || "暂无摘要。", 72),
    };
  });

  if (!data.has_data && !summary && topEvents.length === 0) {
    return (
      <FACard
        title="总览"
        eyebrow="事件流"
        accent="brand"
        action={<FAStatusPill tone={overviewStatus.tone}>{overviewStatus.label}</FAStatusPill>}
        className={className}
      >
        <FAEmptyState
          title="暂无可展示总览"
          description={`${readableWarning(overviewStatus.description)} 数据源：${data.source} · 更新时间：${formatDateTime(data.updated_at)}`}
          className="py-6"
        />
      </FACard>
    );
  }

  return (
    <div className={`grid gap-3 xl:grid-cols-12 ${className}`}>
      <FACard
        title="事件主线"
        eyebrow={`数据截至 ${formatDateTime(data.updated_at)}`}
        accent="brand"
        action={<FAStatusPill tone={overviewStatus.tone}>{overviewStatus.label}</FAStatusPill>}
        className="xl:col-span-12"
        bodyClassName="space-y-3"
      >
        <div className="grid items-start gap-3 xl:grid-cols-[minmax(0,0.98fr)_minmax(300px,1.02fr)]">
          <div className="space-y-3 px-1 py-1">
            <div className="flex items-start justify-between gap-2">
              <div className="space-y-1 min-w-0">
                <div className="text-[length:var(--type-caption)] font-semibold tracking-[0.04em] text-[var(--fg-5)]">主导主线</div>
                <div className="min-w-0 text-[length:var(--type-section-title)] font-semibold leading-relaxed text-[var(--fg-1)]">
                  {mainHeadline.foreign ? (mainHeadline.raw || "事件主线待补充") : mainHeadline.lead}
                </div>
                {mainHeadline.subline && !mainHeadline.foreign ? (
                  <div className="line-clamp-1 text-[length:var(--type-caption)] leading-4 text-[var(--fg-4)]">
                    {mainHeadline.subline}
                  </div>
                ) : mainHeadline.foreign ? (
                  <div className="text-[length:var(--type-caption)] leading-4 text-[var(--fg-4)]">
                    原文标题 · 中文标题待补
                  </div>
                ) : null}
              </div>
              {mainHeadline.foreign ? (
                <span className="inline-flex h-5 shrink-0 items-center rounded-[var(--radius-pill)] border border-[var(--border-faint)] px-1.5 text-[length:var(--type-caption)] font-medium text-[var(--fg-5)]">
                  原文
                </span>
              ) : null}
            </div>
            {mainSummary.raw !== mainHeadline.raw && (
              <div className="fa-body-text">
                {mainSummary.foreign ? "当前主线摘要待译，原文可在事件详情核对。" : mainSummary.text}
              </div>
            )}
            <div className="flex flex-wrap gap-2">
              {summary?.status ? <FAStatusPill tone="info">{translateEventFlowValue(summary.status)}</FAStatusPill> : null}
              {summary?.verificationStatus ? <FAStatusPill tone={pillTone(summary.verificationStatus)}>{translateEventFlowValue(summary.verificationStatus)}</FAStatusPill> : null}
              {summary?.pricingStatus ? <FAStatusPill tone={pillTone(summary.pricingStatus)}>简报定价 {translateEventFlowValue(summary.pricingStatus)}</FAStatusPill> : null}
              {summary?.riskLevel ? <FAStatusPill tone={pillTone(summary.riskLevel)}>{translateEventFlowValue(summary.riskLevel)}</FAStatusPill> : null}
            </div>
            <div className="mt-2 grid gap-1.5 border-t border-[var(--border-faint)] pt-2 text-[length:var(--type-caption)] leading-5 text-[var(--fg-4)]">
              <div className="flex items-center justify-between gap-3">
                <span className="text-[var(--fg-5)]">来源</span>
                <span className="min-w-0 truncate text-[var(--fg-2)]">{mainSource.text}</span>
              </div>
              <div className="flex items-center justify-between gap-3">
                <span className="text-[var(--fg-5)]">更新时间</span>
                <span className="fa-num text-[var(--fg-2)]">{formatDateTime(data.updated_at)}</span>
              </div>
              <FASourceTraceBadge source={mainSource.text} status="data_source" tone={SECTION_TONE[data.status] ?? "info"} />
            </div>
          </div>
          <div className="space-y-3 border-l border-[var(--border-faint)] pl-4 py-1">
            <div className="flex items-center justify-between gap-3">
              <div className="text-[length:var(--type-caption)] font-semibold tracking-[0.04em] text-[var(--fg-5)]">持续跟踪主线（待落地／未完全定价）</div>
              <FAStatusPill tone={ongoingMainlines.length > 0 ? "warn" : "dim"} dot={false}>{ongoingMainlines.length} 条</FAStatusPill>
            </div>
            {ongoingMainlines.length > 0 ? (
              <div className="space-y-1.5">
                {ongoingMainlines.map((item) => (
                  <button
                    type="button"
                    key={`mainline-${item.key}`}
                    onClick={item.eventId && onOpenDetail ? () => onOpenDetail(item.eventId as string) : undefined}
                    disabled={!item.eventId || !onOpenDetail}
                    className="grid w-full grid-cols-[minmax(0,1fr)_auto] items-start gap-2 rounded-[var(--radius-sm)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-2.5 py-1.5 text-left transition-colors hover:bg-[var(--bg-hover)] disabled:cursor-default"
                  >
                    <div className="min-w-0 space-y-1">
                      <div className="flex items-center gap-1.5">
                        <div className="min-w-0 truncate text-[length:var(--type-body-sm)] font-semibold leading-5 text-[var(--fg-2)]">
                          {item.title.foreign ? (item.title.raw || "事件主线") : item.title.lead}
                        </div>
                        {item.title.foreign ? (
                          <span className="inline-flex h-4 shrink-0 items-center rounded-[var(--radius-pill)] border border-[var(--border-faint)] px-1 text-[length:var(--type-caption)] font-medium text-[var(--fg-5)]">
                            原文
                          </span>
                        ) : null}
                      </div>
                      {item.desc && !item.desc.foreign && <div className="fa-muted-text">{item.desc.text}</div>}
                      <div className="flex flex-wrap items-center gap-1.5 text-[length:var(--type-caption)] text-[var(--fg-5)]">
                        <span>{item.source}</span>
                        {item.title.foreign ? <span>· 中文标题待补</span> : null}
                        <span>·</span>
                        <span>{item.meta}</span>
                      </div>
                    </div>
                    <div className="flex flex-col items-end gap-1">
                      <FAStatusPill tone={item.tone}>{item.label}</FAStatusPill>
                      {item.impact ? (
                        <span className={`text-[length:var(--type-caption)] font-semibold ${impactTone(item.impact)}`}>{translateEventFlowValue(item.impact)}</span>
                      ) : null}
                    </div>
                  </button>
                ))}
              </div>
            ) : (
              <div className="text-[length:var(--type-caption)] leading-5 text-[var(--fg-4)]">当前简报没有列出其他待跟踪主线。</div>
            )}
          </div>
        </div>
        {overviewStatus.tone !== "up" ? (
          <div className="rounded-[var(--radius-sm)] border border-[var(--warn-border)] bg-[var(--warn-soft)] px-3 py-2 text-[length:var(--type-caption)] leading-5 text-[var(--warn)]">
            {readableWarning(overviewStatus.description)}
          </div>
        ) : null}
      </FACard>

      <FACard
        title={
          <div className="flex items-center gap-2">
            <Layers3 size={12} className="text-[var(--brand-hover)]" />
            <span>近期重点事件（Top 4 · 区分新增与持续主线）</span>
          </div>
        }
        eyebrow="重点事实与预期差"
        accent="brand"
        className="xl:col-span-7"
      >
        {topEvents.length === 0 ? (
          <FAEmptyState title="暂无重点事件" description="当前没有可汇总的事件主线候选。" className="py-5" />
        ) : (
          <div className="overflow-hidden rounded-[var(--radius-sm)] border border-[var(--border)] bg-[var(--bg-card-inner)]">
            {topEventTitles.map((event, index) => (
              <button
                type="button"
                key={event.id}
                onClick={onOpenDetail ? () => onOpenDetail(event.id) : undefined}
                className="grid w-full grid-cols-[96px_minmax(0,1fr)] gap-0 border-b border-[var(--border-faint)] text-left transition-colors last:border-b-0 hover:bg-[var(--bg-hover)] disabled:cursor-default"
                disabled={!onOpenDetail}
              >
                <div className="flex flex-col gap-1 border-r border-[var(--border-faint)] px-3 py-3">
                  <div className="flex items-center justify-between gap-1">
                    <span className="fa-num text-[length:var(--type-caption)] font-semibold text-[var(--fg-5)]">{String(index + 1).padStart(2, "0")}</span>
                    <FAStatusPill tone={event.isFreshToday ? "up" : "info"} dot={false}>
                      {event.isFreshToday ? "新增" : "持续"}
                    </FAStatusPill>
                  </div>
                  <span className="fa-num text-[length:var(--type-caption)] text-[var(--fg-4)]">{event.date || formatDateTime(event.time)}</span>
                  <span className={`text-[length:var(--type-caption)] font-semibold ${impactTone(event.gold_impact ?? event.impact)}`}>
                    {translateEventFlowValue(event.gold_impact ?? event.impact)}
                  </span>
                </div>
                <div className="min-w-0 space-y-1 px-3 py-3">
                  <div className="flex flex-wrap items-start gap-1.5">
                    <div className="min-w-0 flex-1 space-y-0.5">
                      <span className="block line-clamp-2 text-[10.5px] font-semibold leading-5 text-[var(--fg-2)]">
                        {event.displayTitle.foreign ? (event.displayTitle.raw || "事件标题待确认") : event.displayTitle.lead}
                      </span>
                      {event.displayTitle.subline && !event.displayTitle.foreign ? (
                        <span className="block line-clamp-1 text-[length:var(--type-caption)] leading-4 text-[var(--fg-4)]">
                          {event.displayTitle.subline}
                        </span>
                      ) : event.displayTitle.foreign ? (
                        <span className="block line-clamp-1 text-[length:var(--type-caption)] leading-4 text-[var(--fg-4)]">
                          原文标题 · 中文标题待补
                        </span>
                      ) : null}
                    </div>
                    {event.displayTitle.foreign ? (
                      <span className="inline-flex h-5 items-center rounded-[var(--radius-pill)] border border-[var(--border-faint)] px-1.5 text-[length:var(--type-caption)] font-medium text-[var(--fg-5)]">
                        原文
                      </span>
                    ) : null}
                    <FAStatusPill tone={pillTone(event.risk_level)}>{translateEventFlowValue(event.risk_level ?? event.importance)}</FAStatusPill>
                    <FAStatusPill tone={pillTone(event.pricing)} dot={false}>简报定价 {translateEventFlowValue(event.pricing ?? "未核验")}</FAStatusPill>
                  </div>
                  <div className="line-clamp-2 text-[length:var(--type-caption)] leading-5 text-[var(--fg-4)]" >
                    {event.displayDesc.foreign ? "当前仅返回英文原文，详情请查看来源或进入事件详情。" : event.displayDesc.text}
                  </div>
                  <div className="flex flex-wrap items-center gap-2 text-[length:var(--type-caption)] text-[var(--fg-5)]">
                    <span>来源：{event.displaySource.text}</span>
                    <EventEvidenceCounts event={event} />
                    <span>·</span>
                    <span>验证：{translateEventFlowValue(event.verification_status ?? "needs_verification")}</span>
                    {event.assets ? <span>· {event.assets}</span> : null}
                  </div>
                </div>
              </button>
            ))}
          </div>
        )}
      </FACard>

      <FACard
        title={
          <div className="flex items-center gap-2">
            <Radar size={12} className="text-[var(--brand-hover)]" />
            <span>市场影响、反证与待验证阻断</span>
          </div>
        }
        eyebrow="影响与风险直显"
        accent="warn"
        action={<FAStatusPill tone={radarStatus.tone}>{radarStatus.label}</FAStatusPill>}
        className="xl:col-span-5"
        bodyClassName="space-y-3"
      >
        <div className="space-y-2">
          <div className="flex items-center justify-between gap-3">
            <div className="text-[length:var(--type-caption)] font-semibold tracking-[0.04em] text-[var(--fg-5)]">影响资产与主导方向</div>
            <FAStatusPill tone={assets.length > 0 ? "info" : "dim"} dot={false}>
              {assets.length} 项
            </FAStatusPill>
          </div>
          {assets.length > 0 ? (
            <div className="overflow-hidden rounded-[var(--radius-sm)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)]">
              {assets.map((asset) => (
                <div
                  key={asset.name}
                  className="flex items-center gap-2 border-b border-[var(--border-faint)] px-3 py-2 last:border-b-0"
                >
                  <span className="min-w-0 flex-1 truncate text-[length:var(--type-body-sm)] font-semibold text-[var(--fg-2)]">{asset.name}</span>
                  <span className={`text-[length:var(--type-caption)] font-semibold ${impactTone(asset.dominant)}`}>{asset.dominant}</span>
                  <span className="fa-num text-[length:var(--type-caption)] text-[var(--fg-5)]">{asset.count}</span>
                </div>
              ))}
            </div>
          ) : (
            <div className="text-[length:var(--type-caption)] leading-5 text-[var(--fg-4)]">当前事件流没有稳定的资产映射。</div>
          )}
        </div>

        <div className="space-y-2 rounded-[var(--radius-sm)] border border-[var(--warn-border)] bg-[var(--warn-soft)] px-3 py-2.5">
          <div className="flex items-center justify-between gap-2 text-[length:var(--type-caption)] font-semibold text-[var(--warn)]">
            <span className="inline-flex items-center gap-1.5">
              <ShieldAlert size={11} />
              <span>最高级别反证、待验证与质量阻断（常显）</span>
            </span>
            <span>{riskItems.length + pendingVerificationDrivers.length} 项</span>
          </div>
          {riskItems.length > 0 ? (
            <div className="space-y-1.5">
              {riskItems.slice(0, 3).map((item, idx) => {
                const parsed = parseResearchLine(item);
                const body = formatEventFlowHeadline(parsed.body, 88);
                return (
                  <div key={`top-risk-${idx}`} className="text-[length:var(--type-body-sm)] leading-5 text-[var(--fg-2)]">
                    · {body.foreign ? body.raw : body.text}
                  </div>
                );
              })}
            </div>
          ) : (
            <div className="text-[length:var(--type-caption)] leading-5 text-[var(--fg-3)]">当前未返回额外风险提示，仍需核对单事件窗口验证状态。</div>
          )}
          {pendingVerificationDrivers.length > 0 ? (
            <div className="flex flex-wrap items-center gap-1.5 border-t border-[var(--warn-border)] pt-2">
              <span className="text-[length:var(--type-caption)] text-[var(--warn)]">待确认信号：</span>
              {pendingVerificationDrivers.map((item) => (
                <FAStatusPill key={item.id} tone="warn" dot={false}>
                  {formatGoldDriverLabel(item.id)} · {item.count}
                </FAStatusPill>
              ))}
            </div>
          ) : null}
        </div>

        {radarSummary ? (
          <div className="rounded-[var(--radius-sm)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-3 py-2 text-[length:var(--type-caption)] text-[var(--fg-4)]">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span>风险雷达辅助评分：<strong className="fa-num text-[var(--fg-2)]">{radarSummary.average}/100</strong>（主导轴：{radarSummary.primary.label}）</span>
              <span>{readableWarning(radarStatus.description)}</span>
            </div>
          </div>
        ) : (
          <div className="text-[length:var(--type-caption)] leading-5 text-[var(--fg-4)]">{readableWarning(radarStatus.description)}</div>
        )}
      </FACard>

      <div className="xl:col-span-12">
        <ResearchDetails label="查看九主线归因矩阵、观察清单与来源覆盖明细">
          <div className="grid gap-3 xl:grid-cols-12">
            <GoldEvidenceOverview timeline={timeline} onOpenDetail={onOpenDetail} />
            <FACard
              title={
                <div className="flex items-center gap-2">
                  <FileStack size={12} className="text-[var(--brand-hover)]" />
                  <span>研究输入与溯源明细</span>
                </div>
              }
              eyebrow="输入与来源覆盖"
              accent="info"
              className="xl:col-span-12"
              bodyClassName="space-y-3"
            >
              <div className="grid gap-4 xl:grid-cols-[minmax(0,1.05fr)_minmax(0,0.95fr)_minmax(280px,0.9fr)]">
                <div className="space-y-3">
                  <ResearchList title="新闻要点" items={highlightItems} emptyText="当前未返回新闻要点。" />
                  <div className="border-t border-[var(--border-faint)] pt-2.5">
                    <ResearchList title="观察清单" items={watchItems} emptyText="当前未返回观察清单。" />
                  </div>
                </div>

                <div className="space-y-3 rounded-[var(--radius-sm)] border border-[var(--warn-border)] bg-[var(--warn-soft)] px-3 py-3">
                  <ResearchList title="完整风险提示" items={riskItems} emptyText="当前未返回风险提示。" warn />
                  <div className="border-t border-[var(--warn-border)] pt-3 text-[length:var(--type-caption)] leading-5 text-[var(--warn)]">
                    风险提示逐条展示；原始来源引用仍保留在快讯、输入和详情页。
                  </div>
                </div>

                <div className="space-y-3 rounded-[var(--radius-sm)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-3 py-3">
                  <div className="flex items-center justify-between gap-3">
                    <div className="flex items-center gap-2 text-[length:var(--type-caption)] text-[var(--fg-5)]">
                      <GitBranch size={11} />
                      <span>引用记录</span>
                    </div>
                    <FAStatusPill tone={traceRefs.length > 0 ? "info" : "dim"} dot={false}>
                      引用 {traceRefs.length} 条
                    </FAStatusPill>
                  </div>

                  {traceRefs.length > 0 ? (
                    <div className="space-y-0.5">
                      {traceRefs.slice(0, 4).map((ref) => (
                        <div key={`${ref.source_ref}-${ref.snapshot_id ?? ref.artifact_path ?? ""}`} className="border-b border-[var(--border-faint)] py-2.5 last:border-b-0">
                          <div className="flex items-center gap-2">
                            <span className="min-w-0 flex-1 truncate text-[length:var(--type-body-sm)] font-semibold text-[var(--fg-2)]">{traceTitle(ref)}</span>
                            <FAStatusPill status={ref.status ?? "unknown"} domain="source" dot={false}>
                              {translateEventFlowValue(ref.status ?? "unknown")}
                            </FAStatusPill>
                          </div>
                          {traceMeta(ref).length > 0 ? (
                            <div className="mt-1 flex flex-wrap gap-2 text-[length:var(--type-caption)] text-[var(--fg-5)]">
                              {traceMeta(ref).map((item) => (
                                <span key={`${traceTitle(ref)}-${item}`}>{item}</span>
                              ))}
                            </div>
                          ) : null}
                        </div>
                      ))}
                    </div>
                  ) : (
                    <div className="flex items-start gap-2 rounded-[var(--radius-sm)] border border-[var(--warn-border)] bg-[var(--warn-soft)] px-3 py-2 text-[length:var(--type-caption)] leading-5 text-[var(--warn)]">
                      <AlertTriangle size={11} className="mt-[2px] shrink-0" />
                      <span>当前总览没有返回可追溯来源引用，不能把该摘要视为完整输入面。</span>
                    </div>
                  )}

                  <div className="text-[length:var(--type-caption)] leading-5 text-[var(--fg-4)]">
                    详细研究材料与纳入／排除操作请切换到「研究输入」子页面直接查看。
                  </div>
                </div>
              </div>
            </FACard>
          </div>
        </ResearchDetails>
      </div>
    </div>
  );
}

export default EventFlowOverviewPanel;
