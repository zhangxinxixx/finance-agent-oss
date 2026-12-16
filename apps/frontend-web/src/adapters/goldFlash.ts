import { fetchJson } from "@/adapters/apiClient";

interface GoldFlashWindow {
  start: string;
  end: string;
  open_price: number;
  end_price: number;
  change_pct: number;
  source: string;
}

export interface GoldFlashItem {
  id: string;
  title: string;
  original_title?: string;
  evidence_quote?: string;
  evidence_scope?: string;
  published_at: string;
  publisher: string;
  url: string;
  topic: string;
  analysis: string;
  verification: string;
  market_window: GoldFlashWindow | null;
}

export interface GoldFlashEdition {
  last_attempt?: { run_id: string; as_of: string; editor_status: "unavailable" };
  fomc?: FomcBrief | null;
  status: "available" | "empty" | "stale" | "partial" | "unavailable";
  run_id: string | null;
  as_of: string | null;
  editor_model?: string | null;
  editor_status: "ok" | "empty" | "unavailable" | "disabled" | null;
  sources: { name: string; status: string }[];
  items: GoldFlashItem[];
}

export function fetchGoldFlash(signal: AbortSignal) {
  return fetchJson<GoldFlashEdition>("/api/events/gold-briefs", { signal });
}

export interface FomcBrief {
  run_id: string;
  meeting_date: string;
  decision_at: string;
  press_at: string;
  as_of: string;
  calendar_url: string;
  phase: string;
  headline: string;
  assessment: string[];
  watch_points: string[];
  pricing: { status: string; source_as_of: string | null; bins: { target_low: number; target_high: number; probability: number }[] };
  scenarios: { label: string; condition: string; gold_channel: string; check: string }[];
  market: {
    observations: { key: string; label: string; value: number; unit: string; observed_at: string; source_url?: string }[];
    windows: { label: string; status: string; change_pct?: number }[];
    warnings: string[];
  };
  official: Record<string, { status: string; summary?: string; url?: string; quote?: string }>;
  latest_fedwatch_attempt?: {reason?: string} | null;
}
