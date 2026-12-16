import { useMutation, useQuery } from "@tanstack/react-query";
import { fetchJson } from "@/adapters/apiClient";

const sources = {
  coinglass: "coinglass_xau_futures",
  "gate-flow": "gate_xau_usdt_24h",
};

interface Reading<T> {
  snapshot: T | null;
  last_attempt: { status: string; run_id: string } | null;
}

/** Reads are local. Only a deliberate click sends one capture request to this source. */
export function useManualGoldSnapshot<T>(view: keyof typeof sources) {
  const source = sources[view];
  const saved = useQuery({
    queryKey: ["gold-perp", view],
    queryFn: ({ signal }) => fetchJson<Reading<T>>(`/api/market/gold-perp/${view}`, { signal }),
    retry: false,
  });
  const capture = useMutation({
    mutationFn: () => fetchJson<{ snapshot_id: string; inserted: number }>(`/api/ingestion/sources/${source}/capture`, {
      method: "POST", headers: { "X-Capture-Source": source },
    }),
    retry: false,
    onSettled: async () => { await saved.refetch(); },
  });
  return { saved, capture };
}
