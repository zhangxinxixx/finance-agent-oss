import { useCallback, useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { fetchLiveStrategy } from "@/adapters/liveStrategy";
import type { LiveStrategyResponse } from "@/types/live-strategy";

const DEFAULT_LIVE_STRATEGY_REFRESH_MS = 30_000;
const MIN_LIVE_STRATEGY_REFRESH_MS = 30_000;
const MAX_LIVE_STRATEGY_REFRESH_MS = 60_000;
const MAX_BACKOFF_MS = 5 * 60_000;
const FRESHNESS_TICK_MS = 5_000;

export interface LiveStrategyRefetchOptions {
  /** Force a read after a completed analysis instead of reusing an older flight. */
  force?: boolean;
  /** Validate a fresh DTO before allowing it to replace the visible result. */
  accept?: (data: LiveStrategyResponse) => boolean | Promise<boolean>;
}

export function getLiveStrategyRefreshMs(value: unknown = import.meta.env.VITE_LIVE_STRATEGY_REFRESH_MS): number {
  const configured = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(configured)) return DEFAULT_LIVE_STRATEGY_REFRESH_MS;
  return Math.min(MAX_LIVE_STRATEGY_REFRESH_MS, Math.max(MIN_LIVE_STRATEGY_REFRESH_MS, configured));
}

export interface LiveStrategyState {
  data: LiveStrategyResponse | null;
  isLoading: boolean;
  isError: boolean;
  error: Error | null;
  /** Server-aligned render clock used by the presentation freshness gate. */
  now: number;
  refreshMs: number;
  refetch: () => Promise<LiveStrategyResponse | null>;
  forceRefetch: (options?: Omit<LiveStrategyRefetchOptions, "force">) => Promise<LiveStrategyResponse | null>;
}

interface PendingRequest {
  id: number;
  promise: Promise<LiveStrategyResponse | null>;
  controller: AbortController;
}

function requestWasAborted(error: unknown, controller: AbortController): boolean {
  if (controller.signal.aborted) return true;
  return error instanceof Error && /aborted|cancelled|canceled|取消/i.test(error.message);
}

function parseExplicitTimestamp(value: unknown): number | null {
  if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?(?:Z|[+-]\d{2}:?\d{2})$/i.test(value.trim())) return null;
  const parsed = Date.parse(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function responseServerTime(data: LiveStrategyResponse): number | null {
  const quality = data.data_quality && typeof data.data_quality === "object" ? data.data_quality as Record<string, unknown> : {};
  const gate = quality.canonical_candle && typeof quality.canonical_candle === "object"
    ? quality.canonical_candle as Record<string, unknown>
    : {};
  // The API's `updated_at` is the server read timestamp when it does not
  // expose a dedicated clock field.  It is only used to align the local
  // freshness clock here; page identity/cutoff copy keeps using its explicit
  // research fields.
  return parseExplicitTimestamp(gate.server_time ?? quality.server_time ?? data.updated_at);
}

export function useLiveStrategy(asset: "XAUUSD" | null = "XAUUSD"): LiveStrategyState {
  const cache = useQueryClient();
  const refreshMs = getLiveStrategyRefreshMs();
  type StoredLive = { data: LiveStrategyResponse; clockOffset: number };
  const stored = asset ? cache.getQueryState<StoredLive>(["live-strategy", asset]) : undefined;
  const recent = stored && Date.now() - stored.dataUpdatedAt < refreshMs ? stored.data : undefined;
  const [data, setData] = useState<LiveStrategyResponse | null>(() => recent?.data ?? null);
  const [isLoading, setIsLoading] = useState(!recent && !!asset);
  const [error, setError] = useState<Error | null>(null);
  const [now, setNow] = useState(() => Date.now() + (recent?.clockOffset ?? 0));

  const assetRef = useRef(asset);
  const mountedRef = useRef(false);
  const dataRef = useRef<LiveStrategyResponse | null>(null);
  const pendingRef = useRef<PendingRequest | null>(null);
  const requestIdRef = useRef(0);
  const serverClockOffsetRef = useRef(0);
  const timerRef = useRef<number | undefined>(undefined);
  const failureAttemptRef = useRef(0);
  const scheduleRef = useRef<() => void>(() => undefined);
  assetRef.current = asset;

  const clearSchedule = useCallback(() => {
    if (timerRef.current !== undefined && typeof window !== "undefined") {
      window.clearTimeout(timerRef.current);
    }
    timerRef.current = undefined;
  }, []);

  const scheduleNext = useCallback((delay = refreshMs) => {
    clearSchedule();
    if (!mountedRef.current || !assetRef.current || typeof window === "undefined" || typeof window.setTimeout !== "function") return;
    if (typeof document !== "undefined" && document.visibilityState === "hidden") return;
    const backoff = failureAttemptRef.current > 0
      ? Math.min(MAX_BACKOFF_MS, refreshMs * (2 ** Math.min(failureAttemptRef.current, 4)))
      : delay;
    timerRef.current = window.setTimeout(() => {
      timerRef.current = undefined;
      if (!mountedRef.current || !assetRef.current) return;
      if (typeof document !== "undefined" && document.visibilityState === "hidden") return;
      void load({ force: false });
    }, backoff);
  }, [clearSchedule, refreshMs]);

  const load = useCallback(async ({ force = false, accept }: LiveStrategyRefetchOptions = {}): Promise<LiveStrategyResponse | null> => {
    const targetAsset = assetRef.current;
    if (!targetAsset || !mountedRef.current) return null;
    const existing = pendingRef.current;
    if (existing && !force) return existing.promise;
    if (existing && force) {
      requestIdRef.current += 1;
      existing.controller.abort("superseded by a forced read");
      pendingRef.current = null;
    }
    clearSchedule();
    const controller = new AbortController();
    const requestId = ++requestIdRef.current;
    setIsLoading(true);
    setError(null);
    const promise = fetchLiveStrategy(targetAsset, { signal: controller.signal })
      .then(async (nextData) => {
        if (!mountedRef.current || assetRef.current !== targetAsset || requestIdRef.current !== requestId) return null;
        const accepted = accept ? await accept(nextData) : true;
        if (!mountedRef.current || assetRef.current !== targetAsset || requestIdRef.current !== requestId) return null;
        if (!accepted) {
          throw new Error("新策略结果身份未通过核验，保留上次结果供复盘。");
        }
        dataRef.current = nextData;
        setData(nextData);
        const serverTime = responseServerTime(nextData);
        if (serverTime !== null) {
          serverClockOffsetRef.current = serverTime - Date.now();
          setNow(Date.now() + serverClockOffsetRef.current);
        }
        cache.setQueryData<StoredLive>(["live-strategy", targetAsset], { data: nextData, clockOffset: serverClockOffsetRef.current });
        setError(null);
        failureAttemptRef.current = 0;
        return nextData;
      })
      .catch((cause) => {
        if (requestWasAborted(cause, controller)) return null;
        if (!mountedRef.current || assetRef.current !== targetAsset || requestIdRef.current !== requestId) return null;
        const nextError = cause instanceof Error ? cause : new Error("加载实时策略数据失败");
        cache.removeQueries({ queryKey: ["live-strategy", targetAsset], exact: true });
        setError(nextError);
        failureAttemptRef.current += 1;
        // Keep the last accepted DTO visible while the next read backs off.
        return null;
      })
      .finally(() => {
        if (!mountedRef.current || assetRef.current !== targetAsset || requestIdRef.current !== requestId) return;
        pendingRef.current = null;
        setIsLoading(false);
        scheduleRef.current();
      });
    pendingRef.current = { id: requestId, promise, controller };
    return promise;
  }, [cache, clearSchedule]);

  // `scheduleNext` calls `load`, while `load` schedules through this ref.  The
  // ref avoids recreating the request function and restarting the timer every
  // time the freshness clock re-renders the page.
  scheduleRef.current = scheduleNext;

  useEffect(() => {
    mountedRef.current = true;
    requestIdRef.current += 1;
    assetRef.current = asset;
    clearSchedule();
    failureAttemptRef.current = 0;
    serverClockOffsetRef.current = 0;
    setNow(Date.now());
    if (!asset) {
      if (pendingRef.current) pendingRef.current.controller.abort("asset changed");
      pendingRef.current = null;
      dataRef.current = null;
      setData(null);
      setIsLoading(false);
      setError(null);
      return () => {
        mountedRef.current = false;
        requestIdRef.current += 1;
      };
    }
    const previous = cache.getQueryState<StoredLive>(["live-strategy", asset]);
    const remaining = previous ? previous.dataUpdatedAt + refreshMs - Date.now() : 0;
    if (previous?.data && remaining > 0) {
      dataRef.current = previous.data.data;
      setData(previous.data.data);
      serverClockOffsetRef.current = previous.data.clockOffset;
      setNow(Date.now() + previous.data.clockOffset);
      setIsLoading(false);
      setError(null);
      scheduleNext(remaining);
    } else {
      void load({ force: true });
    }
    return () => {
      mountedRef.current = false;
      requestIdRef.current += 1;
      clearSchedule();
      pendingRef.current?.controller.abort("component unmounted");
      pendingRef.current = null;
    };
  }, [asset, cache, clearSchedule, load, refreshMs, scheduleNext]);

  useEffect(() => {
    if (!asset || typeof window === "undefined") return undefined;
    const tick = () => {
      if (typeof document === "undefined" || document.visibilityState !== "hidden") setNow(Date.now() + serverClockOffsetRef.current);
    };
    const interval = window.setInterval(tick, FRESHNESS_TICK_MS);
    return () => window.clearInterval(interval);
  }, [asset]);

  useEffect(() => {
    if (!asset || typeof window === "undefined") return undefined;
    const onVisible = () => {
      setNow(Date.now() + serverClockOffsetRef.current);
      if (typeof document !== "undefined" && document.visibilityState === "hidden") return;
      void load({ force: false });
    };
    const onFocus = () => {
      setNow(Date.now() + serverClockOffsetRef.current);
      if (typeof document === "undefined" || document.visibilityState !== "hidden") void load({ force: false });
    };
    const canListen = typeof window.addEventListener === "function";
    if (canListen) window.addEventListener("focus", onFocus);
    if (typeof document !== "undefined" && typeof document.addEventListener === "function") {
      document.addEventListener("visibilitychange", onVisible);
    }
    return () => {
      if (canListen) window.removeEventListener("focus", onFocus);
      if (typeof document !== "undefined" && typeof document.removeEventListener === "function") {
        document.removeEventListener("visibilitychange", onVisible);
      }
    };
  }, [asset, load]);

  return {
    data,
    isLoading,
    isError: error !== null,
    error,
    now,
    refreshMs,
    refetch: () => load(),
    forceRefetch: (options) => load({ ...options, force: true }),
  };
}
