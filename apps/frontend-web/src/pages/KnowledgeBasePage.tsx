import { ResearchDetails } from "@/components/shared/ResearchDetails";
import { BookOpen, RefreshCw } from "lucide-react";
import {
  KnowledgeBaseErrorState,
  KnowledgeBaseLoadingState,
} from "@/components/knowledge/KnowledgeBasePageStates";
import { KnowledgeDetailPane } from "@/components/knowledge/KnowledgeDetailPane";
import { KnowledgeFilterBar } from "@/components/knowledge/KnowledgeFilterBar";
import { KnowledgeListPane } from "@/components/knowledge/KnowledgeListPane";
import { KnowledgeOpsPane } from "@/components/knowledge/KnowledgeOpsPane";
import { KnowledgePlaybookSection } from "@/components/knowledge/KnowledgePlaybookSection";
import { buildKnowledgeTypeTabs } from "@/components/knowledge/KnowledgeTypeTabs";
import { FAPageScaffold } from "@/components/shared/FAPageScaffold";
import { FAWorkspaceHeader } from "@/components/shared/FAWorkspaceHeader";
import { useKnowledge } from "@/hooks/useKnowledge";
import { useKnowledgePageState, useKnowledgeSelectionSync } from "@/hooks/useKnowledgePageState";
import { readingErrorMessage } from "@/components/reading/readingFormat";
import { FAEmptyState } from '@/components/shared/FAEmptyState';
import { knowledgeCatalogEmpty } from "@/components/knowledge/knowledgeEmptyState";

export function KnowledgeBasePage() {
  const {
    knowledgeId,
    search,
    setSearch,
    topic,
    status,
    typeTab,
    selectedId,
    setSelectedId,
    detailTab,
    setDetailTab,
    opsTab,
    setOpsTab,
    handleSelectItem,
    handleTopicFilter,
    handleStatusFilter,
    handleTypeTabChange,
  } = useKnowledgePageState();

  const knowledge = useKnowledge({ search, topic, status, typeTab, selectedId });

  useKnowledgeSelectionSync({
    dataSelectedId: knowledge.data?.selectedId,
    selectedId,
    setSelectedId,
  });

  if (knowledge.isLoading && !knowledge.data) {
    return <KnowledgeBaseLoadingState />;
  }

  if (knowledge.isError || !knowledge.data) {
    return <KnowledgeBaseErrorState message={readingErrorMessage(knowledge.error, "知识库加载失败，请稍后重试。")} onRetry={knowledge.refetch} />;
  }

  const { items, selectedItem, stats } = knowledge.data;
  const typeTabs = buildKnowledgeTypeTabs(knowledge.data.typeCounts);
  const hasActiveFilters = Boolean(search.trim() || topic !== "全部主题" || status !== "全部状态" || typeTab !== "all");
  const archive = knowledge.data.syncHealth?.find((item) => item.key === "archive");
  const catalogEmpty = knowledgeCatalogEmpty({
    status: knowledge.data.status,
    hasData: Boolean(knowledge.data.has_data),
    visibleCount: items.length,
    filtersActive: hasActiveFilters,
    archiveFilePresent: archive?.filePresent,
  });

  return (
    <FAPageScaffold
      className="knowledge-page-shell"
      toolbar={(
        <div className="fa-page-stack">
          <FAWorkspaceHeader
            className="knowledge-workspace-header"
            icon={BookOpen}
            title="研究方法"
            tabs={typeTabs}
            value={typeTab}
            onChange={handleTypeTabChange}
            ariaLabel="知识类型筛选"
            actions={(
              <button type="button" onClick={knowledge.refetch} className="v338-btn v338-btn-sm">
                <RefreshCw size={12} />
                刷新
              </button>
            )}
            primaryLabel="知识资产"
            primaryItems={[
              { label: "条目", value: items.length },
              { label: "主题", value: topic },
              { label: "状态", value: status },
            ]}
            secondaryLabel="当前"
            secondaryItems={[
              ...(selectedItem ? [{ label: "已选", value: selectedItem.title, title: selectedItem.title }] : []),
            ]}
          />

          {knowledge.data.has_data || hasActiveFilters ? (
            <KnowledgeFilterBar
              search={search}
              onSearchChange={setSearch}
              topic={topic}
              topics={knowledge.topics}
              onTopicChange={handleTopicFilter}
              status={status}
              statuses={knowledge.statuses}
              onStatusChange={handleStatusFilter}
            />
          ) : null}
        </div>
      )}
    >
      {knowledge.data.linkMissing ? (
        <div className="v338-gap-notice" role="status">
          <strong>未找到知识条目。</strong> 条目标识 {knowledgeId}
        </div>
      ) : null}
      {!items.length && !selectedItem ? (
        <div className="space-y-3">
          {catalogEmpty === "archive-missing" ? (
            <FAEmptyState title="知识归档不存在" description="可在下方的知识管理中查看归档状态。" />
          ) : catalogEmpty === "archive-unavailable" ? (
            <FAEmptyState title="知识归档暂时无法读取" description="请在知识管理中核对归档状态，恢复后刷新。" />
          ) : catalogEmpty === "filter-empty" ? (
            <FAEmptyState title="筛选没有结果" description="归档里有条目，当前主题、类型或搜索没有命中。可放宽条件。" />
          ) : (
            <FAEmptyState title="归档里还没有条目" description="当前可读归档共 0 条。" />
          )}
        </div>
      ) : <div className="fa-page-grid knowledge-page-grid flex-1">
        <KnowledgeListPane items={items} selectedId={selectedId} onSelect={handleSelectItem} />
        <KnowledgeDetailPane item={selectedItem} activeTab={detailTab} onTabChange={setDetailTab} />
      </div>}
      <ResearchDetails label="查看知识管理"><KnowledgeOpsPane
        stats={stats}
        syncHealth={knowledge.data.syncHealth}
        selectedItem={selectedItem}
        items={items}
        activeTab={opsTab}
        onTabChange={setOpsTab}
      /></ResearchDetails>

      {typeTab === "playbook" ? <KnowledgePlaybookSection /> : null}
    </FAPageScaffold>
  );
}

export default KnowledgeBasePage;
