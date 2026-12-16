import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { RefreshCw } from "lucide-react";
import {
  fetchExternalMarketOddsHistory,
  fetchExternalMarketOddsSnapshot,
  fetchLatestExternalMarketOdds,
} from "@/adapters/marketMonitor";
import { MarketOddsMatrix } from "@/components/reports/ReportMarketOddsMatrix";
import { FAEmptyState } from "@/components/shared/FAEmptyState";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { ErrorState } from "@/components/shared/ErrorState";
import { LoadingSkeleton } from "@/components/shared/LoadingSkeleton";
import type {
  MarketOddsEvidenceViewModel,
  MarketOddsSnapshotSummary,
} from "@/types/reports";
import { MarketOddsSummary } from "./MarketOddsSummary";
import {
  oddsSnapshotDate,
} from "./marketOddsQuality";

export function MarketOddsSection() {
  const [loaded, setLoaded] = useState<{
    refKey: string | null;
    evidence: MarketOddsEvidenceViewModel;
  } | null>(null);
  const [historyItems, setHistoryItems] = useState<MarketOddsSnapshotSummary[]>([]);
  const [historyFailed, setHistoryFailed] = useState(false);
  const [selectedRef, setSelectedRef] = useState<{ tradeDate: string; articleId: string } | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<Error | null>(null);
  const [reloadToken, setReloadToken] = useState(0);
  const requestedKey = selectedRef ? `${selectedRef.tradeDate}::${selectedRef.articleId}` : null;
  const evidence = loaded && loaded.refKey === requestedKey ? loaded.evidence : null;

  useEffect(() => {
    const abort = new AbortController();
    let disposed = false;

    async function loadHistory() {
      try {
        const res = await fetchExternalMarketOddsHistory(20, { signal: abort.signal });
        if (!disposed && !abort.signal.aborted) {
          setHistoryItems(Array.isArray(res.items) ? res.items : []);
          setHistoryFailed(false);
        }
      } catch {
        if (!disposed && !abort.signal.aborted) setHistoryFailed(true);
      }
    }

    void loadHistory();
    return () => {
      disposed = true;
      abort.abort();
    };
  }, [reloadToken]);

  useEffect(() => {
    const abort = new AbortController();
    let disposed = false;
    const targetKey = selectedRef ? `${selectedRef.tradeDate}::${selectedRef.articleId}` : null;

    async function loadEvidence() {
      setIsLoading(true);
      setError(null);
      try {
        const result = selectedRef
          ? await fetchExternalMarketOddsSnapshot(selectedRef.tradeDate, selectedRef.articleId, {
              signal: abort.signal,
            })
          : await fetchLatestExternalMarketOdds({ signal: abort.signal });
        if (!disposed && !abort.signal.aborted) {
          if (!result) {
            setLoaded(null);
            return;
          }
          if (selectedRef && (result.trade_date !== selectedRef.tradeDate || result.article_id !== selectedRef.articleId)) {
            throw new Error("归档快照身份不匹配，返回的交易日或文章编号与所选快照不一致");
          }
          setLoaded({ refKey: targetKey, evidence: result });
        }
      } catch (cause) {
        if (!disposed && !abort.signal.aborted) {
          setError(cause instanceof Error ? cause : new Error("加载市场赔率失败"));
        }
      } finally {
        if (!disposed && !abort.signal.aborted) {
          setIsLoading(false);
        }
      }
    }

    void loadEvidence();
    return () => {
      disposed = true;
      abort.abort();
    };
  }, [reloadToken, selectedRef]);

  const snapshot = evidence ? oddsSnapshotDate(evidence) : null;
  const latestItem = historyItems[0] ?? null;
  const currentKey = evidence?.trade_date && evidence?.article_id
    ? `${evidence.trade_date}::${evidence.article_id}`
    : "";
  const selectedKey = requestedKey ?? currentKey;
  const showArchive = historyItems.length > 1 || (latestItem &&
    selectedKey !== `${latestItem.trade_date}::${latestItem.article_id}`);

  return (
    <div className="market-section-content">
      <div className="market-odds-toolbar">
        <div className="market-odds-toolbar__meta">
          <div className="flex flex-wrap items-center gap-2">
            <h2 id="market-odds-title" className="fa-section-title">外部事件赔率</h2>
            {snapshot && (
              <FAStatusPill tone={snapshot.status === "recent" ? "up" : "warn"} dot={false}>
                {snapshot.status === "stale" ? "历史参考" : snapshot.status === "recent" ? "近期快照" : "日期待核验"}
              </FAStatusPill>
            )}
          </div>
          {historyFailed && (
            <p role="status" className="text-[12px] text-[var(--warn)]">历史快照目录加载失败，可刷新重试。</p>
          )}
          {error && evidence ? (
            <p className="text-[12px] text-[var(--warn)]">
              市场赔率刷新失败 · 沿用上次快照（{error.message}）
            </p>
          ) : null}
        </div>

        <div className="market-odds-toolbar__controls">
          {showArchive ? (
            <label className="market-odds-snapshot-select">
              <span>归档快照</span>
              <select
                aria-label="选择历史外部市场赔率快照"
                value={selectedKey}
                onChange={(event) => {
                  const [tradeDate, articleId] = event.target.value.split("::");
                  if (tradeDate && articleId) {
                    setSelectedRef({ tradeDate, articleId });
                  }
                }}
              >
                {!historyItems.some(s => `${s.trade_date}::${s.article_id}` === selectedKey) && (
                  <option disabled value={selectedKey}>{evidence?.trade_date ?? "选择归档"}</option>
                )}
                {historyItems.map((snap, index) => (
                  <option
                    key={`${snap.trade_date}::${snap.article_id}`}
                    value={`${snap.trade_date}::${snap.article_id}`}
                  >
                    {snap.trade_date}
                    {index === 0 ? "（最新）" : ""}
                    {snap.source_kind === "polymarket_primary_odds" ? " · Polymarket" : " · 金十归档"}
                    {snap.has_gold_silver ? " · 含金银" : ""} · {snap.item_count}项
                    {snap.extraction_status === "accepted" ? "" : " · 待复核"}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          {selectedRef ? (
            <button
              type="button"
              onClick={() => setSelectedRef(null)}
              className="v338-btn v338-btn-sm"
            >
              回到最新
            </button>
          ) : null}
          <button
            type="button"
            onClick={() => setReloadToken((value) => value + 1)}
            disabled={isLoading}
            className="v338-btn v338-btn-sm fa-workspace-toolbar-button"
          >
            <RefreshCw size={12} className={isLoading ? "animate-spin" : undefined} />
            {isLoading ? "刷新中" : "刷新赔率"}
          </button>
        </div>
      </div>

      {isLoading && !evidence ? <LoadingSkeleton variant="page" /> : null}
      {!isLoading && error && !evidence ? (
        <ErrorState
          title="市场赔率加载失败"
          message={error.message}
          onRetry={() => setReloadToken((value) => value + 1)}
        />
      ) : null}
      {!isLoading && !error && !evidence ? (
        <FAEmptyState
          title="暂无市场赔率"
          description={selectedRef ? "所选归档没有可读的事件赔率。"
            : historyItems.length ? "最新一期没有可读证据，可选择归档快照。"
            : historyFailed ? "最新一期没有可读证据，归档目录暂时无法读取。"
            : "未找到外部事件赔率记录。下次美联储会议的利率概率可在政策预期中查看。"}
          action={!historyItems.length && <Link className="market-rail-link" to="#market-policy">查看 CME 利率预期 →</Link>}
        />
      ) : null}
      {evidence ? (
        <>
          <MarketOddsSummary evidence={evidence} />
          <MarketOddsMatrix
            evidence={evidence}
            reportDetailPath={
              evidence.source_kind !== "polymarket_primary_odds" && evidence.article_id
                ? `/reports/${evidence.article_id}`
                : null
            }
          />
        </>
      ) : null}
    </div>
  );
}
