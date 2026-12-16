/** Authoritative event evidence counts. Missing identity is not a derived max of refs and reprints. */
export interface EventEvidenceInput {
  independent_source_count?: number | null;
  reference_count?: number | null;
  republication_count?: number | null;
}

export interface EventEvidenceCounts {
  independentLabel: string;
  referenceLabel: string | null;
  republicationLabel: string;
}

function finiteCount(value: number | null | undefined): number | null {
  return typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : null;
}

export function readEventEvidenceCounts(event: EventEvidenceInput): EventEvidenceCounts {
  const independent = finiteCount(event.independent_source_count);
  const references = finiteCount(event.reference_count);
  const republications = finiteCount(event.republication_count);
  return {
    independentLabel: independent == null ? "待核" : String(independent),
    referenceLabel: references == null ? null : String(references),
    republicationLabel: republications == null ? "未知" : String(republications),
  };
}
