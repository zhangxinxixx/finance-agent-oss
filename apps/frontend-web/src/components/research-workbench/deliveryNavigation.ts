import type { WorkbenchDelivery, WorkbenchSelection, WorkbenchVersion, WorkbenchView } from '@/types/research-workbench';

/** Replace only owned identity pairs. Preserve all other encoded/repeated filters. */
export function deliverySearch(search: string, selection: WorkbenchSelection, fulltext = false): string {
  const owned = new Set(['mode', 'snapshot_id', 'run_id', 'result_id', 'view_id', 'result_hash', 'research_version', 'version', 'fulltext']);
  const pairs = search.replace(/^\?/, '').split('&').filter(Boolean).filter(pair => {
    try { return !owned.has(decodeURIComponent(pair.split('=')[0].replace(/\+/g, ' '))); } catch { return true; }
  });
  for (const [key, value] of [['mode', selection.mode], ['snapshot_id', selection.snapshotId], ['run_id', selection.runId],
    ['result_id', selection.resultId], ['view_id', selection.viewId], ['result_hash', selection.resultHash], ['research_version', selection.researchVersion], ['fulltext', fulltext ? '1' : null]]) {
    if (value != null) pairs.push(`${encodeURIComponent(key!)}=${encodeURIComponent(value)}`);
  }
  return `?${pairs.join('&')}`;
}
export function versionSelection(version: WorkbenchVersion): WorkbenchSelection {
  return { mode: 'frozen_research', snapshotId: version.snapshot_id, runId: version.run_id, resultId: version.result_id, resultHash: version.content_hash, viewId: version.default_view_id };
}
export function viewSelection(data: { delivery?: WorkbenchDelivery | null; identity: { snapshot_id: string; run_id: string | null } | null }, view: WorkbenchView): WorkbenchSelection | null {
  if (!data.delivery || !data.identity?.run_id || !data.delivery.views.some(v => v.view_id === view.view_id)) return null;
  return { mode: 'frozen_research', snapshotId: data.identity.snapshot_id, runId: data.identity.run_id, resultId: data.delivery.result_id, resultHash: data.delivery.content_hash, viewId: view.view_id };
}
export function groupedViewOptions(delivery: WorkbenchDelivery, dimension: 'horizon' | 'scenario') {
  const selected = delivery.views.find(v => v.view_id === delivery.selected_view_id)!;
  const other = dimension === 'horizon' ? 'scenario_key' : 'horizon_key';
  const key = dimension === 'horizon' ? 'horizon_key' : 'scenario_key';
  const label = dimension === 'horizon' ? 'horizon_label' : 'scenario_label';
  if (!delivery.views.some(view => view[key] !== null)) return [];
  return [...new Set(delivery.views.map(view => view[key]))].map(value => {
    const group = delivery.views.filter(view => view[key] === value);
    return { key: value, label: group[0][label] ?? (dimension === 'horizon' ? '本版研究' : '原始研究'),
      selected: selected[key] === value, target: group.find(view => view[other] === selected[other]) ?? null };
  });
}
