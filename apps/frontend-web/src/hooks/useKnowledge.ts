import { useCallback } from "react";
import { useQuery } from "@tanstack/react-query";
import { fetchKnowledgeView, KNOWLEDGE_TOPICS, KNOWLEDGE_STATUSES } from "@/adapters/knowledge";
import type { KnowledgeViewModel, KnowledgeTypeTab } from "@/types/knowledge";

interface UseKnowledgeOptions {
  search?: string;
  topic?: string;
  status?: string;
  typeTab?: KnowledgeTypeTab;
  selectedId?: string | null;
}

interface UseKnowledgeState {
  data: KnowledgeViewModel | null;
  isLoading: boolean;
  isError: boolean;
  error: Error | null;
  refetch: () => void;
  topics: typeof KNOWLEDGE_TOPICS;
  statuses: typeof KNOWLEDGE_STATUSES;
}

const KNOWLEDGE_STALE_MS = 60_000;

export function useKnowledge(options?: UseKnowledgeOptions): UseKnowledgeState {
  const search = options?.search ?? "";
  const topic = options?.topic ?? "全部主题";
  const status = options?.status ?? "全部状态";
  const typeTab = options?.typeTab ?? "all";
  const selectedId = options?.selectedId ?? null;

  const query = useQuery<KnowledgeViewModel, Error>({
    queryKey: ["knowledge", "view", { search, topic, status, typeTab, selectedId }],
    queryFn: ({ signal }) => fetchKnowledgeView(
      { search, topic, status, typeTab, selectedId },
      { signal },
    ),
    staleTime: KNOWLEDGE_STALE_MS,
    retry: false,
  });

  const queryRefetch = query.refetch;
  const refetch = useCallback(() => {
    void queryRefetch({ cancelRefetch: true });
  }, [queryRefetch]);

  const error = query.isFetching
    ? null
    : query.error
      ? (query.error instanceof Error ? query.error : new Error("加载知识库失败"))
      : null;

  return {
    data: query.data ?? null,
    isLoading: !query.data && (query.isPending || query.isFetching),
    isError: error !== null,
    error,
    refetch,
    topics: KNOWLEDGE_TOPICS,
    statuses: KNOWLEDGE_STATUSES,
  };
}

export default useKnowledge;
