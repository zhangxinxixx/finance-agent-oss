import { skipToken, useQuery } from "@tanstack/react-query";
import {
  fetchEventFlowEventImpact,
  fetchEventFlowMarketReaction,
} from "@/adapters/eventFlow";
import type {
  EventFlowEvidenceIdentity,
  EventFlowEdition,
  EventFlowImpactReadModel,
  EventFlowMarketReactionReadModel,
} from "@/types/event-flow";
import { resolveEventEvidenceIdentity } from "@/components/event-flow/eventEvidenceFormat";

export interface EventFlowEventEvidenceState {
  impact: EventFlowImpactReadModel | null;
  marketReaction: EventFlowMarketReactionReadModel | null;
  impactIdentity: EventFlowEvidenceIdentity;
  marketReactionIdentity: EventFlowEvidenceIdentity;
  impactLoading: boolean;
  marketReactionLoading: boolean;
  isLoading: boolean;
  impactError: Error | null;
  marketReactionError: Error | null;
  refetch: () => void;
}

// A failed refresh retains data in the query cache. Only the current successful
// response can supply evidence, independently for each endpoint.
function useEvidence<T extends { event_id: string | null }>(
  name: "impact" | "market-reaction",
  fetchEvidence: (id: string, init: RequestInit, edition?: EventFlowEdition) => Promise<T>,
  eventId: string | null,
  edition?: EventFlowEdition,
) {
  const result = useQuery({
    queryKey: ["event-flow", name, eventId, edition],
    queryFn: eventId ? ({ signal }) => fetchEvidence(eventId, { signal }, edition) : skipToken,
    staleTime: 60_000,
    retry: false,
  });
  const loading = Boolean(eventId) && (result.isPending || result.isFetching);
  const data = !loading && result.isSuccess ? result.data : null;
  const identity = resolveEventEvidenceIdentity(eventId, data?.event_id);
  const label = name === "impact" ? "影响分析" : "行情反应";
  return {
    data: identity === "mismatch" ? null : data,
    identity,
    loading,
    error: identity === "mismatch" ? new Error(`${label} event_id 与路由事件不一致：${data?.event_id}`)
      : loading ? null : result.error,
    refetch: result.refetch,
  };
}

export function useEventFlowEventEvidence(eventId: string | null, edition?: EventFlowEdition): EventFlowEventEvidenceState {
  const impact = useEvidence("impact", fetchEventFlowEventImpact, eventId, edition);
  const reaction = useEvidence("market-reaction", fetchEventFlowMarketReaction, eventId, edition);
  return {
    impact: impact.data,
    marketReaction: reaction.data,
    impactIdentity: impact.identity,
    marketReactionIdentity: reaction.identity,
    impactLoading: impact.loading,
    marketReactionLoading: reaction.loading,
    isLoading: impact.loading || reaction.loading,
    impactError: impact.error,
    marketReactionError: reaction.error,
    refetch() {
      if (!eventId) return;
      void impact.refetch();
      void reaction.refetch();
    },
  };
}

export default useEventFlowEventEvidence;
