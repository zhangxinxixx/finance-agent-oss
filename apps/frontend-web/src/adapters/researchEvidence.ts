import type { NormalizedResearchEvidence, ResearchEvidenceProjection } from '@/types/research-evidence';

const quality = ['passed', 'partial', 'failed', 'unknown'];
const eligibility = ['eligible', 'ineligible', 'unknown', 'unavailable', 'historical', 'expired'];
const lifecycle = ['current', 'historical', 'expired', 'invalidated', 'unknown'];
const impacts = ['bullish', 'bearish', 'mixed', 'unknown'];
const responses = ['confirmed', 'not_realized', 'contradicted', 'mixed', 'unknown'];
const record = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v);
const id = (v: unknown): v is string => typeof v === 'string' && !!v && v.trim() === v;
const text = (v: unknown) => v === null || id(v);
const one = (v: unknown, values: string[]) => typeof v === 'string' && values.includes(v);
const list = (v: unknown, test: (v: unknown) => boolean): v is unknown[] => Array.isArray(v) && Array.from(v).every(test);
const strings = (v: unknown) => list(v, id);
const unique = (rows: unknown[], key: string) => new Set(rows.map(row => (row as Record<string, unknown>)[key])).size === rows.length;
// Syntax only: no wall clock, TTL, price or dependency eligibility computation.
export const validResearchTimestamp = (v: unknown): v is string => {
  if (typeof v !== 'string') return false;
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d+)?(?:Z|[+-](\d{2}):(\d{2}))$/.exec(v);
  if (!match) return false;
  const [, year, month, day, hour, minute, second, offsetHour = '0', offsetMinute = '0'] = match;
  const y = Number(year), m = Number(month), d = Number(day);
  const leap = y % 4 === 0 && (y % 100 !== 0 || y % 400 === 0);
  const days = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
  return y >= 1 && m >= 1 && m <= 12 && d >= 1 && d <= days[m - 1]
    && +hour <= 23 && +minute <= 59 && +second <= 59 && +offsetHour <= 23 && +offsetMinute <= 59;
};
const time = validResearchTimestamp;
const nullableTime = (v: unknown) => v === null || time(v);
const binding = (v: unknown) => record(v) && ['run_id', 'snapshot_id', 'research_version', 'rule_version', 'scope'].every(k => id(v[k])) && time(v.as_of) && time(v.valid_until);
const dependency = (v: unknown) => record(v) && id(v.evidence_id) && one(v.requirement, ['required', 'optional']);
const reference = (v: unknown) => record(v) && ['reference_id', 'source_id', 'source_version'].every(k => id(v[k])) && text(v.locator);
function evidence(v: unknown): boolean {
  return record(v) && ['evidence_id', 'source_id', 'source_version'].every(k => id(v[k]))
    && ['observed_at', 'published_at', 'available_at', 'ingested_at'].every(k => nullableTime(v[k]))
    && ['observation_period', 'unit', 'comparison_window', 'raw_quality_status', 'missing_reason'].every(k => text(v[k]))
    && strings(v.applicable_horizons) && new Set(v.applicable_horizons).size === v.applicable_horizons.length
    && one(v.quality_status, quality) && one(v.eligibility, eligibility)
    && list(v.source_refs, reference) && unique(v.source_refs, 'reference_id');
}
function conclusion(v: unknown): boolean {
  if (!record(v) || !id(v.conclusion_id) || !id(v.impact_horizon)
    || !['judgment', 'raw_quality_status', 'impact_mechanism', 'next_verification'].every(k => text(v[k]))
    || !one(v.quality_status, quality) || !one(v.stored_eligibility, eligibility) || !one(v.validity_status, lifecycle)
    || !one(v.stored_impact_label, impacts) || !one(v.effective_impact_label, [...impacts, 'unavailable'])
    || !one(v.price_response, responses) || typeof v.display_eligible !== 'boolean' || v.execution_allowed !== false
    || !['counterevidence', 'block_reason_codes', 'warning_reason_codes'].every(k => strings(v[k]))
    || !list(v.dependencies, dependency) || !v.dependencies.length || !unique(v.dependencies, 'evidence_id')) return false;
  // Reject contradictory transport assertions; do not rerun backend qualification.
  return v.display_eligible
    ? v.quality_status === 'passed' && v.stored_eligibility === 'eligible' && v.validity_status === 'current'
      && v.stored_impact_label !== 'unknown' && v.effective_impact_label === v.stored_impact_label
      && (v.block_reason_codes as string[]).length === 0
    : v.effective_impact_label === 'unavailable';
}
function unavailable(): NormalizedResearchEvidence {
  return { channel: 'saved_research_projection', schema_parsed: false, projection: {
    schema_version: 'research_evidence_projection.v1', status: 'unavailable', binding_status: 'unavailable',
    selected_identity: null, evaluation_at: null, collection_status: null, reason_codes: ['invalid_projection_transport'],
    evidence: [], conclusions: [], source_verification: 'not_performed', execution_allowed: false,
  } };
}
/** Validate transport and optionally exact caller binding. Never upgrade stored eligibility. */
export function normalizeResearchEvidenceProjection(value: unknown, selectedIdentity?: unknown): NormalizedResearchEvidence {
  if (!record(value) || value.schema_version !== 'research_evidence_projection.v1'
    || !one(value.status, ['available', 'mismatched', 'unavailable'])
    || !one(value.binding_status, ['matched', 'mismatched', 'unavailable'])
    || !(value.selected_identity === null || binding(value.selected_identity))
    || !nullableTime(value.evaluation_at) || !(value.collection_status === null || one(value.collection_status, lifecycle))
    || !strings(value.reason_codes) || value.source_verification !== 'not_performed' || value.execution_allowed !== false
    || !list(value.evidence, evidence) || !unique(value.evidence, 'evidence_id')
    || !list(value.conclusions, conclusion) || !unique(value.conclusions, 'conclusion_id')) return unavailable();
  if (selectedIdentity !== undefined && (!binding(selectedIdentity) || !record(value.selected_identity)
    || !Object.keys(selectedIdentity as object).every(k => (selectedIdentity as Record<string, unknown>)[k] === (value.selected_identity as Record<string, unknown>)[k]))) return unavailable();
  if (value.status === 'available') {
    if (value.binding_status !== 'matched' || !binding(value.selected_identity) || !one(value.collection_status, lifecycle)
      || !value.evidence.length || !value.conclusions.length) return unavailable();
    if (value.conclusions.some(row => (row as Record<string, unknown>).display_eligible === true)
      && (value.collection_status !== 'current' || !time(value.evaluation_at) || value.reason_codes.length)) return unavailable();
    // A display assertion without its declared required records is contradictory
    // transport. Do not calculate eligibility or re-evaluate evidence timestamps.
    const evidenceIds = new Set((value.evidence as ResearchEvidenceProjection['evidence']).map(row => row.evidence_id));
    if ((value.conclusions as ResearchEvidenceProjection['conclusions']).some(row => row.display_eligible
      && (!row.dependencies.some(dep => dep.requirement === 'required')
        || row.dependencies.some(dep => dep.requirement === 'required' && !evidenceIds.has(dep.evidence_id))))) return unavailable();
  } else if (value.binding_status !== value.status || value.evidence.length || value.conclusions.length) return unavailable();
  // Reference IDs are transport identities; conflicting identities are structural damage.
  const references = new Map<string, string>();
  for (const row of value.evidence as unknown as ResearchEvidenceProjection['evidence']) {
    for (const ref of row.source_refs) {
      const identity = JSON.stringify([ref.source_id, ref.source_version, ref.locator]);
      if (references.has(ref.reference_id) && references.get(ref.reference_id) !== identity) return unavailable();
      references.set(ref.reference_id, identity);
    }
  }
  // Clone the transport: neither caller mutation nor rendering can change its input.
  try {
    return { channel: 'saved_research_projection', schema_parsed: true, projection: JSON.parse(JSON.stringify(value)) as ResearchEvidenceProjection };
  } catch { return unavailable(); }
}
