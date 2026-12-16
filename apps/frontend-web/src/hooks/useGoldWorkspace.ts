import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { fetchGoldWorkspace, fetchGoldWorkspaceOptions, type GoldWorkspaceFetchOptions, type GoldWorkspaceOptionsRead } from "@/adapters/goldWorkspace";
import type { GoldWorkspace } from "@/types/gold-workspace";

type Projection = Pick<GoldWorkspaceFetchOptions, "includeOptions" | "includeTopics" | "includeCommentary">;

const optionsKey = ["gold-workspace-options"] as const;

function baseKey(includeTopics: boolean, includeCommentary: boolean) {
  return ["gold-workspace", { includeOptions: false, includeTopics, includeCommentary }] as const;
}

export function useGoldWorkspace(enabled = true, { includeOptions = true, includeTopics = true, includeCommentary = true }: Projection = {}) {
  const client = useQueryClient();
  const generation = useRef(0);
  const holdOptions = useRef(false);
  const [, setEpoch] = useState(0);
  const [manualFailure, setManualFailure] = useState<{ stage: "workspace" | "options"; error: Error } | null>(null);
  const key = useMemo(() => baseKey(includeTopics, includeCommentary), [includeTopics, includeCommentary]);
  useEffect(() => {
    setManualFailure(null);
    return () => { generation.current++; };
  }, [enabled, includeOptions, includeTopics, includeCommentary]);
  const primary = useQuery({
    queryKey: key,
    queryFn: async ({ signal }) => {
      const request = generation.current;
      const value = await fetchGoldWorkspace({ includeOptions: false, includeTopics, includeCommentary, signal });
      if (request !== generation.current) {
        const current = client.getQueryData<GoldWorkspace>(key);
        if (current) return current;
      } else {
        setManualFailure(failure => failure?.stage === "workspace" ? null : failure);
      }
      return value;
    },
    enabled,
    staleTime: 120_000,
    retry: false,
    refetchInterval: !includeOptions ? 300_000 : false,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: false,
  });
  const options = useQuery({
    queryKey: optionsKey,
    queryFn: async ({ signal }) => {
      const request = generation.current;
      const value = await fetchGoldWorkspaceOptions({ signal });
      if (request !== generation.current) {
        const current = client.getQueryData<GoldWorkspaceOptionsRead>(optionsKey);
        if (current) return current;
      } else {
        setManualFailure(failure => failure?.stage === "options" ? null : failure);
      }
      return value;
    },
    enabled: enabled && includeOptions && Boolean(primary.data) && !holdOptions.current,
    staleTime: 180_000,
    retry: false,
    refetchInterval: holdOptions.current ? false : 300_000,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: false,
  });

  const refetch = useCallback(async ({ force = false }: Pick<GoldWorkspaceFetchOptions, "force"> = {}) => {
    if (!enabled) return null;
    const request = ++generation.current;
    let stage: "workspace" | "options" = "workspace";
    try {
      const workspace = await fetchGoldWorkspace({ includeOptions: false, includeTopics, includeCommentary, force });
      if (request !== generation.current) return null;
      if (includeOptions) holdOptions.current = true;
      client.setQueryData(key, workspace);
      setEpoch((value) => value + 1);
      if (!includeOptions) {
        setManualFailure(null);
        return workspace;
      }
      stage = "options";
      const projection = await fetchGoldWorkspaceOptions({ force });
      if (request !== generation.current) return null;
      client.setQueryData(optionsKey, projection);
      setManualFailure(null);
      return {
        ...workspace,
        cme_structure: projection.cme_structure,
        read_status: {
          macro: workspace.read_status?.macro ?? "not_requested",
          quotes: workspace.read_status?.quotes ?? "not_requested",
          research: workspace.read_status?.research ?? "not_requested",
          options: projection.read_status.options,
        },
      };
    } catch (cause) {
      if (request === generation.current) {
        setManualFailure({ stage, error: cause instanceof Error ? cause : new Error("黄金工作台读取失败。") });
      }
      return null;
    } finally {
      if (request === generation.current && holdOptions.current) {
        holdOptions.current = false;
        setEpoch((value) => value + 1);
      }
    }
  }, [client, enabled, includeOptions, includeTopics, includeCommentary, key]);

  const workspace = primary.data;
  const merged: GoldWorkspace | undefined = workspace && includeOptions && options.data
    ? {
        ...workspace,
        cme_structure: options.data.cme_structure,
        read_status: {
          macro: workspace.read_status?.macro ?? "not_requested",
          quotes: workspace.read_status?.quotes ?? "not_requested",
          research: workspace.read_status?.research ?? "not_requested",
          options: options.data.read_status.options,
        },
      }
    : workspace;
  const data = enabled ? merged ?? null : null;
  return {
    data,
    loading: enabled && (primary.isPending || primary.isFetching),
    enriching: enabled && includeOptions && Boolean(workspace) && !options.data && (options.isFetching || holdOptions.current),
    error: enabled ? manualFailure?.error ?? primary.error : null,
    refetch,
  };
}
