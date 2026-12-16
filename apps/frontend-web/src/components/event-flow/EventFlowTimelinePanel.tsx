import { readerValue } from "@/lib/readerLabels";
import { ResearchDetails } from "@/components/shared/ResearchDetails";
import { EvidenceRecordActions } from "@/components/shared/EvidenceRecordActions";
import { Clock3, ExternalLink } from "lucide-react";
import { FACard } from "@/components/shared/FACard";
import { FAEmptyState } from "@/components/shared/FAEmptyState";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { FASourceTraceBadge } from "@/components/shared/FASourceTraceBadge";
import { formatDateTime } from "@/lib/date";
import { researchTime } from "@/components/gold-workspace/goldPresentation";
import type { EventFlowRelatedNewsItem, EventFlowTimelineItem } from "@/types/event-flow";
import {
  formatEventFlowHeadlineSummary,
  formatEventFlowSourceLabel,
  translateEventFlowValue,
} from "./eventFlowFormat";
import { formatGoldDriverLabel, formatGoldMainlineLabel, formatTransmissionPathLabel } from "@/components/shared/goldMainlineFormat";
import { EventGoldMainlineTrace } from "./EventGoldMainlineTrace";
import { EventEvidenceCounts } from "./EventEvidenceCounts";

function RelatedNewsItems({ items }: { items?: EventFlowRelatedNewsItem[] }) {
  const visible = (items ?? []).slice(0, 3);
  if (visible.length === 0) return null;

  return (
    <div className="mt-3 rounded-[var(--radius-sm)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-2.5 py-2">
      <div className="mb-1.5 flex items-center justify-between gap-2">
        <span className="text-[10px] font-semibold text-[var(--fg-5)]">相关快讯</span>
        <span className="font-mono text-[10px] text-[var(--fg-5)]">快讯 {visible.length}/{items?.length ?? visible.length}</span>
      </div>
      <div className="space-y-1.5">
        {visible.map((item) => {
          const content = (
            <>
              <span className="shrink-0 rounded-[4px] border border-[var(--border)] px-1.5 py-[1px] text-[9px] font-semibold text-[var(--fg-4)]">
                {formatEventFlowSourceLabel(item.source_label || item.source).text}
              </span>
              {item.publisher ? (
                <span className="shrink-0 text-[9px] text-[var(--fg-4)]">发布方 {item.publisher}</span>
              ) : null}
              {item.source_event_id ? (
                <span className="max-w-[9rem] shrink-0 truncate text-[9px] text-[var(--fg-5)]" title={item.source_event_id}>
                  最初关联 {item.source_event_id}
                </span>
              ) : null}
              <span title={item.original_title} className="min-w-0 flex-1 break-words fa-body-text">{formatEventFlowHeadlineSummary(item.title).lead}</span>
              <span className="hidden shrink-0 text-[9px] text-[var(--fg-5)] sm:inline">
                {researchTime(item.published_at)}
              </span>
              {item.original_url ? <span className="shrink-0 text-[9px] text-[var(--fg-4)]">原文</span> : null}
            </>
          );
          const key = item.news_item_id || item.source_ref || item.url || item.original_url || item.title;
          const href = item.original_url || item.url;
          return href ? (
            <a
              key={key}
              href={href}
              target="_blank"
              rel="noreferrer"
              className="flex min-w-0 items-center gap-2 rounded-[4px] px-1 py-1 transition-colors hover:bg-[var(--bg-hover)]"
              title={item.original_url ? "打开原始发布" : "查看相关快讯"}
            >
              {content}
            </a>
          ) : (
            <div key={key} className="flex min-w-0 items-center gap-2 rounded-[4px] px-1 py-1" title="相关快讯，原文可从依据记录核对">
              {content}
            </div>
          );
        })}
      </div>
      <ResearchDetails label="查看相关快讯依据"><EvidenceRecordActions record={items} label="完整相关快讯" /></ResearchDetails>
    </div>
  );
}

function TimelineRow({ event, onOpenDetail, showMissingSummary }: {
  showMissingSummary: boolean;
  event: EventFlowTimelineItem;
  onOpenDetail?: (id: string) => void;
}) {
  const headline = formatEventFlowHeadlineSummary(event.title);
  const chainMissing = event.verification_chain?.missing_confirmations;
  const pending = Array.from(new Set([
    ...(event.verification_needed ?? []),
    ...(Array.isArray(chainMissing) ? chainMissing.filter((item): item is string => typeof item === "string") : []),
  ]));
  const path = [
    event.primary_mainline && formatGoldMainlineLabel(event.primary_mainline),
    event.transmission_chains?.[0] && formatTransmissionPathLabel(event.transmission_chains[0]),
  ].filter(Boolean).join(" · ");
  const source = formatEventFlowSourceLabel(event.source, 24).text;
  return (
    <article data-event-id={event.id} className="research-event-row">
      <div className="min-w-0 space-y-1">
        <h3 className="fa-card-title break-words">{headline.raw || "事件标题尚未提供"}</h3>
        {event.desc && event.desc !== event.title && (
          <p className="fa-body-text break-words">{readerValue(event.desc, "中文摘要尚未提供")}</p>
        )}
        <div className="fa-muted-text flex flex-wrap items-center gap-x-3 gap-y-1">
          <span>事件时间 {event.date ? [event.date, event.time].join(" ") : researchTime(event.time)}</span>
          <span>{source}</span>
          {headline.foreign && <span>原文 · 中文标题待补</span>}
          {showMissingSummary && <span>摘要尚未提供</span>}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <FAStatusPill status={event.importance} domain="event" dot={false}>{event.importance}重要性</FAStatusPill>
          <FAStatusPill status={event.status} domain="event" dot={false}>{translateEventFlowValue(event.status)}</FAStatusPill>
          {event.assets && <span className="fa-muted-text">{event.assets}</span>}
        </div>
      </div>
      <dl className="research-event-readings">
        <dt>黄金影响</dt><dd>{translateEventFlowValue(event.gold_impact ?? event.impact)}</dd>
        <dt>简报定价</dt><dd>{translateEventFlowValue(event.pricing ?? "未核验")}</dd>
        <dt>来源验证</dt><dd>{translateEventFlowValue(event.verification_status ?? "unavailable")}</dd>
      </dl>
      <div className="min-w-0">
        {path && <div className="font-semibold">{path}</div>}
        {pending.length ? <>
          <span className="fa-muted-text">待验证条件</span>
          <ul className="research-event-pending">{pending.map(condition => <li key={condition}>{formatGoldDriverLabel(condition)}</li>)}</ul>
        </> : <p className="fa-muted-text">未提供独立待验证条件</p>}
      </div>
      <div className="research-event-sources">
        <EventEvidenceCounts event={event} />
        {onOpenDetail && (
          <button type="button" onClick={() => onOpenDetail(event.id)} aria-label={`打开事件 ${event.title} 详情`}
            title="打开事件详情" className="v338-text-link inline-flex items-center gap-1">
            详情 <ExternalLink size={13} aria-hidden="true" />
          </button>
        )}
      </div>
      <ResearchDetails className="research-event-disclosures" label="查看主线、验证链与相关快讯">
        {event.original_title && <p className="fa-body-text mb-2 break-words">原文标题　{event.original_title}</p>}
        <EventGoldMainlineTrace event={event} />
        <RelatedNewsItems items={event.related_news_items} />
        <EvidenceRecordActions record={event} label="本事件原始记录" />
      </ResearchDetails>
    </article>
  );
}

export function EventFlowTimelinePanel({
  timeline,
  updatedAt,
  onOpenDetail,
}: {
  timeline: EventFlowTimelineItem[];
  updatedAt?: string | null;
  onOpenDetail?: (id: string) => void;
}) {
  const allMissing = timeline.length > 0 && timeline.every(event => !event.desc);
  const mainlineThemeCount = new Set(timeline.map((event) => event.primary_mainline).filter(Boolean)).size;

  return (
    <FACard
      title={<div className="flex items-center gap-2">
        <Clock3 size={14} className="text-[var(--brand-hover)]" />
        <span>共 {timeline.length} 组事件 · {mainlineThemeCount} 条研究主线</span>
      </div>}
      accent="brand"
      action={updatedAt ? <FASourceTraceBadge source={formatDateTime(updatedAt)} status="updated_at" tone="info" /> : null}
    >
      <p className="fa-muted-text">按主题归并。独立来源只核对当前事件，引用包含同组相关报道。{allMissing && "本批事件摘要尚未提供。"}</p>
      {timeline.length === 0 ? (
        <FAEmptyState title="暂无事件流" description="当前结果没有返回时间线事件。" className="py-6" />
      ) : timeline.map(event => <TimelineRow key={event.id} event={event} onOpenDetail={onOpenDetail} showMissingSummary={!allMissing && !event.desc} />)}
    </FACard>
  );
}
