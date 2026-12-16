import { Button } from "../ui/primitives";
import type { DataOverallStatus, DataStatusSummary } from "@/types/dashboard";

export interface ResearchContextMeta {
  dotClass: "is-verified" | "is-warn" | "is-blocked";
  badge: string;
  asOf: string | null;
  details: string;
}

const STATUS_LABELS: Record<DataOverallStatus, string> = {
  LIVE: "数据已连接",
  PARTIAL: "部分数据可用",
  MOCK: "模拟/样本模式",
  UNAVAILABLE: "数据状态不可用",
};

/** Maps DataStatusSummary from FastAPI into concise research context status metadata. */
export function describeResearchContext(
  data: DataStatusSummary | undefined,
  isLoading: boolean,
  isError: boolean,
): ResearchContextMeta {
  if (isLoading && !data) {
    return {
      dotClass: "is-warn",
      badge: "正在核对数据状态…",
      asOf: null,
      details: "正在读取各数据源是否可用。",
    };
  }

  if (isError || !data) {
    return {
      dotClass: "is-blocked",
      badge: "数据状态暂时读不到",
      asOf: null,
      details: "可以重试。缺的数据不会被当成 0。",
    };
  }

  const liveCount = data.sources.filter((s) => s.status === "LIVE").length;
  const dotClass =
    data.overall_status === "LIVE"
      ? "is-verified"
      : data.overall_status === "UNAVAILABLE"
        ? "is-blocked"
        : "is-warn";

  const asOfParts: string[] = [];
  if (data.data_date) asOfParts.push(`数据日 ${data.data_date}`);

  const detailsParts = [
    `可用来源 ${liveCount}/${data.sources.length}`,
    data.stale_sources.length ? `过期 ${data.stale_sources.length}（${data.stale_sources.join("、")}）` : null,
    data.missing_sources.length ? `缺失 ${data.missing_sources.length}（${data.missing_sources.join("、")}）` : null,
  ].filter(Boolean);

  return {
    dotClass,
    badge: STATUS_LABELS[data.overall_status],
    asOf: asOfParts.join(" · ") || null,
    details: detailsParts.join(" · ") || "无附加源状态细节。",
  };
}

/** Shared research provenance strip displaying source freshness, snapshot ID, and retry controls. */
export function ResearchContext({
  meta,
  isError,
  onRetry,
}: {
  meta: ResearchContextMeta;
  isError: boolean;
  onRetry?: () => void;
}) {
  return (
    <div className="flex flex-wrap items-center gap-3 text-[11.5px] text-[var(--ink-3)]">
      <span className="v338-context-badge">
        <i className={`v338-context-dot ${meta.dotClass}`} />
        {meta.badge}
      </span>
      {meta.asOf ? <span className="font-mono text-[11px]">{meta.asOf}</span> : null}
      <span>{meta.details}</span>
      {isError && onRetry ? (
        <Button size="sm" onClick={onRetry}>
          重试连接
        </Button>
      ) : null}
    </div>
  );
}
