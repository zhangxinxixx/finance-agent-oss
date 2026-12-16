import { useQuery } from "@tanstack/react-query";
import { fetchJson } from "@/adapters/apiClient";

interface AuditSummary {
  audit_id: string;
  model_requested: string | null;
  model_resolved: string | null;
  caller: string;
  status: string;
  prompt_char_count: number;
  response_char_count: number;
  latency_ms: number | null;
  created_at: string | null;
  run_id: string | null;
  report_id: string | null;
}

interface AuditList {
  audits: AuditSummary[];
  count: number;
  offset: number;
  limit: number;
}

export const auditPageSize = 50;

export function useLlmAudit(offset: number) {
  return useQuery({
    queryKey: ["llm-audit-summary", offset],
    queryFn: ({ signal }) => fetchJson<AuditList>(`/api/llm/audits?limit=${auditPageSize}&offset=${offset}`, { signal }),
    retry: false,
    staleTime: 0,
    gcTime: 0,
  });
}
