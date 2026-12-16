import { Target } from "lucide-react";
import { FACard } from "@/components/shared/FACard";
import { FAEmptyState } from "@/components/shared/FAEmptyState";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { aggregateEventAssets } from "./eventFlowFormat";
import type { EventFlowTableRow } from "@/types/event-flow";

interface ImpactAssetsProps {
  table: EventFlowTableRow[];
}

export function ImpactAssets({ table }: ImpactAssetsProps) {
  const assets = aggregateEventAssets(table);

  return (
    <FACard
      title={
        <div className="flex items-center gap-2">
          <Target size={12} className="text-[var(--brand-hover)]" />
          <span>影响资产</span>
        </div>
      }
      eyebrow="资产影响"
      accent="brand"
    >
      {assets.length === 0 ? (
        <FAEmptyState title="暂无资产数据" description="当前事件未关联资产。" className="p-4" />
      ) : (
        <div className="flex flex-col gap-1.5">
          {assets.map((asset) => (
            <div key={asset.name} className="flex items-center gap-2 rounded-[var(--radius-sm)] border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-2.5 py-2">
              <span className="fa-body-text min-w-0 break-words">{asset.name}</span>
              <FAStatusPill status={asset.dominant} domain="event" dot={false}>{asset.dominant}</FAStatusPill>
              <span className="fa-num ml-auto shrink-0 text-[var(--fg-4)]">{asset.count} 事件</span>
            </div>
          ))}
        </div>
      )}
    </FACard>
  );
}
