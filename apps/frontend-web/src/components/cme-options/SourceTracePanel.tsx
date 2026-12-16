import { Bot, Database, FileText } from "lucide-react";
import { EvidenceRecordActions } from "@/components/shared/EvidenceRecordActions";
import { FAEmptyState } from "@/components/shared/FAEmptyState";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { getStatusMeta } from "@/components/shared/statusMeta";
import { readerSource } from "@/lib/readerLabels";
import { compactSourceLabel, resolveSourceRefs } from "@/lib/sourceRefs";
import type { CMEOptionsSourceTraceItem } from "@/types/cme-options";
import type { SourceRef } from "@/types/common";
import { CMEOptionsSurface } from "./CMEOptionsSurface";

interface SourceTracePanelProps {
  sourceTrace?: CMEOptionsSourceTraceItem[];
  sourceRefs?: SourceRef[];
}

function sourceIcon(source: SourceRef) {
  const label = compactSourceLabel(source).toLowerCase();
  if (label.includes("agent") || label.includes("model") || label.includes("llm")) {
    return <Bot size={12} />;
  }
  if (label.includes("report")) {
    return <FileText size={12} />;
  }
  return <Database size={12} />;
}

export function SourceTracePanel({ sourceTrace = [], sourceRefs = [] }: SourceTracePanelProps) {
  const refs = resolveSourceRefs(sourceRefs, sourceTrace);
  const hasTrace = refs.length > 0;

  return (
    <CMEOptionsSurface
      title="数据来源与溯源记录"
      action={
        <FAStatusPill tone={hasTrace ? "info" : "dim"} dot={false}>
          {`${refs.length} 条引用`}
        </FAStatusPill>
      }
      bodyClassName="space-y-3"
    >
      <div className="text-[11px] leading-5 text-[var(--fg-4)]">
        展示当前期权快照与决策使用的原始来源记录、状态与可追溯引用（默认直接展开）。
      </div>
      {hasTrace ? (
        <div className="space-y-2">
          {refs.map((source, index) => {
            const label = readerSource(compactSourceLabel(source));
            const statusMeta = getStatusMeta(source.status, { domain: "source" });
            return (
              <article
                key={`${source.source_ref}-${source.snapshot_id ?? ""}-${source.run_id ?? ""}-${index}`}
                className="rounded-[var(--radius-lg)] border border-[var(--border)] bg-[var(--bg-card)] p-3"
              >
                <div className="flex items-start justify-between gap-3">
                  <div className="flex min-w-0 items-center gap-2">
                    <span className="text-[var(--brand)]">{sourceIcon(source)}</span>
                    <div className="min-w-0">
                      <div className="truncate text-[11px] font-semibold text-[var(--fg-2)]">{label}</div>
                      <div className="text-[10px] text-[var(--fg-5)]">
                        {source.trade_date ?? source.generated_at ?? "时间不可用"}
                        {source.source_ref ? ` · ${source.source_ref}` : ""}
                      </div>
                    </div>
                  </div>
                  <FAStatusPill status={source.status} domain="source" dot={false}>
                    {statusMeta.label}
                  </FAStatusPill>
                </div>
                <div className="mt-3">
                  <EvidenceRecordActions record={source} url={source.source_url} label="此来源的归档记录" />
                </div>
              </article>
            );
          })}
        </div>
      ) : (
        <FAEmptyState title="暂无溯源数据" description="当前日期没有可展示的溯源记录。" className="py-6" />
      )}
    </CMEOptionsSurface>
  );
}
