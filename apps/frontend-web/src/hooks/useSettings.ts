import { useQuery } from "@tanstack/react-query";
import { fetchSettingsData } from "@/adapters/settings";
import type { SettingsData } from "@/adapters/settings";

interface SettingsState {
  data: SettingsData | null;
  isLoading: boolean;
  isError: boolean;
  error: Error | null;
  dataUpdatedAt: number;
  refetch: () => void;
}

export function useSettings(): SettingsState {
  const query = useQuery({
    queryKey: ["settings-status"],
    queryFn: ({ signal }) => fetchSettingsData(signal),
    retry: false,
  });

  return {
    data: query.isError ? null : query.data ?? null,
    isLoading: query.isLoading,
    isError: query.isError,
    error: query.error,
    dataUpdatedAt: query.dataUpdatedAt,
    refetch: () => { void query.refetch(); },
  };
}
