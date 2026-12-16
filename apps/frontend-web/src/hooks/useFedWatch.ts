import { useEffect, useRef } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchMacroFedWatchLatest } from "@/adapters/macroDetail";
import { fedWatchLatestKey } from "./researchQueryKeys";

export interface FedWatchBin {
  target_low: number;
  target_high: number;
  probability: number;
  policy_classification?: string | null;
}

export interface FedWatchBinDelta {
  target_low: number;
  target_high: number;
  delta_pp: number;
}

export interface FedWatchComparison {
  expected_rate_delta_bp: number | null;
  comparison_source_as_of?: string | null;
  elapsed_calendar_days?: number | null;
  cut_probability_delta_pp?: number | null;
  hold_probability_delta_pp?: number | null;
  hike_probability_delta_pp?: number | null;
  prob_below_current_target_delta_pp?: number | null;
  prob_at_current_target_delta_pp?: number | null;
  prob_above_current_target_delta_pp?: number | null;
  bin_probability_deltas_pp?: FedWatchBinDelta[];
}

export interface FedWatchMeeting {
  meeting_date: string;
  source_as_of?: string | null;
  contract_refs?: string[];
  expected_rate_pct: number | null;
  expected_change_bp: number | null;
  equivalent_cumulative_25bp?: number | null;
  expected_cuts_25bp?: number | null;
  expected_hikes_25bp?: number | null;
  cut_probability: number | null;
  hold_probability: number | null;
  hike_probability: number | null;
  prob_below_current_target?: number | null;
  prob_at_current_target?: number | null;
  prob_above_current_target?: number | null;
  comparisons: Record<string, FedWatchComparison | undefined>;
  bins: FedWatchBin[];
}

export interface FedWatchOfficialPolicy {
  status?: string;
  reason?: string | null;
  lower: number | null;
  upper: number | null;
  midpoint: number | null;
  rate_unit?: string;
  effective_at?: string | null;
  published_at?: string | null;
}

export interface FedWatchView {
  snapshot_id: string | null;
  as_of: string | null;
  evaluated_at?: string | null;
  status?: string;
  coverage_status?: string;
  official_policy?: FedWatchOfficialPolicy | null;
  source_health: {
    status: string;
    reason?: string | null;
    actionable?: boolean;
    age_seconds?: number | null;
    freshness_seconds?: number | null;
    allowed_staleness_seconds?: number | null;
    collected_at?: string | null;
    source_as_of?: string | null;
  };
  quality_summary?: Record<string, unknown> | null;
  next_meeting: FedWatchMeeting | null;
  year_end: FedWatchMeeting | null;
  repricing: {
    status?: string | null;
    reason?: string | null;
    direction: string | null;
    strength: string | null;
    score?: number | null;
    delta_1d_bp?: number | null;
    delta_1w_bp?: number | null;
    delta_1m_bp?: number | null;
    path_pattern?: string | null;
    meeting_focus?: string | null;
  } | null;
  latest_attempt?: Record<string, unknown> | null;
  source_refs?: Array<Record<string, unknown>>;
  factor: {
    official_policy?: FedWatchOfficialPolicy | null;
    market_implied_path: { meetings: FedWatchMeeting[] };
  } | null;
}

// A changed token supersedes even the first in-flight read. Query's default
// refetch shares that first promise until the cache has received data.
export function useFedWatchReload(
  key: readonly unknown[], refetch: () => Promise<unknown>, reloadToken: number, enabled: boolean, poll = false,
) {
  const client = useQueryClient();
  const previousToken = useRef(reloadToken);
  useEffect(() => {
    const refresh = () => {
      const state = client.getQueryState(key);
      if (state?.fetchStatus === "fetching" && state.data === undefined) {
        void client.cancelQueries({ queryKey: key, exact: true });
      }
      void refetch();
    };
    if (enabled && previousToken.current !== reloadToken) refresh();
    previousToken.current = reloadToken;
    if (enabled && poll) {
      const interval = window.setInterval(refresh, 60_000);
      return () => window.clearInterval(interval);
    }
  }, [client, key, refetch, reloadToken, enabled, poll]);
}

export function useFedWatch(reloadToken = 0) {
  const query = useQuery({
    queryKey: fedWatchLatestKey,
    queryFn: ({ signal }) => fetchMacroFedWatchLatest(signal),
    staleTime: 60_000,
    retry: false,
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
  });
  useFedWatchReload(fedWatchLatestKey, query.refetch, reloadToken, true, true);
  return { data: query.data ?? null, error: !query.isFetching && query.isError, loading: query.isFetching || query.isPending };
}
