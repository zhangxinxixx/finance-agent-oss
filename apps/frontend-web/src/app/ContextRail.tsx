import { describeResearchContext, ResearchContext } from "@/components/research/ResearchContext";
import type { DataStatusSummary } from "@/types/dashboard";

/** Data status for archived research and unavailable inputs. */
export function ContextRail({
  data,
  isLoading,
  isError,
  onRetry,
  readingArchive,
}: {
  data?: DataStatusSummary;
  isLoading: boolean;
  isError: boolean;
  onRetry: () => void;
  readingArchive: boolean;
}) {
  const meta = describeResearchContext(data, isLoading, isError);
  const needsContextualStrip = readingArchive || isError || meta.dotClass === "is-blocked";

  if (!needsContextualStrip) return null;

  return (
    <details className="v338-context-rail" id="context-rail">
      <summary className="v338-context-rail-summary">
        <span className="v338-context-badge">
          <i className={`v338-context-dot ${meta.dotClass}`} />
          {readingArchive ? "归档/冻结研究 · 系统状态：" : ""}{meta.badge}
        </span>
        {!readingArchive && meta.asOf ? <span className="font-mono text-[11px]">{meta.asOf}</span> : null}
        <span className="v338-context-toggle">数据状态详情</span>
      </summary>
      <div className="v338-context-rail-inner">
        <ResearchContext meta={meta} isError={isError} onRetry={onRetry} />
      </div>
    </details>
  );
}
