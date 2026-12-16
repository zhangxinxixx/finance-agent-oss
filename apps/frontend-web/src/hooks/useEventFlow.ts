import { useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchEventFlowView } from "@/adapters/eventFlow";
import type { EventFlowEdition, EventFlowViewModel } from "@/types/event-flow";

interface EventFlowState {
  data: EventFlowViewModel | null;
  isLoading: boolean;
  isError: boolean;
  error: Error | null;
  refetch: () => void;
}

const overviewKey = (edition?: EventFlowEdition) => ["event-flow", "overview-with-report-inputs", edition];

export function useEventFlow(enabled = true, edition?: EventFlowEdition): EventFlowState {
  const client = useQueryClient();
  // A detail link adds the exact cutoff returned by the archived list. Never
  // seed it from the latest feed, which can include newer supplementary data.
  const archived = edition?.date && edition.run_id && edition.as_of
    ? client.getQueryState<EventFlowViewModel>(overviewKey({ date: edition.date, run_id: edition.run_id }))
    : undefined;
  const matching = archived?.status === "success" && archived.fetchStatus === "idle"
    && !archived.isInvalidated && archived.data?.edition?.as_of === edition?.as_of;
  const query = useQuery({
    queryKey: overviewKey(edition),
    queryFn: ({ signal }) => fetchEventFlowView(signal, edition),
    initialData: matching ? archived.data : undefined,
    initialDataUpdatedAt: matching ? archived.dataUpdatedAt : undefined,
    enabled,
    retry: false,
  });
  // Event detail consumers must not attach the previous result to a pending or failed refresh.
  return {
    data: query.isFetching || query.isError ? null : query.data ?? null,
    isLoading: enabled && (query.isFetching || query.isPending),
    isError: !query.isFetching && query.isError,
    error: query.isFetching ? null : query.error,
    refetch: () => { void query.refetch(); },
  };
}

export default useEventFlow;
