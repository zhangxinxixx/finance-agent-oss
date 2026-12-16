import { skipToken, useQuery } from "@tanstack/react-query";
import { ApiError } from "@/adapters/apiClient";
import { CMEQualityMalformed, fetchCMEQuality, qualityIdentityKey } from "@/adapters/cmeQuality";
import type { CMEQualityIdentity, CMEQualityState } from "@/types/cme-quality";

export function useCMEQuality(identity: CMEQualityIdentity | null) {
  const key = qualityIdentityKey(identity);
  const queryKey = ["cme", "quality", key] as const;
  const read = useQuery({
    queryKey,
    queryFn: key && identity ? async ({ signal, client }): Promise<Omit<CMEQualityState, "isRefreshing">> => {
      try {
        const data = await fetchCMEQuality(identity, signal);
        return { data, status: data ? "available" : "empty", refreshFailed: false };
      } catch (error) {
        if (signal.aborted) throw error;
        const status = error instanceof CMEQualityMalformed ? "malformed" : error instanceof ApiError
          ? error.status === 404 ? "not_found" : error.status === 409 ? "conflict" : error.status === 503 ? "unavailable" : "error"
          : "error";
        return { data: null, status, refreshFailed: Boolean(client.getQueryData<CMEQualityState>(queryKey)?.data) };
      }
    } : skipToken,
    staleTime: 60_000,
    retry: false,
  });
  return {
    data: read.data?.data ?? null,
    status: read.data?.status ?? (key ? "loading" : "identity_missing"),
    isRefreshing: read.isFetching && Boolean(read.data?.data),
    refreshFailed: read.data?.refreshFailed ?? false,
    refetch: () => { if (key) void read.refetch(); },
  } satisfies CMEQualityState & { refetch: () => void };
}
