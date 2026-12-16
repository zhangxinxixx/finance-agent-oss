import { fetchJson } from "@/adapters/apiClient";
import type { XauusdStructureRead } from "@/types/xauusd-structure";

export interface XauusdStructureJob {
  job_id: string;
  status: string;
  interpret?: boolean;
  error?: string | null;
  notice?: string | null;
  inserted_events?: number | null;
  live_quote?: false;
  entry_permission: false;
}

export function fetchXauusdStructure(signal?: AbortSignal): Promise<XauusdStructureRead> {
  return signal
    ? fetchJson<XauusdStructureRead>("/api/xauusd-structure/latest?asset=XAUUSD", { signal })
    : fetchJson<XauusdStructureRead>("/api/xauusd-structure/latest?asset=XAUUSD");
}

export function fetchXauusdStructureJob(jobId: string): Promise<XauusdStructureJob> {
  return fetchJson<XauusdStructureJob>(`/api/xauusd-structure/jobs/${encodeURIComponent(jobId)}`);
}

export function replayXauusdStructure(sourceFamily: string): Promise<XauusdStructureJob> {
  return fetchJson<XauusdStructureJob>("/api/xauusd-structure/replay", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      source_family: sourceFamily,
      confirm: "replay_stored_bars",
      interpret: false,
    }),
  });
}

export function retryXauusdStructure(
  eventId: string,
  sourceFamily: string,
  evidenceHash?: string,
): Promise<XauusdStructureJob> {
  return fetchJson<XauusdStructureJob>("/api/xauusd-structure/replay", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      source_family: sourceFamily,
      confirm: "replay_stored_bars",
      interpret: true,
      event_id: eventId,
      evidence_hash: evidenceHash,
    }),
  });
}
