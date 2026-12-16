export const marketHistoryKey = (timeframe: string, limit: number) =>
  ["market-monitor-history", timeframe, limit] as const;

export const fedWatchLatestKey = ["fedwatch", "latest"] as const;
export const fedWatchHistoryKey = (limit: number, view: "full" | "compact") =>
  ["fedwatch", "history", limit, view] as const;

// Detach disabled observers from live requests. Query cancels the transport
// when the last live observer leaves, even if frozen views remain mounted.
export const observedKey = (key: readonly unknown[], enabled: boolean) =>
  enabled ? key : [...key, "disabled"];
