import { availableBy, editionEvidence, type EditionIdentity } from "./editionEvidence";
import { normalizeMacroLatest } from "./macroDetail";
import { record, sameResearchInstant } from "./researchWorkbench";
import { researchDate } from "@/components/gold-workspace/goldPresentation";
import { fetchReportDetail } from "./reports";
import type { MacroLatestResponse } from "@/types/market-monitor";
import type { ReportDetailResponse } from "@/types/reports";

export type RateWindow = "day" | "week" | "month";
export interface SavedTurn {
  phase: string | null;
  next: string | null;
  invalidation: string | null;
}
export interface RatesEdition {
  macro: MacroLatestResponse;
  turn: Record<string, SavedTurn>;
}

const text = (s: unknown) => (typeof s === "string" && s.trim() ? s : null);

/** A report is an independent historical source. It never inherits the status of the live macro endpoint. */
export function projectRatesEdition(detail: ReportDetailResponse, id: EditionIdentity): RatesEdition {
  const saved = editionEvidence(detail, id);
  const input = record(record(detail.structured_payload).analysis_input);
  const daily = record(input.daily_research),
    domains = record(record(input.input_validation).domains);
  const rawRows = Array.isArray(daily.passport) ? daily.passport.map(record) : [];
  const validation = record(input.input_validation);
  const rejected = new Set(
    Array.isArray(validation.field_rejections) ? validation.field_rejections.map((v) => record(v).path) : [],
  );
  const indicators = Object.fromEntries(
    saved.metrics.map((m) => {
      const index = rawRows.findIndex((r) => r.symbol === m.key);
      const row = rawRows[index];
      const month = researchDate(row?.monthly_anchor_date);
      const monthly =
        m.value !== null &&
        m.endDate &&
        month &&
        month < m.endDate &&
        row?.lineage_status === "verified" &&
        (row.change_unit == null || row.change_unit === m.unit) &&
        typeof row.monthly_anchor_value === "number" &&
        Number.isFinite(row.monthly_anchor_value) &&
        typeof row.monthly_change === "number" &&
        Number.isFinite(row.monthly_change) &&
        !rejected.has(`daily_research.passport[${index}].monthly`);
      return [
        m.key,
        {
          symbol: m.key,
          label: m.label,
          unit: m.unit,
          value: m.value,
          date: m.endDate,
          daily_change: m.day?.change,
          previous_date: m.day?.date,
          previous_value: m.day?.value,
          weekly_change: m.week?.change,
          weekly_anchor_date: m.week?.date,
          weekly_anchor_value: m.week?.value,
          monthly_change: monthly ? row.monthly_change : null,
          monthly_anchor_date: monthly ? month : null,
          monthly_anchor_value: monthly ? row.monthly_anchor_value : null,
          status: m.value !== null ? "historical" : "unavailable",
          source_refs: m.value !== null && row && Array.isArray(row.source_refs) ? row.source_refs : [],
        },
      ];
    }),
  );
  const domain = (key: "inflation" | "growth") => {
    const data = record(daily[key]);
    const day = researchDate(data.as_of);
    const inScope = day ? day <= id.tradeDate && day <= id.asOf.slice(0, 10) : availableBy(data.as_of, id.asOf);
    return ["available", "partial"].includes(String(record(domains[key]).status)) && inScope ? data : null;
  };
  const macro = normalizeMacroLatest({
    as_of: id.asOf,
    trade_date: id.tradeDate,
    snapshot_id: id.snapshotId,
    run_id: id.runId,
    asset: "XAUUSD",
    status: "historical",
    source: "registered_research_snapshot",
    analysis_cutoff: id.asOf,
    indicators,
    inflation: domain("inflation"),
    growth: domain("growth"),
  });
  const causal = record(record(input.gold_workflow).macro_causal);
  const turns = record(record(causal.engines).turning_point);
  const bound =
    causal.snapshot_id === id.snapshotId &&
    sameResearchInstant(causal.as_of, id.asOf) &&
    sameResearchInstant(turns.as_of, id.asOf);
  const turn: Record<string, SavedTurn> = {};
  for (const key of ["US02Y", "US10Y", "US30Y"]) {
    const row = record(record(turns.tenors)[key]);
    if (bound && text(row.phase) && macro.indicators[key]?.value != null)
      turn[key] = {
        phase: text(row.phase),
        next: text(row.next_observation),
        invalidation: text(row.invalidation),
      };
  }
  return { macro, turn };
}

export async function fetchRatesEdition(id: EditionIdentity, signal: AbortSignal) {
  return projectRatesEdition(await fetchReportDetail(id.reportId, signal, "reader"), id);
}
