import type { ResearchIdentity } from "@/types/research-identity";
const object = (value: unknown): Record<string, unknown> => value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
const text = (value: unknown): string | null => typeof value === "string" && value.trim() ? value : null;
// Validate new contract timestamps without deriving time or validity from the browser clock.
const timestamp = (value: unknown): string | null => {
  if (typeof value !== "string") return null;
  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d+)?(?:Z|[+-](\d{2}):(\d{2}))$/.exec(value);
  if (!match) return null;
  const [, year, month, day, hour, minute, second, offsetHour = "0", offsetMinute = "0"] = match;
  const daysInMonth = new Date(`${year}-${month}-01T00:00:00Z`);
  daysInMonth.setUTCMonth(daysInMonth.getUTCMonth() + 1, 0);
  if (+month < 1 || +month > 12 || +day < 1 || +day > daysInMonth.getUTCDate() ||
      +hour > 23 || +minute > 59 || +second > 59 || +offsetHour > 23 || +offsetMinute > 59 ||
      !Number.isFinite(Date.parse(value))) return null;
  return value;
};
const missingReasonFields = [
  "scope", "rule_version", "consumed_version", "provenance_manifest_id", "as_of", "valid_until",
  "observed_at", "published_at", "available_at", "ingested_at",
] as const;
const extensionFields = [
  "binding", "scope", "rule_version", "consumed_version", "provenance_manifest_id",
  "as_of", "valid_until", "time_metadata", "missing_reasons",
] as const;
export function normalizeResearchIdentity(value: unknown): ResearchIdentity | null {
  const raw = object(value);
  if (raw.schema_version !== "research_identity.v1") return null;
  const validity = object(raw.key_level_validity);
  const identity: ResearchIdentity = {
    schema_version: "research_identity.v1",
    report_id: text(raw.report_id), run_id: text(raw.run_id), snapshot_id: text(raw.snapshot_id),
    trade_date: text(raw.trade_date), research_version: text(raw.research_version),
    data_as_of: text(raw.data_as_of), generated_at: text(raw.generated_at),
    key_level_validity: {
      status: (["active", "expired", "unavailable", "historical"] as const).find(status => status === validity.status) ?? "unavailable",
      data_as_of: text(validity.data_as_of), valid_until: text(validity.valid_until),
      reason_codes: Array.isArray(validity.reason_codes) ? validity.reason_codes.filter((reason): reason is string => typeof reason === "string") : [],
    },
  };
  // Legacy consumers compare the selected identity exactly, including its JSON shape.
  // An explicitly supplied extension key opts into safe defaults for the extension.
  if (!extensionFields.some(field => Object.prototype.hasOwnProperty.call(raw, field))) return identity;
  const binding = object(raw.binding);
  const times = object(raw.time_metadata);
  const reasons = object(raw.missing_reasons);
  const missingReasons: ResearchIdentity["missing_reasons"] = {};
  for (const field of missingReasonFields) {
    const reason = text(reasons[field]);
    if (reason !== null) missingReasons[field] = reason;
  }
  return {
    ...identity,
    binding: {
      status: (["matched", "mismatched", "unavailable"] as const).find(status => status === binding.status) ?? "unavailable",
      reason_codes: Array.isArray(binding.reason_codes) ? binding.reason_codes.filter((reason): reason is string => text(reason) !== null) : [],
    },
    scope: text(raw.scope), rule_version: text(raw.rule_version), consumed_version: text(raw.consumed_version),
    provenance_manifest_id: text(raw.provenance_manifest_id),
    as_of: timestamp(raw.as_of), valid_until: timestamp(raw.valid_until),
    time_metadata: {
      observed_at: timestamp(times.observed_at), published_at: timestamp(times.published_at),
      available_at: timestamp(times.available_at), ingested_at: timestamp(times.ingested_at),
    },
    missing_reasons: missingReasons,
  };
}
