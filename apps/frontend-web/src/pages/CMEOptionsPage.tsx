import "../styles/workbench-cme-detail.css";
import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { Link, useLocation, useNavigate, useSearchParams, type SetURLSearchParams } from "react-router-dom";
import { CMEReportEvidence, CMEReportChoices } from "../components/cme-options/CMEReportEvidence";
import { WorkspaceTopicBrief } from "@/components/gold-workspace/TopicBrief";
import { HelpCircle, RefreshCw, X } from "lucide-react";

import { CMEOptionsLoadingShell } from "../components/cme-options/CMEOptionsPageSections";
import { FAPageScaffold } from "../components/shared/FAPageScaffold";
import { LatestCmeBulletinInterest } from "@/components/cme-options/CmeBulletinInterest";
import { ErrorState } from "../components/shared/ErrorState";
import { FAEmptyState } from "../components/shared/FAEmptyState";
import { cmeTotalSummary } from "../components/cme-options/CMEQualityContext";
import { useCMEQuality } from "../hooks/useCMEQuality";
import { useCMEOptionsPageData } from "../hooks/useCMEOptionsPageData";
import { isCMETradeDate } from "@/adapters/cmeOptions";
import type { CMEOptionsResponse } from "../types/cme-options";
import type { CMEQualityIdentity } from "../types/cme-quality";
import {
  collectCMESnapshotIds,
  resolveCMEDecisionIdentity,
  resolveCMETradeDateIdentity,
} from "../components/cme-options/cmeDecisionIdentity";
import {
  CME_V338_CHAIN_TABS,
  CME_V338_EXECUTION_TABS,
  CME_V338_READING_GUIDES,
  CME_V4_WORKSTREAMS,
  resolveCMEWorkstream,
  type CMEV338Tab,
} from "../components/cme-options/cmeV338Config";
import {
  CMEV338ChainTab,
  CMEV338ContractsTab,
  CMEV338FlowTab,
  CMEV338GexTab,
  CMEV338SmileTab,
  CMEV338StructureTab,
  CMEV338VolatilityTab,
  CMEV338WallsTab,
} from "../components/cme-options/CMEV338ChainTabs";
import {
  CMEV338BasisTab,
  CMEV338LevelsTab,
  CMEV338QualityTab,
} from "../components/cme-options/CMEV338ValidationTabs";

function cmeQualityIdentity(
  snapshot: CMEOptionsResponse | null,
  snapshotTradeDate: string | null,
  selectedDate: string | undefined,
): CMEQualityIdentity | null {
  if (!snapshot?.snapshot_id || !snapshotTradeDate || (selectedDate && selectedDate !== snapshotTradeDate)) return null;
  if (snapshot.observation_only === true) {
    return snapshot.snapshot_id.startsWith("cme-observation:")
      ? { snapshot_id: snapshot.snapshot_id, trade_date: snapshotTradeDate, record_kind: "observation" }
      : null;
  }
  if (snapshot.quality_snapshot_id && snapshot.quality_snapshot_id === snapshot.snapshot_id) {
    return { snapshot_id: snapshot.quality_snapshot_id, trade_date: snapshotTradeDate, record_kind: "research" };
  }
  return null;
}

const tabLabels = new Map([...CME_V338_CHAIN_TABS, ...CME_V338_EXECUTION_TABS].map(tab => [tab.id, tab.label]));

function moveTab(event: KeyboardEvent<HTMLDivElement>) {
  const buttons = Array.from(event.currentTarget.querySelectorAll("button"));
  const index = buttons.indexOf(event.target as HTMLButtonElement);
  const keys = { ArrowLeft: index - 1, ArrowRight: index + 1, Home: 0, End: buttons.length - 1 };
  const next = keys[event.key as keyof typeof keys];
  if (next === undefined) return;
  event.preventDefault();
  const button = buttons[(next + buttons.length) % buttons.length];
  button.focus();
  button.click();
}

function ToolDialog({ trigger, title, description, children }: {
  trigger: ReactNode; title: string; description: string; children: ReactNode;
}) {
  return <Dialog.Root>
    <Dialog.Trigger className="c335-btn">{trigger}</Dialog.Trigger>
    <Dialog.Portal>
      <Dialog.Overlay className="v338-dialog-overlay" />
      <Dialog.Content className="v338-dialog-content cme-tool-dialog">
        <div className="v338-dialog-head">
          <div>
            <Dialog.Title className="v338-dialog-title">{title}</Dialog.Title>
            <Dialog.Description className="fa-muted-text">{description}</Dialog.Description>
          </div>
          <Dialog.Close className="v338-btn v338-btn-icon" aria-label="关闭"><X size={16} /></Dialog.Close>
        </div>
        <div className="v338-dialog-body">{children}</div>
      </Dialog.Content>
    </Dialog.Portal>
  </Dialog.Root>;
}

export function CMEOptionsPage() {
  const [query, setQuery] = useSearchParams();
  const reportId = query.get("report_id");
  if (reportId !== null) return <CMEReportEvidence key={reportId} reportId={reportId} />;
  const date = query.get("date");
  if (date !== null && !isCMETradeDate(date)) {
    return <FAEmptyState title="期权交易日无效" description="请使用 YYYY-MM-DD 格式。"
      action={<Link className="fa-label" to="/cme-options">查看最新公告</Link>} />;
  }
  return <CMEAnnouncementPage query={query} setQuery={setQuery} />;
}

function CMEAnnouncementPage({ query, setQuery }: { query: URLSearchParams; setQuery: SetURLSearchParams }) {
  const [asset, setAsset] = useState<"gold" | "silver">("gold");
  const [hypBasis, setHypBasis] = useState(25);
  const [hypBuffer, setHypBuffer] = useState(3);
  const location = useLocation();
  const navigate = useNavigate();
  const returnPoint = useRef<{ key: string; scroll: number; id: string; tab: CMEV338Tab } | null>(null);
  const activeTab = [...tabLabels.keys()].find(tab => tab === query.get("tab")) ?? "structure";
  const activeWorkstream = resolveCMEWorkstream(activeTab);
  const guide = CME_V338_READING_GUIDES[activeTab];
  const selectedExpiry = query.get("expiry") || undefined;
  const metric = (["oi", "delta", "volume"] as const).find(value => value === query.get("metric")) ?? "oi";
  const range = [0, 100, 200, 500].find(value => String(value) === query.get("window")) ?? 200;
  const origin = activeTab === "chain" && location.state?.fromCme === returnPoint.current?.key ? returnPoint.current : null;
  const {
    availableDates, selectedDate, isDatesLoading, datesError, datesPending,
    snapshotState, decisionState, refreshCME, chainWindow, priorIV,
  } = useCMEOptionsPageData(query.get("date") ?? undefined,
    asset !== "gold" ? undefined : activeTab === "structure" ? { expiry: selectedExpiry, width: range }
      : activeTab === "smile" ? "smile" : undefined);
  const { data: snapshot, isLoading, isRefreshing, isError, error } = snapshotState;
  const refreshing = decisionState.isRefreshing || isRefreshing;
  const snapshotTradeDate = snapshot?.trade_date && snapshot.trade_date !== "unavailable" ? snapshot.trade_date : null;
  const ready = Boolean(snapshot?.has_data && snapshot.data_source);
  const status = snapshot?.data_source?.status;
  const observation = snapshot?.observation_only;

  const qualityIdentity = cmeQualityIdentity(snapshot, snapshotTradeDate, selectedDate);
  const quality = useCMEQuality(qualityIdentity);

  const refreshPage = () => {
    refreshCME();
    quality.refetch();
  };

  const decisionTradeDate = decisionState.data?.meta.current_trade_date ?? null;
  const tradeDateIdentity = resolveCMETradeDateIdentity(selectedDate, snapshotTradeDate, decisionTradeDate);
  const snapshotIdentityIds = collectCMESnapshotIds(
    snapshot?.snapshot_id,
    snapshot?.data_source?.input_snapshot_ids ?? [],
    snapshot?.source_trace?.map((item) => item.snapshot_id) ?? [],
  );
  const decisionIdentityIds = collectCMESnapshotIds(
    decisionState.data?.meta.structure_result_id,
    decisionState.data?.meta.input_snapshot_ids ?? [],
    decisionState.data?.source_refs?.map((item) => item.snapshot_id) ?? [],
  );
  const decisionRevisionIdentity = resolveCMEDecisionIdentity(snapshotIdentityIds, decisionIdentityIds);
  const alignedDecision = tradeDateIdentity.status === "aligned" && decisionRevisionIdentity.status === "aligned"
    ? decisionState.data : null;

  function update(changes: Record<string, string | undefined>, replace = false, state = replace ? location.state : null) {
    const next = new URLSearchParams(query);
    for (const [key, value] of Object.entries(changes)) {
      if (value) next.set(key, value);
      else next.delete(key);
    }
    setQuery(next, { replace, state });
  }

  function selectDate(date?: string) {
    update({ date, expiry: undefined, strike: undefined });
  }

  function selectTab(tab: CMEV338Tab, strike?: string, expiry = selectedExpiry) {
    if (strike !== undefined) {
      returnPoint.current = { key: location.key, scroll: window.scrollY, id: document.activeElement?.id ?? "", tab: activeTab };
      update({ tab, date: snapshotTradeDate ?? undefined, strike, expiry }, false, { fromCme: location.key });
    } else if (tab !== activeTab) {
      update({ tab, strike: undefined });
    }
  }

  // AppShell scrolls a new route to its top. Returning from a strike restores the original row.
  useEffect(() => {
    const point = returnPoint.current;
    if (!point || point.key !== location.key || !ready || chainWindow?.isPending) return;
    const timer = window.setTimeout(() => {
      window.scrollTo(0, point.scroll);
      document.getElementById(point.id)?.focus({ preventScroll: true });
    }, 0);
    return () => window.clearTimeout(timer);
  }, [location.key, ready, chainWindow?.isPending]);

  const isGold = asset === "gold";
  const total = cmeTotalSummary(quality.data);
  const qualityText = quality.data ? total.text : quality.status === "loading" ? "正在核对" :
    quality.refreshFailed ? "核对刷新失败" : "核对结果未知";
  const toolbar = (
    <div className="c335-header-shell">
      <div className="c335-ws-head">
        <div className="c335-ws-head-main">
          <h1 className="fa-page-title">CME {isGold ? "黄金" : "白银"}期权</h1>
          {isGold && ready && <>
            <span className="fa-muted-text">交易日 {snapshotTradeDate ?? "待确认"}</span>
            <span className={status === "FINAL" ? "fa-label" : "cme-caution"}>
              {status === "FINAL" ? "终版公告" : status === "PRELIM" ? "初步公告" : "公告阶段待确认"}
              {observation && " · 仅持仓观测"}
            </span>
            {activeTab !== "quality" && <button type="button" className={`cme-quality-link ${total.warning ? "cme-caution" : ""}`}
              aria-label={`公告核对，${qualityText}`} onClick={() => selectTab("quality")}>{qualityText} →</button>}
          </>}
        </div>
        <div className="c335-head-controls">
          <div className="seg" role="group" aria-label="切换期权品种">
            <button type="button" className={isGold ? "active" : ""} aria-pressed={isGold} onClick={() => setAsset("gold")}>黄金 OG/GC</button>
            <button type="button" className={isGold ? "" : "active"} aria-pressed={!isGold} onClick={() => setAsset("silver")}>白银 SO/SI</button>
          </div>
          {isGold && <>
            <select aria-label="选择期权交易日" value={selectedDate ?? ""} className="c335-input"
              disabled={isDatesLoading && !selectedDate && availableDates.length === 0}
              onChange={event => selectDate(event.target.value || undefined)}>
              <option value="">{isDatesLoading && availableDates.length === 0 ? "加载日期…" : "最新公告"}</option>
              {selectedDate && !availableDates.includes(selectedDate) && <option value={selectedDate}>{selectedDate}（当前选择）</option>}
              {availableDates.map(date => <option key={date} value={date}>{date}</option>)}
            </select>
            <ToolDialog trigger="报告版本" title="黄金期权报告" description={
              `${selectedDate ?? snapshotTradeDate ?? "已登记版本"} · 报告按各自的冻结范围估值，同日的持仓与 GEX 可能与工作台研究快照不同。`}>
              <CMEReportChoices date={selectedDate ?? snapshotTradeDate} />
            </ToolDialog>
            <button type="button" onClick={refreshPage} disabled={refreshing} className="c335-btn">
              <RefreshCw size={13} className={refreshing ? "animate-spin" : ""} />刷新
            </button>
            {ready && <ToolDialog trigger={<><HelpCircle size={14} />说明</>} title={`${tabLabels.get(activeTab)} · 阅读说明`} description={guide.lead}>
              <dl className="cme-guide">
                {guide.items.map(([term, text]) => <div key={term}><dt className="fa-card-title">{term}</dt><dd>{text}</dd></div>)}
              </dl>
              <p className="fa-muted-text">{guide.use}</p>
              <div className="cme-guide-links">{guide.links.map(([tab, label]) =>
                <Dialog.Close key={tab} className="v338-btn" onClick={() => selectTab(tab)}>{label} →</Dialog.Close>)}</div>
            </ToolDialog>}
          </>}
        </div>
      </div>
      {isGold && ready && <nav className="c335-nav" aria-label="CME 期权研究栏目">
        <div className="ws-tabs" role="tablist" aria-label="期权研究" onKeyDown={moveTab}>
          {CME_V4_WORKSTREAMS.map(ws => {
            const active = ws.id === activeWorkstream.id;
            return <button key={ws.id} type="button" role="tab" aria-selected={active} tabIndex={active ? 0 : -1}
              className={active ? "active" : ""} onClick={() => {
                if (origin && ws.tabs.includes(origin.tab)) navigate(-1);
                else selectTab(ws.tabs[0]);
              }}>{ws.label}</button>;
          })}
        </div>
        {origin && <button type="button" className="c335-text-link" onClick={() => navigate(-1)}>← 返回{tabLabels.get(origin.tab)}</button>}
        {activeWorkstream.tabs.length > 1 && <div className="seg" role="tablist" aria-label={`${activeWorkstream.label}子视图`} onKeyDown={moveTab}>
          {activeWorkstream.tabs.map(tab => <button key={tab} type="button" role="tab" aria-selected={tab === activeTab}
            tabIndex={tab === activeTab ? 0 : -1} className={tab === activeTab ? "active" : ""} onClick={() => selectTab(tab)}>
            {tabLabels.get(tab)}
          </button>)}
        </div>}
      </nav>}
      {isGold && datesPending && <span className="fa-muted-text" role="status">正在补充{datesPending}日期…</span>}
      {isGold && datesError && <span className="cme-caution" role="alert">{datesError}</span>}
    </div>
  );

  if (!isGold) return <FAPageScaffold className="cme-options-page-shell" toolbar={toolbar}>
    <FAEmptyState title="暂无白银期权归档" description="SO / SI 需要独立的公告和合约数据。" />
  </FAPageScaffold>;

  const bulletinSource = quality.data?.sources.length === 1 ? quality.data.sources[0] : undefined;
  const phase = ready && status === "PRELIM" ? "PRELIMINARY" : status === "FINAL" ? "FINAL" : undefined;
  const bulletin = !observation && bulletinSource?.source_phase === phase && bulletinSource?.trade_date === snapshotTradeDate
    ? <LatestCmeBulletinInterest expiry={selectedExpiry} source={bulletinSource} />
    : null;

  if (!snapshot || !ready) {
    return <FAPageScaffold className="cme-options-page-shell" toolbar={toolbar}>
      {isLoading && !isError ? <CMEOptionsLoadingShell /> : <>
        {isError && !snapshot
          ? <ErrorState title="CME 期权结构数据加载失败" message={error?.message ?? "期权结构读取失败。"} onRetry={refreshPage} />
          : <FAEmptyState title={selectedDate ? `所选交易日（${selectedDate}）暂无可展示的期权结果` : "当前暂无可展示的期权结果"}
              description={snapshot?.error_reason || "可切换交易日或重新检查公告。"}
              action={<button type="button" onClick={refreshPage} className="c335-btn">重新检查</button>} />}
        {!selectedDate && activeTab === "structure" && !isLoading && <LatestCmeBulletinInterest />}
      </>}
    </FAPageScaffold>;
  }

  const sharedProps = {
    snapshot, decision: alignedDecision, selectedExpiry, onNavigateTab: selectTab,
    onSelectExpiry: (expiry?: string) => update({ expiry, strike: undefined }),
    strikeQuery: query.get("strike") ?? "",
    onStrikeQueryChange: (strike: string) => update({ strike }, true),
    windowUsd: range, onWindowChange: (value: number) => update({ window: String(value) }, true),
  };

  const renderActiveContent = () => {
    switch (activeTab) {
      case "structure":
        return <CMEV338StructureTab {...sharedProps} quality={quality} metric={metric} chainWindow={chainWindow}
          onMetricChange={value => update({ metric: value }, true)}
          bulletin={bulletin} />;
      case "contracts":
        return <CMEV338ContractsTab {...sharedProps} />;
      case "chain":
        return <CMEV338ChainTab {...sharedProps} />;
      case "smile":
        return <CMEV338SmileTab {...sharedProps} priorIV={alignedDecision ? priorIV : undefined} />;
      case "volatility":
        return <CMEV338VolatilityTab {...sharedProps} />;
      case "gex":
        return <CMEV338GexTab {...sharedProps} />;
      case "flow":
        return <CMEV338FlowTab {...sharedProps} />;
      case "walls":
        return <CMEV338WallsTab {...sharedProps} />;
      case "levels":
        return <CMEV338LevelsTab {...sharedProps} />;
      case "basis":
        return (
          <CMEV338BasisTab
            {...sharedProps}
            hypBasis={hypBasis}
            hypBuffer={hypBuffer}
            onHypBasisChange={setHypBasis}
            onHypBufferChange={setHypBuffer}
          />
        );
      case "quality":
        return <CMEV338QualityTab {...sharedProps} quality={quality} />;
    }
  };

  return (
    <FAPageScaffold className="cme-options-page-shell" toolbar={toolbar}>
      {isError && <p role="alert" className="cme-caution">公告刷新失败，保留上次快照。{error?.message}</p>}
      {observation ? <div className="cme-caution" role="status">
        本日仅有持仓观测，尚无同版 IV、GEX 和墙位评分。
        {snapshot.research_unavailable_reason}
      </div> : decisionState.error ? <p className="cme-caution" role="alert">
        {alignedDecision ? "结构分析刷新失败，保留同版上次读数。" : "结构分析读取失败，仅显示快照。"}{decisionState.error.message}
      </p> : decisionState.isLoading ? <p className="fa-muted-text" role="status">正在读取结构分析…</p>
        : decisionState.data && !alignedDecision && <p role="alert" className="cme-caution">
          {tradeDateIdentity.status !== "aligned" ? "交易日无法对齐" : "无法确认结构分析与公告为同一修订版"}，仅显示本版快照。
        </p>}
      {renderActiveContent()}
      {activeTab === "structure" && !selectedDate && <WorkspaceTopicBrief topicKeys={["options"]}
        note="文字判断来自综合研究，公告链单独核验。" />}
    </FAPageScaffold>
  );
}

export default CMEOptionsPage;
