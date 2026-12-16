import { useQuery } from "@tanstack/react-query";
import { fedWatchHistoryKey } from "./researchQueryKeys";
import { fetchJson } from "@/adapters/apiClient";
import { useFedWatchReload, type FedWatchOfficialPolicy } from "./useFedWatch";

export interface FedWatchHistoryMeetingSummary {
  meeting_date: string;
  expected_rate_pct: number | null;
  expected_change_bp: number | null;
  prob_below_current_target?: number | null;
  prob_at_current_target?: number | null;
  prob_above_current_target?: number | null;
  cut_probability?: number | null;
  hold_probability?: number | null;
  hike_probability?: number | null;
}

export interface FedWatchHistoryItem {
  snapshot_id: string | null;
  as_of: string | null;
  source_as_of?: string | null;
  status: string;
  meeting_count?: number;
  official_policy?: FedWatchOfficialPolicy | null;
  next_meeting: FedWatchHistoryMeetingSummary | null;
  year_end: FedWatchHistoryMeetingSummary | null;
  repricing?: {
    status?: string | null;
    direction?: string | null;
    delta_1d_bp?: number | null;
    delta_1w_bp?: number | null;
    delta_1m_bp?: number | null;
  } | null;
}

export interface FedWatchHistoryState {
  items: FedWatchHistoryItem[];
  loading: boolean;
  error: boolean;
}

interface FedWatchHistoryResponse {
  as_of?: string | null;
  items?: FedWatchHistoryItem[];
  count?: number;
}

const compactHistoryKey = fedWatchHistoryKey(12, "compact");

export function useFedWatchHistory(enabled: boolean, reloadToken = 0): FedWatchHistoryState {
  const query = useQuery({
    queryKey: compactHistoryKey,
    staleTime: 0,
    subscribed: enabled,
    queryFn: ({ signal }) => fetchJson<FedWatchHistoryResponse>("/api/market/fedwatch/history?limit=12&view=compact", { signal }),
    select: (response) => Array.isArray(response.items) ? response.items : [],
    enabled,
    retry: false,
    refetchOnMount: "always",
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
  useFedWatchReload(compactHistoryKey, query.refetch, reloadToken, enabled);
  return { items: query.data ?? [], loading: enabled && query.isFetching, error: query.isError };
}
