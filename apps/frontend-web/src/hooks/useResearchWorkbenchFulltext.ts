import { fetchResearchWorkbenchFulltext } from '@/adapters/researchWorkbench';
import type { WorkbenchFulltextSelection } from '@/types/research-workbench';
import { useStoredWorkbenchRead } from './useResearchWorkbench';

export function fulltextIdentityKey(selection: WorkbenchFulltextSelection | null): string {
  return JSON.stringify(selection ? [selection.resultId, selection.viewId, selection.snapshotId, selection.runId,
    selection.resultContentHash, selection.fulltextContentHash] : null);
}
export function useResearchWorkbenchFulltext(selection: WorkbenchFulltextSelection | null, enabled = true) {
  return useStoredWorkbenchRead(fulltextIdentityKey(selection), enabled && selection !== null,
    signal => fetchResearchWorkbenchFulltext(selection!, signal));
}
