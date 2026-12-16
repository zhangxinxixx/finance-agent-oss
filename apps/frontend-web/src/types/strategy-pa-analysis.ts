import type { SourceRef } from "@/types/common";

/**
 * LLM price-action read attached to the live strategy (`live_strategy.v1`
 * optional `pa_analysis`). The backend does not emit it yet; the UI reserves
 * its sections and shows an explicit empty state until it does.
 *
 * Everything here is model inference, not a deterministic fact: it never
 * changes `strategy_status`, setups, gates or execution qualification.
 * `accepted` renders full reference reading + setup notes; `observe_only`
 * renders dimmed/muted without setup annotations or active directional emphasis;
 * `unavailable` renders only the compact pending strip.
 */
export type PaAnalysisStatus = "accepted" | "observe_only" | "unavailable";
export type PaTrend = "bullish" | "bearish" | "range" | "reversal_candidate" | "unknown";
export type PaStepStatus = "met" | "in_progress" | "pending" | "failed";
export type PaZoneKind = "target" | "resistance" | "support" | "pivot" | "invalidation";
export type PaSwitchDirection = "above" | "below";
export type PaSwitchSeverity = "strengthen" | "continue" | "weaken" | "invalidate" | "unknown";

export interface PaTimeframeRead {
  timeframe: string;
  trend: PaTrend;
  headline: string | null;
  last_event: string | null;
  key_level: number | null;
  latest_closed_time: string | null;
}

export interface PaConfirmationStep {
  step_id: string;
  label: string;
  status: PaStepStatus;
  level: number | null;
  evidence: string | null;
}

export interface PaZone {
  low: number | null;
  high: number | null;
  kind: PaZoneKind;
  label: string | null;
  role: string | null;
  source: string | null;
}

export interface PaRegimeSwitch {
  level: number | null;
  direction: PaSwitchDirection;
  severity: PaSwitchSeverity;
  title: string | null;
  implication: string | null;
}

export interface PaSetupNote {
  setup_id: string | null;
  direction: "long" | "short" | null;
  priority: "primary" | "secondary" | "counter_trend" | null;
  kind: "pullback" | "breakout" | "reversal" | null;
  label: string | null;
}

export interface StrategyPaAnalysis {
  status: PaAnalysisStatus;
  generated_at: string | null;
  input_cutoff: string | null;
  model: string | null;
  prompt_version: string | null;
  bias_summary: string | null;
  timeframes: PaTimeframeRead[];
  confirmation_ladder: PaConfirmationStep[];
  zones: PaZone[];
  regime_switches: PaRegimeSwitch[];
  setup_notes: PaSetupNote[];
  research_notes: string[];
  missing_inputs: string[];
  source_refs: SourceRef[];
}
