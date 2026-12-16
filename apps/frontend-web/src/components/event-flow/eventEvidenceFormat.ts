import type { EventFlowEvidenceIdentity } from "@/types/event-flow";

export interface EventEvidenceWindowRow {
  window: string;
  asset: string;
  start: string | null;
  end: string | null;
  baselineClose: number | null;
  afterClose: number | null;
  sources: string[];
  direction: string;
  value: number;
  unit: "bp" | "%" | "";
}

function asRecord(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  return value as Record<string, unknown>;
}

function finiteNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

function numericChange(item: Record<string, unknown>): { value: number; unit: EventEvidenceWindowRow["unit"] } | null {
  if (finiteNumber(item.change_bp)) return { value: item.change_bp, unit: "bp" };
  if (finiteNumber(item.pct_change)) return { value: item.pct_change, unit: "%" };
  if (finiteNumber(item.abs_change)) return { value: item.abs_change, unit: "" };
  return null;
}

/** Only a finite numeric movement is an observed market window. Empty asset
 * objects and text placeholders must stay out of the observed count. */
export function extractObservedEventWindowRows(value: unknown, maxRows = Number.POSITIVE_INFINITY): EventEvidenceWindowRow[] {
  const windows = asRecord(asRecord(value).windows);
  const rows = Object.entries(windows)
    .flatMap(([window, assets]) => Object.entries(asRecord(assets)).flatMap(([asset, movement]) => {
      const item = asRecord(movement);
      const change = numericChange(item);
      if (!change) return [];
      const sources = [item.baseline_candle_refs, item.after_candle_refs]
        .flatMap(refs => Array.isArray(refs) ? refs.map(ref => asRecord(ref).source) : []);
      return [{
        window,
        asset,
        start: typeof item.baseline_time === "string" ? item.baseline_time : null,
        end: typeof item.after_time === "string" ? item.after_time : null,
        baselineClose: finiteNumber(item.baseline_close) ? item.baseline_close : null,
        afterClose: finiteNumber(item.after_close) ? item.after_close : null,
        sources: [...new Set([item.source, ...sources].filter((source): source is string => typeof source === "string" && Boolean(source)))],
        direction: typeof item.direction === "string" && item.direction.trim() ? item.direction : "unknown",
        value: change.value,
        unit: change.unit,
      }];
    }));
  return Number.isFinite(maxRows) ? rows.slice(0, maxRows) : rows;
}

export function formatObservedEventWindowValue(row: EventEvidenceWindowRow): string {
  return `${row.value}${row.unit}`;
}

export function hasEventWindowEvidence(status: string | null | undefined, hasObservedWindows: boolean): boolean {
  return hasObservedWindows && ["available", "validated", "partial"].includes(status?.trim().toLowerCase() ?? "");
}

export function resolveEventPricingStatus({
  status,
  rawPricingStatus,
  hasObservedWindows,
  identity,
}: {
  status: string | null | undefined;
  rawPricingStatus: string | null | undefined;
  hasObservedWindows: boolean;
  identity?: EventFlowEvidenceIdentity;
}): string {
  if (!hasEventWindowEvidence(status, hasObservedWindows) || (identity && identity !== "verified")) return "未核验";
  const normalized = rawPricingStatus?.trim().toLowerCase();
  const pricing = normalized === "已定价" || normalized === "priced" || normalized === "fully_priced" || normalized === "fully-priced"
    ? "已定价"
    : normalized === "部分定价" || normalized === "partially_priced" || normalized === "partially-priced"
      ? "部分定价"
      : normalized === "未定价" || normalized === "unpriced" || normalized === "not_priced" || normalized === "not-priced"
        ? "未定价"
        : null;
  if (status?.trim().toLowerCase() === "partial" && pricing === "已定价") return "部分定价";
  return pricing ?? "未核验";
}

export function resolveEventEvidenceIdentity(
  routeEventId: string | null | undefined,
  modelEventId: string | null | undefined,
): EventFlowEvidenceIdentity {
  if (typeof modelEventId !== "string" || !modelEventId.trim()) return "unverified";
  return routeEventId === modelEventId ? "verified" : "mismatch";
}

export function eventEvidenceIdentityLabel(identity: EventFlowEvidenceIdentity): string {
  if (identity === "verified") return "事件 ID 已核验";
  if (identity === "mismatch") return "事件 ID 不一致";
  return "事件 ID 未核验";
}
