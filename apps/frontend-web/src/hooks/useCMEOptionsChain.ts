import { useQuery } from "@tanstack/react-query";
import { fetchCMEOptionsChain } from "@/adapters/cmeOptions";
import type { CMEOptionsChainParams } from "@/types/cme-options";

export function useCMEOptionsChain(params: CMEOptionsChainParams, enabled: boolean, snapshotId?: string | null) {
  const query = useQuery({
    queryKey: ["cme-options", "chain", snapshotId, params],
    queryFn: ({ signal }) => fetchCMEOptionsChain(params, { signal }),
    enabled,
    staleTime: 60_000,
    retry: false,
  });

  return {
    chainData: enabled && !query.isError ? query.data ?? null : null,
    chainLoading: enabled && query.isFetching,
  };
}
