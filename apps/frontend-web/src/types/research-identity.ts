/** Backend-owned research timing and financial validity; never inferred from wall time. */
export interface ResearchIdentity {
  schema_version: "research_identity.v1";
  report_id: string | null;
  run_id: string | null;
  snapshot_id: string | null;
  trade_date: string | null;
  research_version: string | null;
  data_as_of: string | null;
  generated_at: string | null;
  /** Additive v1 metadata is optional so legacy object constructors remain valid. */
  binding?: {
    status: "matched" | "mismatched" | "unavailable";
    reason_codes: string[];
  };
  scope?: string | null;
  rule_version?: string | null;
  consumed_version?: string | null;
  /** Code/Skill provenance, independent of the consumed research data version. */
  provenance_manifest_id?: string | null;
  as_of?: string | null;
  valid_until?: string | null;
  time_metadata?: {
    observed_at: string | null;
    published_at: string | null;
    available_at: string | null;
    ingested_at: string | null;
  };
  missing_reasons?: Partial<Record<
    "scope" | "rule_version" | "consumed_version" | "provenance_manifest_id" |
    "as_of" | "valid_until" | "observed_at" | "published_at" | "available_at" | "ingested_at",
    string | null
  >>;
  key_level_validity: {
    status: "active" | "expired" | "unavailable" | "historical";
    data_as_of: string | null;
    valid_until: string | null;
    reason_codes: string[];
  };
}
