import { useCallback, useEffect, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { fetchResearchWorkbench, WorkbenchBindingError } from '@/adapters/researchWorkbench';
import type { ResearchWorkbench, WorkbenchSelection } from '@/types/research-workbench';

export interface ResearchWorkbenchRead { data: ResearchWorkbench | null; loading: boolean; error: Error | null; closed: boolean; refetch: () => void }
export function useResearchWorkbench(selection: WorkbenchSelection, enabled = true): ResearchWorkbenchRead {
  const read = useQuery({
    queryKey: ['research-workbench', selection.mode, selection.snapshotId, selection.runId, selection.researchVersion,
      selection.resultId, selection.viewId, selection.resultHash],
    queryFn: async ({ signal }) => {
      try {
        return { data: await fetchResearchWorkbench(selection, signal), closedError: null };
      } catch (cause) {
        // A confirmed binding conflict replaces the previous result, including for future mounts.
        if (cause instanceof WorkbenchBindingError || (cause instanceof Error && 'status' in cause && cause.status === 409)) {
          return { data: null, closedError: cause };
        }
        throw cause;
      }
    },
    enabled,
    staleTime: 30_000,
    retry: false,
  });
  const { refetch: refetchQuery } = read;
  const refetch = useCallback(() => { if (enabled) void refetchQuery(); }, [enabled, refetchQuery]);
  const error = read.data?.closedError ?? read.error;
  return {
    data: enabled ? read.data?.data ?? null : null,
    loading: enabled && (read.isPending || read.isFetching),
    error: enabled ? error : null,
    closed: enabled && Boolean(read.data?.closedError),
    refetch,
  };
}

/** Shared cancellation/retention policy for the stored catalog and exact fulltext. */
export function useStoredWorkbenchRead<T>(key: string, enabled: boolean, load: (signal: AbortSignal) => Promise<T>) {
  const [reload, setReload] = useState(0);
  const [state, setState] = useState<{ key: string; data: T | null; loading: boolean; error: Error | null; closed: boolean }>({ key: '', data: null, loading: false, error: null, closed: false });
  const sequence = useRef(0);
  const refetch = useCallback(() => setReload(n => n + 1), []);
  useEffect(() => {
    const request = ++sequence.current, controller = new AbortController();
    if (!enabled) { setState({ key: '', data: null, loading: false, error: null, closed: false }); return () => controller.abort(); }
    setState(previous => ({ key, data: previous.key === key ? previous.data : null, loading: true, error: null, closed: false }));
    void Promise.resolve().then(() => { if (controller.signal.aborted) throw new Error('已取消读取'); return load(controller.signal); }).then(data => {
      if (!controller.signal.aborted && request === sequence.current) setState({ key, data, loading: false, error: null, closed: false });
    }).catch(cause => {
      if (controller.signal.aborted || request !== sequence.current) return;
      const error = cause instanceof Error ? cause : new Error('已存研究读取失败');
      const status = 'status' in error ? error.status : null;
      const closed = error instanceof WorkbenchBindingError || status === 409;
      setState(previous => ({ key, data: !closed && status === 503 && previous.key === key ? previous.data : null, loading: false, error, closed }));
    });
    return () => controller.abort();
    // load is keyed by its primitive request identity, not caller allocation.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, enabled, reload]);
  return { ...(enabled && state.key === key ? state : { data: null, loading: enabled, error: null, closed: false }), refetch };
}
