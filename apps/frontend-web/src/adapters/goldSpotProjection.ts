import type { GoldSpotProjection } from "@/types/gold-workspace";

const obj = (value: unknown): Record<string, unknown> => value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
const numeric = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value);
const text = (value: unknown): value is string => typeof value === "string" && Boolean(value.trim());
const time = (value: unknown): value is string => text(value) && /(?:Z|[+-]\d{2}:\d{2})$/.test(value) && Number.isFinite(Date.parse(value));

/** Validate transport and identity; pricing and validity decisions belong to the backend. */
export function normalizeGoldSpotProjection(value: unknown, research: Record<string, unknown>): GoldSpotProjection {
  const raw = obj(value);
  const reasons = Array.isArray(raw.reason_codes) ? raw.reason_codes.filter(text) : [];
  const empty = (reason: string): GoldSpotProjection => ({ schema_version: "gold_spot_projection.v1", status: "unavailable", levels: [], reason_codes: [...new Set([...reasons, reason])] });
  if (!value) return empty("projection_missing");
  if (raw.schema_version !== "gold_spot_projection.v1" || raw.coordinate !== "XAUUSD spot" || raw.unit !== "USD/oz"
    || raw.method !== "gc_minus_same_contract_basis.v1" || raw.basis_convention !== "GC-XAUUSD"
    || raw.execution_ready !== false || raw.publish_allowed !== false || !Array.isArray(raw.levels) || raw.levels.length > 24) return empty("projection_invalid");
  if (raw.status === "unavailable") return empty("projection_unavailable");
  if (!["available", "partial"].includes(String(raw.status)) || research.status !== "current" || !raw.levels.length) return empty("projection_identity_unverified");
  const levels: GoldSpotProjection["levels"] = [];
  for (const item of raw.levels) {
    const row = obj(item);
    if (!["report_id", "run_id", "snapshot_id"].every(key => text(research[key]) && row[key] === research[key])
      || row.coordinate !== "XAUUSD spot" || row.status !== "reference" || row.conditions_coordinate !== "GC futures"
      || !numeric(row.lower) || !numeric(row.upper) || row.lower <= 0 || row.upper < row.lower
      || (row.price !== null && (!numeric(row.price) || row.price < row.lower || row.price > row.upper))
      || !numeric(row.basis) || !time(row.basis_observed_at) || !time(row.valid_until)
      || !numeric(row.source_gc_lower) || !numeric(row.source_gc_upper) || row.source_gc_lower <= 0 || row.source_gc_upper < row.source_gc_lower
      || !numeric(row.gc_quote) || !numeric(row.spot_quote) || row.gc_quote <= 0 || row.spot_quote <= 0
      || !text(row.futures_contract) || !/^GC[FGHJKMNQUVXZ]20\d{2}$/.test(row.futures_contract)
      || !text(row.role) || !text(row.activation) || !text(row.invalidation)
      || !Array.isArray(row.source_refs) || row.source_refs.length < 3) return empty("projection_invalid");
    levels.push({ price: row.price as number | null, lower: row.lower, upper: row.upper, role: row.role,
      futures_contract: row.futures_contract, basis: row.basis, basis_observed_at: row.basis_observed_at, valid_until: row.valid_until,
      source_gc_lower: row.source_gc_lower, source_gc_upper: row.source_gc_upper, gc_quote: row.gc_quote, spot_quote: row.spot_quote,
      activation: row.activation, invalidation: row.invalidation, conditions_coordinate: "GC futures", source_refs: row.source_refs.map(obj) });
  }
  return { schema_version: "gold_spot_projection.v1", status: raw.status as "available" | "partial", levels, reason_codes: reasons };
}
