import { Link } from "react-router-dom";
import { ArrowRight } from "lucide-react";
import { goldSourceLabel, researchTime } from "@/components/gold-workspace/goldPresentation";
import { reportTopic, type ReadingReport } from "@/components/gold-workspace/ResearchReadingLayout";
import { MarketSpotLadder } from "@/components/market-monitor/MarketSpotLadder";
import { InlineMarkdown } from "@/components/reports/MarkdownViewerBlocks";
import { reportEditionLink } from "@/components/reports/reportEditionLink";
import { useDailyMarketHistory } from "@/hooks/useDailyMarketHistory";
import type { GoldFact } from "@/types/gold-workspace";
import type { MarketMonitorMetric } from "@/types/market-monitor";
import { ResearchPriceLevels } from "./PriceLevelMap";

export const CORE_FACTORS = ["DXY", "XAUUSD", "REAL10Y", "US10Y", "T10YIE", "BRENT_SPOT", "RESERVES", "HY_OAS", "GLD_HOLDINGS", "COT_GOLD_NET"];

const topics: Record<string, string> = {
  DXY: "dollar", XAUUSD: "gold_response", REAL10Y: "real_rates", T10YIE: "real_rates",
  US02Y: "curve_policy", US10Y: "treasury_turn", US30Y: "treasury_turn",
  YIELD_SPREAD_10Y_2Y: "treasury_turn", YIELD_SPREAD_30Y_10Y: "treasury_turn",
  BRENT_SPOT: "oil", WTI_SPOT: "oil", RESERVES: "liquidity", TGA: "liquidity", SOFR: "liquidity",
  HY_OAS: "credit", GLD_HOLDINGS: "flows", COT_GOLD_NET: "flows",
};

const destinations: Record<string, [string, string]> = {
  dollar: ["/rates-dollar", "利率与美元"],
  real_rates: ["/rates-dollar?section=real", "实际利率"],
  treasury_turn: ["/rates-dollar?section=curve", "利率曲线"],
  curve_policy: ["/market-monitor#market-policy", "政策预期"],
  oil: ["/market-monitor#market-cross-asset", "跨资产走势"],
  liquidity: ["/rates-dollar?section=quantity", "流动性"],
  credit: ["/rates-dollar?section=liquidity", "流动性与信用"],
  flows: ["/market-monitor#market-funds", "资金持仓"],
};

interface EvidenceProps {
  fact: GoldFact;
  report?: ReadingReport | null;
  editionId?: string | null;
  metric?: MarketMonitorMetric;
}

function SpotLevels({ fact, report, editionId }: EvidenceProps) {
  const history = useDailyMarketHistory("1W");
  const last = history.data?.series.slice().reverse().find(row => row.xauusd_ohlc);
  const bar = last?.xauusd_ohlc ? { date: last.date, ...last.xauusd_ohlc } : null;
  if (!history.issue && !history.data) return <p role="status">正在读取现货日线…</p>;
  return <MarketSpotLadder price={fact} bar={bar} editionId={editionId ?? null}>
    {history.issue && <p role="alert" className="factor-warning">{history.issue} <button type="button"
      onClick={() => void history.refetch()} className="v338-text-link">重读日线</button></p>}
    <ResearchPriceLevels report={report ?? null} />
  </MarketSpotLadder>;
}

export function FactorEvidence({ fact, report, editionId, metric }: EvidenceProps) {
  const verified = editionId && report?.report_id === editionId ? report : null;
  const topicKey = topics[fact.key];
  const topic = reportTopic(verified, topicKey);
  const link = fact.key === "COT_GOLD_NET"
    ? ["/market-monitor?cot=futures_only#market-funds", "CFTC 仅期货持仓"]
    : destinations[topicKey];
  const history = verified?.status === "historical";
  const title = history ? "历史研究" : "本版研究";
  return <div className="factor-evidence">
    <div className="factor-evidence__sources">
      <div>
        <strong>观测依据 · {goldSourceLabel(fact.source)}</strong>
        <p>观测 {researchTime(fact.observed_at)}{fact.retrieved_at && ` · 取得 ${researchTime(fact.retrieved_at)}`}</p>
        {fact.key === "XAUUSD" && fact.market_open === false && <p>休市参考，当前不可据此成交。</p>}
        {fact.comparison_basis === "provider_previous_session" && !fact.comparison_date &&
          <p className="factor-warning">变动来自供应商提供的前收，缺少前收日期，无法核验同日联动。</p>}
        {fact.macro_effect.basis !== "unavailable" && fact.macro_effect.summary && <p><strong>宏观观察　</strong>{fact.macro_effect.summary}</p>}
        {fact.short_term_summary && fact.short_term_summary !== fact.interpretation && <p>{fact.short_term_summary}</p>}
        {link && <Link className="v338-text-link" to={link[0]}>查看{link[1]} <ArrowRight size={13} aria-hidden="true" /></Link>}
        {metric?.snapshot_id && <details><summary>行情快照</summary><code>{metric.snapshot_id}</code></details>}
      </div>
      {topic?.basis === "verified_report_topics" && <div>
        <div className="factor-evidence__edition">
          <strong>{title} · {topic.label}</strong>
          <span>截至 {researchTime(topic.as_of)}</span>
          <Link className="v338-text-link" to={reportEditionLink(`/dashboard/analysis#topic-${topic.key}`, editionId)}>
            查看{title}依据 <ArrowRight size={13} aria-hidden="true" />
          </Link>
        </div>
        <p><InlineMarkdown text={topic.facts} /></p>
        <p><strong>改判条件　</strong><InlineMarkdown text={topic.falsification} /></p>
      </div>}
    </div>
    {fact.key === "XAUUSD" && <SpotLevels fact={fact} report={verified} editionId={verified?.report_id} />}
  </div>;
}
