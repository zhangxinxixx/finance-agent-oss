import { useCallback } from "react";
import { useQuery } from "@tanstack/react-query";
import { fetchPlaybookRegistryView } from "@/adapters/playbooks";
import type { PlaybookRegistryViewModel } from "@/types/playbook";

interface UsePlaybooksState {
  data: PlaybookRegistryViewModel | null;
  isLoading: boolean;
  isError: boolean;
  error: Error | null;
  refetch: () => void;
}

const PLAYBOOKS_STALE_MS = 60_000;

export function usePlaybooks(selectedId?: string | null): UsePlaybooksState {
  const query = useQuery<PlaybookRegistryViewModel, Error>({
    queryKey: ["playbooks", "registry", selectedId ?? "__default__"],
    queryFn: ({ signal }) => fetchPlaybookRegistryView(selectedId, { signal }),
    staleTime: PLAYBOOKS_STALE_MS,
    retry: false,
  });

  const queryRefetch = query.refetch;
  const refetch = useCallback(() => {
    void queryRefetch({ cancelRefetch: true });
  }, [queryRefetch]);

  const error = query.isFetching
    ? null
    : query.error
      ? (query.error instanceof Error ? query.error : new Error("加载 Playbook 失败"))
      : null;

  return {
    data: query.data ?? null,
    isLoading: !query.data && (query.isPending || query.isFetching),
    isError: error !== null,
    error,
    refetch,
  };
}
