import { FACard } from "@/components/shared/FACard";
import { FASourceTraceBadge } from "@/components/shared/FASourceTraceBadge";
import { formatDateTime } from "@/lib/date";
import { formatEventFlowSourceLabel } from "./eventFlowFormat";

export function EventFlowEmptyState({
  source,
  updatedAt,
}: {
  source: string;
  updatedAt: string;
}) {
  return (
    <FACard title="事件流" eyebrow="事件链路" accent="brand" bodyClassName="space-y-2">
      <div className="text-[12px] font-semibold text-[var(--fg-2)]">当前未返回可展示的事件流数据</div>
      <div className="text-[11px] leading-5 text-[var(--fg-4)]">当前主线仍在等待日报输入快照或金十事件快照返回有效事件。</div>
      <div className="flex flex-wrap gap-2">
        <FASourceTraceBadge source={formatDateTime(updatedAt)} status="updated_at" tone="info" />
        <FASourceTraceBadge source={formatEventFlowSourceLabel(source, 18).text} status="data_source" tone="dim" />
      </div>
    </FACard>
  );
}
