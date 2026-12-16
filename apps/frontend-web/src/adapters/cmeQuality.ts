import { fetchJson } from "@/adapters/apiClient";
import type { CMEQualityContextV1, CMEQualityIdentity, CMEQualityPhase } from "@/types/cme-quality";

export class CMEQualityMalformed extends Error {}
// Same explicit Beijing-time presentation as the research brief; dates stay dates.
export function formatQualityTime(value: string | null): string {
  if (value === null) return "未知";
  return new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Shanghai", year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false }).format(new Date(value)) + " 北京时间";
}
const invalid = (): never => { throw new CMEQualityMalformed("质量记录格式或绑定不匹配，质量未知。"); };
function object(v: unknown): Record<string, unknown> { return v !== null && typeof v === "object" && !Array.isArray(v) ? v as Record<string, unknown> : invalid(); }
function string(v: unknown): string { return typeof v === "string" && v.length > 0 ? v : invalid(); }
function one(v: unknown, values: readonly unknown[]) { if (!values.includes(v)) invalid(); }
function nullable(v: unknown, check: (v: unknown) => unknown) { if (v !== null) check(v); }
function array(v: unknown, check: (v: unknown) => unknown) { if (!Array.isArray(v)) return invalid(); v.forEach(check); }
function number(v: unknown) { if (typeof v !== "number" || !Number.isFinite(v)) invalid(); }
function integer(v: unknown) { number(v); if (!Number.isSafeInteger(v)) invalid(); }
export function qualityDate(v: unknown): string {
  const s = string(v);
  if (!/^\d{4}-\d{2}-\d{2}$/.test(s) || s.startsWith("0000") || !Number.isFinite(Date.parse(s)) || new Date(s).toISOString().slice(0, 10) !== s) invalid();
  return s;
}
function time(v: unknown) {
  const s = string(v);
  if (!/^\d{4}-\d{2}-\d{2}T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d+)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)$/.test(s) || !Number.isFinite(Date.parse(s))) invalid();
  qualityDate(s.slice(0, 10));
}
function phase(v: unknown): CMEQualityPhase { return v === "PRELIM" ? "PRELIMINARY" : v === "PRELIMINARY" || v === "FINAL" ? v : invalid(); }
export function qualityIdentityKey(identity: CMEQualityIdentity | null): string | null {
  if (!identity) return null;
  try {
    string(identity.snapshot_id);
    if (identity.snapshot_id !== identity.snapshot_id.trim()) return null;
    qualityDate(identity.trade_date); one(identity.record_kind, ["research", "observation"]);
    return JSON.stringify([identity.snapshot_id, identity.trade_date, identity.record_kind]);
  } catch { return null; }
}
// Validate saved JSON transport, including audit dates/numeric inputs; never recompute it.
function json(v: unknown, key = ""): void {
  if (v === null) return;
  if (key.endsWith("_date")) { qualityDate(v); return; }
  if (key.endsWith("_at")) { time(v); return; }
  if (["T", "F", "F_min", "F_max", "F_mean", "F_median", "F_std", "F_pairs_used", "discount_factor", "discount_rate", "f_value", "proxy_gex_share", "shape_proxy_oi_total"].includes(key) || /(?:^|_)(?:rows|coverage)$/.test(key) && typeof v !== "object") { number(v); return; }
  if (key.endsWith("rows_by_expiry") || key === "total_open_interest") { Object.values(object(v)).forEach(number); return; }
  if (typeof v === "number") { number(v); return; }
  if (typeof v === "string" || typeof v === "boolean") return;
  if (Array.isArray(v)) { v.forEach(item => json(item)); return; }
  Object.entries(object(v)).forEach(([k, item]) => json(item, k));
}
const availability = (v: unknown) => one(v, ["provided", "not_provided"]);
const strings = (v: Record<string, unknown>, keys: string[]) => keys.forEach(k => string(v[k]));
const optionalStrings = (v: Record<string, unknown>, keys: string[]) => keys.forEach(k => nullable(v[k], string));
const times = (v: Record<string, unknown>, keys: string[]) => keys.forEach(k => nullable(v[k], time));
export function decodeCMEQuality(raw: unknown, identity: CMEQualityIdentity): CMEQualityContextV1 {
  if (!qualityIdentityKey(identity)) invalid();
  const v = object(raw), scope = object(v.scope);
  if (v.schema_version !== "cme_quality_context.v1" || v.snapshot_id !== identity.snapshot_id || v.trade_date !== identity.trade_date || v.record_kind !== identity.record_kind ||
      scope.namespace !== "cme" || scope.asset !== "XAUUSD" || scope.domain !== "options" || scope.product_code !== "OG" || v.current_eligibility !== "not_evaluated" || v.execution_permission !== false) invalid();
  const p = phase(v.source_phase);
  qualityDate(v.trade_date);
  array(v.sources, item => {
    const s = object(item); one(s.role, [identity.record_kind === "research" ? "current" : "observation"]);
    qualityDate(s.trade_date); qualityDate(s.report_date);
    if (s.trade_date !== v.trade_date || phase(s.source_phase) !== p) invalid();
    optionalStrings(s, ["binding_id", "evidence_id", "source_raw_id", "raw_sha256", "selection_fingerprint"]);
    nullable(s.source_generation, integer); times(s, ["retrieved_at", "available_at", "input_known_at", "persisted_at"]);
  });
  if (!(v.sources as unknown[]).length) invalid();
  // A child may only name the binding/evidence pair carried by this response.
  // Independent membership tests would incorrectly accept crossed source pairs.
  const sourcePairs = new Set((v.sources as Record<string, unknown>[])
    .filter(s => s.binding_id !== null && s.evidence_id !== null)
    .map(s => JSON.stringify([s.binding_id, s.evidence_id])));
  const checkIds = new Set<string>();
  const checkRows = new Set<string>();
  const total = object(v.total); availability(total.availability); one(total.reason, ["stored_binding_checks", "binding_not_provided"]);
  array(total.checks, item => {
    const c = object(item); strings(c, ["check_id", "binding_id", "evidence_id", "scope", "expiry", "total_role", "field_code"]);
    const checkId = c.check_id as string;
    const row = JSON.stringify([c.binding_id, c.evidence_id, c.scope, c.expiry, c.side, c.total_role, c.field_code]);
    if (!sourcePairs.has(JSON.stringify([c.binding_id, c.evidence_id])) || checkIds.has(checkId) || checkRows.has(row)) invalid();
    checkIds.add(checkId); checkRows.add(row);
    one(c.side, ["CALL", "PUT"]); one(c.status, ["pass", "fail", "unknown"]);
    ["expected", "actual", "diff"].forEach(k => nullable(c[k], integer)); nullable(c.reason, string); time(c.recorded_at);
  });
  if (total.availability === "not_provided" && ((total.checks as unknown[]).length || total.reason !== "binding_not_provided")) invalid();
  if (total.availability === "provided" && total.reason !== "stored_binding_checks") invalid();
  const expiry = object(v.expiry); availability(expiry.availability);
  nullable(expiry.expiry_selection, item => { object(item); json(item); });
  if (v.selected_oi_scope != null) {
    const oi = object(v.selected_oi_scope);
    const months = object(expiry.expiry_selection).selected_expiries;
    array(oi.expiries, string);
    if (identity.record_kind !== "research" || total.availability !== "provided" ||
        !Array.isArray(months) || !months.length || JSON.stringify(months) !== JSON.stringify(oi.expiries)) invalid();
    const contracts = (n: unknown) => { integer(n); if ((n as number) < 0) invalid(); };
    contracts(oi.bulletin_oi);
    nullable(oi.research_oi, contracts);
    nullable(oi.outside_band_oi, contracts);
  }
  array(expiry.inputs, item => {
    const e = object(item); string(e.expiry_code); nullable(e.expiry_date, qualityDate); nullable(e.reference_trade_date, qualityDate);
    optionalStrings(e, ["expiry_source", "expiry_confidence"]); nullable(e.time_to_expiry_years, number); one(e.input_status, ["recorded", "not_provided"]);
  });
  const model = object(v.model); availability(model.availability);
  if (identity.record_kind === "observation" && model.availability !== "not_provided") invalid();
  if (model.availability === "provided" && model.result_id !== identity.snapshot_id) invalid();
  if (model.availability === "not_provided" && ["result_id", "status", "quality_status", "schema_version", "algorithm_version", "source_phase", "computed_at", "input_known_at", "persisted_at", "recorded_conventions", "black76_audit"].some(k => model[k] !== null)) invalid();
  optionalStrings(model, ["result_id", "status", "schema_version", "algorithm_version"]);
  nullable(model.quality_status, item => one(item, ["pass", "fail", "unknown"]));
  nullable(model.source_phase, item => { if (phase(item) !== p) invalid(); });
  times(model, ["computed_at", "input_known_at", "persisted_at"]);
  ["recorded_conventions", "black76_audit"].forEach(k => nullable(model[k], item => { object(item); json(item); }));
  if (model.model_qualification !== "not_provided") invalid();
  const t = object(v.times); array(t.source_available_at, time);
  times(t, ["result_computed_at", "result_persisted_at", "document_generated_at", "document_persisted_at"]);
  return { ...v, source_phase: p, sources: (v.sources as Record<string, unknown>[]).map(s => ({ ...s, source_phase: phase(s.source_phase) })),
    model: { ...model, source_phase: model.source_phase === null ? null : phase(model.source_phase) } } as CMEQualityContextV1;
}
export async function fetchCMEQuality(identity: CMEQualityIdentity, signal?: AbortSignal): Promise<CMEQualityContextV1 | null> {
  if (!qualityIdentityKey(identity)) invalid();
  const query = new URLSearchParams({ date: identity.trade_date, snapshot_id: identity.snapshot_id, record_kind: identity.record_kind });
  const raw = await fetchJson<unknown>(`/api/options/quality?${query}`, { method: "GET", signal });
  return raw === null ? null : decodeCMEQuality(raw, identity);
}
