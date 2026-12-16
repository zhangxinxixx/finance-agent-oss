import { ArrowUpRight } from "lucide-react";
import { Link } from "react-router-dom";
import { goldSourceLabel, researchTime } from "@/components/gold-workspace/goldPresentation";
import type { GoldWorkspace } from "@/types/gold-workspace";
import { priceText } from "@/components/market-monitor/format";
import { formatStrategyReason, strategyStatusLabel } from "@/components/research/PriceLevelMap";
import { getLiveStrategyQualification, getLiveStrategyTrustState } from "@/components/strategy/liveStrategyTrust";
import { strategyEvidenceLabel } from "@/components/strategy/strategyDisplayLabels";
import { StatusPill } from "@/components/ui/primitives";
import type { LiveStrategyState } from "@/hooks/useLiveStrategy";

/** Live monitoring is independent of any historical plan in the report next to it. */
export function DashboardStrategyStatus({ strategy, marketOpen }: {
  strategy: Pick<LiveStrategyState, "data" | "isLoading" | "error" | "now" | "refetch">;
  marketOpen: boolean | null;
}) {
  const trust = getLiveStrategyTrustState(strategy);
  const data = trust === "current" ? strategy.data : null;
  const qualification = data && getLiveStrategyQualification(data, trust, undefined, strategy.now);
  const status = strategyStatusLabel(qualification?.displayStatus);
  const reason = data?.update_reason;
  const stale = reason?.reason_code === "canonical_candle_stale";
  const message = stale && marketOpen === false
    ? "黄金现货已休市，等待开市后的 5 分钟行情。"
    : data?.strategy_status === "SUSPENDED_DATA" || !qualification?.blocked
      ? formatStrategyReason(reason?.reason_code, reason?.message)
      : qualification.reason;
  const waiting = data && (qualification?.blocked || data.active_scenario === "no_trade" || data.strategy_status === "WAITING")
    ? data.no_trade.waiting_conditions.filter(code => !stale || code !== "fresh_canonical_5m_required") : [];
  return <section className="home-live-status" aria-label="当前策略状态">
    <div className="home-meta">
      <strong>当前策略</strong>
      {data && <StatusPill tone={status.tone}>{status.label}</StatusPill>}
      {data?.updated_at && <span>更新于 {researchTime(data.updated_at)}</span>}
      <Link className="v338-text-link" to="/strategy">策略与条件 <ArrowUpRight size={13} aria-hidden="true" /></Link>
    </div>
    {strategy.isLoading ? <p role="status">正在核对策略状态…</p>
      : !data ? <p role="alert">暂时无法读取策略状态。<button type="button" className="v338-text-link"
        onClick={() => void strategy.refetch()}>重读策略</button></p>
      : <div className="home-strategy-reason">
          <p>{message}</p>
          {waiting.length > 0 && (qualification?.blocked
            ? <details>
                <summary>恢复后再核对</summary>
                <p>{waiting.map(strategyEvidenceLabel).join("，")}</p>
              </details>
            : <p>{waiting.map(strategyEvidenceLabel).join("，")}</p>)}
        </div>}
  </section>;
}

/** The quote and its comparison belong to the provider's clock, independent of the research edition. */
export function DashboardMarket({ workspace, reportId = workspace.research.report_id }: {
  workspace: GoldWorkspace;
  reportId?: string | null;
}) {
  const { price, comparison } = workspace;
  const delta = price.change_pct ?? (price.change_unit === "%" ? price.change : null);
  const datedClose = price.comparison_basis === "provider_utc_daily_close" && price.comparison_date;
  const comparable = price.value !== null && price.comparison_value !== null && price.comparison_reason !== "same_source_previous_close_missing";
  const spotLabel = price.value === null ? "观测缺失" : price.market_open === false ? (price.status === "stale" ? "休市参考 · 陈旧" : "休市参考")
    : price.status === "stale" ? "陈旧报价" : price.status === "fresh" ? "现货观测" : "参考观测";
  return (
    <header className="home-market" aria-label="独立现货行情">
      <div className="home-quote">
        <h2>黄金现货 <small>XAUUSD</small></h2>
        <strong>{priceText(price.value)}</strong><span>USD/oz</span>
        {comparable && delta !== null && <b className={price.status !== "fresh" || price.market_open === false ? undefined : delta > 0 ? "home-rise" : delta < 0 ? "home-fall" : ""}>
          {priceText(delta, true)}%
        </b>}
        <span className={price.status !== "fresh" ? "home-warning" : undefined}>{spotLabel}</span>
        <Link to="/market-monitor?chart=candlestick#market-cross-asset" className="v338-text-link">
          行情详情 <ArrowUpRight size={14} aria-hidden="true" />
        </Link>
      </div>
      <div className="home-quote-source">
        <span>{researchTime(price.observed_at).replace(/:00 北京时间$/, " 北京时间")} · {goldSourceLabel(price.source)}</span>
        {comparable ? (
          <span>较 {datedClose ? `${datedClose.slice(5)} UTC 收盘` : "参考价"} {priceText(price.comparison_value)}</span>
        ) : price.comparison_reason === "same_source_previous_close_missing" ? <span>缺同源前收</span> : null}
      </div>
      {reportId && (reportId === workspace.research.report_id && comparison.status === "available" &&
        comparison.price_change != null && comparison.reference_price != null
        ? <p className="home-footnote">较研究参考价 {priceText(comparison.reference_price)} 变动 {priceText(comparison.price_change, true)} USD/oz · {researchTime(comparison.reference_time)}</p>
        : <p className="home-warning">现货与本版研究价暂不可比。{price.status !== "fresh" && "需用新行情重新核对入场条件。"}</p>)}
    </header>
  );
}
