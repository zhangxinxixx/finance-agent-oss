import type {
  PaConfirmationStep,
  PaRegimeSwitch,
  PaSetupNote,
  PaTimeframeRead,
  PaZone,
  StrategyPaAnalysis,
} from "@/types/strategy-pa-analysis";

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
}

function str(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value : null;
}

function num(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function list(value: unknown): Record<string, unknown>[] {
  return Array.isArray(value) ? value.map(record).filter((item) => Object.keys(item).length > 0) : [];
}

function strings(value: unknown): string[] {
  return Array.isArray(value) ? value.filter((item): item is string => typeof item === "string" && item.trim() !== "") : [];
}

function oneOf<T extends string>(value: unknown, allowed: readonly T[], fallback: T): T;
function oneOf<T extends string>(value: unknown, allowed: readonly T[], fallback: null): T | null;
function oneOf<T extends string>(value: unknown, allowed: readonly T[], fallback: T | null): T | null {
  return typeof value === "string" && (allowed as readonly string[]).includes(value) ? value as T : fallback;
}

function timeframe(raw: Record<string, unknown>): PaTimeframeRead | null {
  const name = str(raw.timeframe);
  if (!name) return null;
  return {
    timeframe: name,
    trend: oneOf(raw.trend, ["bullish", "bearish", "range", "reversal_candidate", "unknown"] as const, "unknown"),
    headline: str(raw.headline),
    last_event: str(raw.last_event),
    key_level: num(raw.key_level),
    latest_closed_time: str(raw.latest_closed_time),
  };
}

function step(raw: Record<string, unknown>, index: number): PaConfirmationStep | null {
  const label = str(raw.label);
  if (!label) return null;
  return {
    step_id: str(raw.step_id) ?? `step-${index}`,
    label,
    status: oneOf(raw.status, ["met", "in_progress", "pending", "failed"] as const, "pending"),
    level: num(raw.level),
    evidence: str(raw.evidence),
  };
}

function zone(raw: Record<string, unknown>): PaZone | null {
  const kind = oneOf(raw.kind, ["target", "resistance", "support", "pivot", "invalidation"] as const, null);
  const low = num(raw.low);
  const high = num(raw.high);
  if (!kind || (low === null && high === null)) return null;
  return { low, high, kind, label: str(raw.label), role: str(raw.role), source: str(raw.source) };
}

function regimeSwitch(raw: Record<string, unknown>): PaRegimeSwitch | null {
  const direction = oneOf(raw.direction, ["above", "below"] as const, null);
  if (!direction) return null;
  return {
    level: num(raw.level),
    direction,
    severity: oneOf(raw.severity, ["strengthen", "continue", "weaken", "invalidate", "unknown"] as const, "unknown"),
    title: str(raw.title),
    implication: str(raw.implication),
  };
}

function setupNote(raw: Record<string, unknown>): PaSetupNote {
  return {
    setup_id: str(raw.setup_id),
    direction: oneOf(raw.direction, ["long", "short"] as const, null),
    priority: oneOf(raw.priority, ["primary", "secondary", "counter_trend"] as const, null),
    kind: oneOf(raw.kind, ["pullback", "breakout", "reversal"] as const, null),
    label: str(raw.label),
  };
}

/** Field normalization only; no level, trend or eligibility is derived here. */
export function normalizeStrategyPaAnalysis(value: unknown): StrategyPaAnalysis | null {
  const raw = record(value);
  if (Object.keys(raw).length === 0) return null;
  const isPresent = <T,>(item: T | null): item is T => item !== null;
  return {
    status: oneOf(raw.status, ["accepted", "observe_only", "unavailable"] as const, "unavailable"),
    generated_at: str(raw.generated_at),
    input_cutoff: str(raw.input_cutoff),
    model: str(raw.model),
    prompt_version: str(raw.prompt_version),
    bias_summary: str(raw.bias_summary),
    timeframes: list(raw.timeframes).map(timeframe).filter(isPresent),
    confirmation_ladder: list(raw.confirmation_ladder).map(step).filter(isPresent),
    zones: list(raw.zones).map(zone).filter(isPresent),
    regime_switches: list(raw.regime_switches).map(regimeSwitch).filter(isPresent),
    setup_notes: list(raw.setup_notes).map(setupNote),
    research_notes: strings(raw.research_notes),
    missing_inputs: strings(raw.missing_inputs),
    source_refs: Array.isArray(raw.source_refs) ? raw.source_refs as StrategyPaAnalysis["source_refs"] : [],
  };
}
