import { useQuery } from "@tanstack/react-query";
import { fetchDataIngestionData } from "@/adapters/dataIngestion";
import type { DataIngestionResponse } from "@/types/data-ingestion";

interface DataIngestionState {
  data: DataIngestionResponse | null;
  isLoading: boolean;
  isError: boolean;
  error: Error | null;
  refetch: () => void;
}

export function useDataIngestion(): DataIngestionState {
  const query = useQuery({
    queryKey: ["data-ingestion"],
    queryFn: ({ signal }) => fetchDataIngestionData(signal),
    retry: false,
  });

  return {
    data: query.isError ? null : query.data ?? null,
    isLoading: query.isLoading,
    isError: query.isError,
    error: query.error,
    refetch: () => { void query.refetch(); },
  };
}
