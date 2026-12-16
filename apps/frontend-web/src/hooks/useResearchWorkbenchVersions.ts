import { fetchResearchWorkbenchVersions } from '@/adapters/researchWorkbench';
import { useStoredWorkbenchRead } from './useResearchWorkbench';

export function useResearchWorkbenchVersions(snapshotId?: string | null, enabled = true) {
  return useStoredWorkbenchRead(JSON.stringify(['versions', snapshotId ?? null, 30]), enabled,
    signal => fetchResearchWorkbenchVersions(snapshotId, signal));
}
