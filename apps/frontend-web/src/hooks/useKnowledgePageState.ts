import { useEffect, useState } from "react";
import { useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import type { KnowledgeDetailTab, KnowledgeOpsTab, KnowledgeTypeTab } from "@/types/knowledge";

interface UseKnowledgeSelectionSyncOptions {
  dataSelectedId?: string | null;
  selectedId: string | null;
  setSelectedId: (selectedId: string | null) => void;
}

export function useKnowledgeSelectionSync({
  dataSelectedId,
  selectedId,
  setSelectedId,
}: UseKnowledgeSelectionSyncOptions) {
  useEffect(() => {
    if (dataSelectedId && !selectedId) {
      setSelectedId(dataSelectedId);
    }
  }, [dataSelectedId, selectedId, setSelectedId]);
}

export function useKnowledgePageState() {
  const navigate = useNavigate();
  const location = useLocation();
  const { knowledgeId } = useParams();
  const [params] = useSearchParams();
  const search = params.get('q') ?? '';
  const topic = params.get('topic') ?? '全部主题';
  const status = params.get('status') ?? '全部状态';
  const types: KnowledgeTypeTab[] = ['all', 'method', 'playbook', 'note', 'review', 'agent', 'dict'];
  const details: KnowledgeDetailTab[] = ['overview', 'rules', 'io', 'dependencies', 'validation', 'citations'];
  const operations: KnowledgeOpsTab[] = ['pinned', 'agent', 'distill', 'recent', 'recommend'];
  const typeTab = types.find(value => value === params.get('type')) ?? 'all';
  const detailTab = details.find(value => value === params.get('view')) ?? 'overview';
  const opsTab = operations.find(value => value === params.get('ops')) ?? 'pinned';
  const [selectedId, setSelectedId] = useState<string | null>(knowledgeId ?? null);
  useEffect(() => { setSelectedId(knowledgeId ?? null); }, [knowledgeId]);
  function update(key: string, value: string, list = false, replace = false) {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value); else next.delete(key);
    if (list) { setSelectedId(null); next.delete('view'); }
    navigate({ pathname: list ? '/knowledge' : location.pathname, search: next.toString() ? `?${next}` : '' }, { replace });
  }
  function handleSelectItem(id: string) {
    setSelectedId(id);
    const next = new URLSearchParams(params); next.delete('view');
    navigate({ pathname: `/knowledge/${encodeURIComponent(id)}`, search: next.toString() ? `?${next}` : '' });
  }
  return {
    knowledgeId, search, topic, status, typeTab, selectedId, setSelectedId, detailTab, opsTab,
    setSearch: (value: string) => update('q', value, true, true),
    setDetailTab: (value: KnowledgeDetailTab) => update('view', value),
    setOpsTab: (value: KnowledgeOpsTab) => update('ops', value),
    handleSelectItem,
    handleTopicFilter: (value: string) => update('topic', value, true),
    handleStatusFilter: (value: string) => update('status', value, true),
    handleTypeTabChange: (value: KnowledgeTypeTab) => update('type', value, true),
  };
}
