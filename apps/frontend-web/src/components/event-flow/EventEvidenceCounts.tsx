import { readEventEvidenceCounts, type EventEvidenceInput } from "@/components/event-flow/eventEvidenceCounts";

export function EventEvidenceCounts({ event }: { event: EventEvidenceInput }) {
  const counts = readEventEvidenceCounts(event);
  return (
    <span className="inline-flex flex-wrap items-baseline gap-x-3 gap-y-1">
      <span>独立来源 <strong className="fa-num">{counts.independentLabel}</strong></span>
      {counts.referenceLabel != null ? <span>引用 <strong className="fa-num">{counts.referenceLabel}</strong></span> : null}
      <span>转载 <strong className="fa-num">{counts.republicationLabel}</strong></span>
    </span>
  );
}
