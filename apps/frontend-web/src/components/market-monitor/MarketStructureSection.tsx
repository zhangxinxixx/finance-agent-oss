import { Link, useLocation } from "react-router-dom";
import { ExternalLink, RefreshCw } from "lucide-react";
import type {
  MarketStructureFactor,
  MarketStructureQuoteItem,
} from "@/adapters/marketFunds";
import { useMarketStructure } from "@/hooks/useMarketFunds";
import { goldSourceLabel } from "@/components/gold-workspace/goldPresentation";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { ResearchDetails } from "@/components/shared/ResearchDetails";
import { readableWarning } from "@/lib/researchReading";
import type { MarketMonitorMetric, MarketMonitorSourceTraceItem } from "@/types/market-monitor";
import { findMetric, formatMetricValue } from "./format";
import { changeNumber, isDisplayable } from "./marketMonitorQuality";
import { SourceTracePanel } from "./SourceTracePanel";

function formatQuotePrice(value: number | null | undefined, unit: string | null | undefined): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  const formatted = value.toLocaleString("zh-CN", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  if (unit === "USD/oz") return `${formatted} 美元/盎司`;
  return unit ? `${formatted} ${unit}` : formatted;
}

function formatChangePct(value: number | null | undefined): string | null {
  if (typeof value !== "number" || !Number.isFinite(value)) return null;
  return `${value.toLocaleString("zh-CN", {
    signDisplay: "exceptZero",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}%`;
}

const demandSeries = [
  {
    keys: ["central_bank_net_purchases", "central_bank_net_buying", "central_bank", "cb_buying", "central_bank_gold"],
    name: "央行月度净购金",
    question: "央行在增持还是减持？",
    evidence: "用月度净购金量核对官方储备变化，金价涨跌无法说明央行买了多少。",
  },
  {
    keys: ["asia_physical_premium", "physical_premium", "shanghai_premium", "sge_premium"],
    name: "亚洲实物溢价",
    question: "本地买家是否愿意支付溢价？",
    evidence: "比较上海与伦敦金价前，需统一报价时点、汇率、税费和计重单位。",
  },
];

const ratioKeys = ["gold_silver_ratio", "xau_xag_ratio", "gold_silver"];

function SpotQuote({ name, quote, overview }: {
  name: string;
  quote?: MarketStructureQuoteItem | null;
  overview?: MarketMonitorMetric;
}) {
  const price = quote?.status !== "unavailable" ? quote?.value : null;
  const fromOverview = price == null && isDisplayable(overview) && overview.unit === "USD/oz" ? overview : null;
  const value = fromOverview ? changeNumber(fromOverview.latest_value) : price;
  const source = fromOverview ? "行情总览 · 独立报价" : quote?.source && goldSourceLabel(quote.source);
  const observed = fromOverview ? fromOverview.latest_date : quote?.observed_at ?? quote?.observation_date;
  const change = fromOverview ? null : formatChangePct(quote?.change_pct);

  return <div>
    <dt>{name}</dt>
    {value == null ? <>
      <dd className="position-caution">暂无报价</dd>
      <p>{quote?.reason ?? "缺少独立现货报价"}</p>
    </> : <>
      <dd>{formatQuotePrice(value, fromOverview ? fromOverview.unit : quote?.unit)}</dd>
      <p>{observed ?? "日期未提供"}{change && ` · ${change}`}{source && <span title={fromOverview ? fromOverview.source ?? undefined : quote?.source ?? undefined}> · {source}</span>}
        {!fromOverview && quote?.status === "partial" && <span className="position-caution"> · 部分可用</span>}
        {!fromOverview && quote?.source_url && <a className="v338-text-link" href={quote.source_url} target="_blank" rel="noopener noreferrer">
          原出处 <ExternalLink size={12} aria-hidden="true" />
        </a>}
      </p>
    </>}
  </div>;
}

function DemandRow({ factor, name, question, evidence }: {
  factor?: MarketStructureFactor;
  name: string;
  question?: string;
  evidence?: string;
}) {
  const available = factor && factor.status !== "unavailable";
  const note = factor?.boundary_note;
  return <tr>
    <th scope="row"><span>{name}</span>{question && <small>{question}</small>}</th>
    <td>
      {available ? <strong>{factor.reading ?? "读数未提供"}</strong>
        : <span className="position-caution">{factor?.reading ?? "暂无观测"}</span>}
      {factor?.status === "partial" && <small>部分可用</small>}
      {(factor?.observed_at || factor?.source) && <small>{[factor.observed_at, factor.source].filter(Boolean).join(" · ")}</small>}
    </td>
    <td>{available || !evidence ? (note && note !== factor?.reading ? note : evidence ?? "—") : evidence}</td>
  </tr>;
}

export function MarketStructureSection({
  onRefreshMonitor,
  metrics,
  sourceTrace = [],
}: {
  onRefreshMonitor?: () => void;
  metrics: MarketMonitorMetric[];
  sourceTrace?: MarketMonitorSourceTraceItem[];
}) {
  const { data, isLoading, isRefreshing, error, refetch } = useMarketStructure();
  const { search } = useLocation();

  const factors = data?.factors ?? [];
  const series = demandSeries.map(spec => ({
    ...spec, factor: spec.keys.map(key => factors.find(f => f.key.toLowerCase() === key)).find(Boolean),
  }));
  const extras = factors.filter(f => !ratioKeys.includes(f.key.toLowerCase())
    && !demandSeries.some(s => s.keys.includes(f.key.toLowerCase())));
  const covered = [...series.map(s => s.factor), ...extras].filter(f => f?.status === "available" && f.reading).length;
  const total = series.length + extras.length;
  const ratio = data?.gold_silver_ratio;
  const ratioFactor = factors.find(f => ratioKeys.includes(f.key.toLowerCase()));
  const hasRatio = ratio?.status === "available" && ratio.same_window === true && ratio.value !== null;
  const loading = isLoading && !data;

  return <div className="market-structure-workspace" data-testid="market-structure-workspace">
    <section className="position-sheet" aria-label="实物需求与贵金属报价">
      <header className="position-header">
        <h2>央行与实物需求</h2>
        <FAStatusPill tone={error || covered < total ? "warn" : "up"}>
          {loading ? "读取中" : error ? data ? "刷新失败 · 保留上次观测" : "需求读取失败" : `${covered} / ${total} 项可核验`}
        </FAStatusPill>
        <button type="button" className="v338-btn v338-btn-sm position-tools" onClick={() => { onRefreshMonitor?.(); refetch(); }} disabled={isLoading || isRefreshing}>
          <RefreshCw size={13} aria-hidden="true" className={isRefreshing ? "animate-spin" : undefined} />
          {isRefreshing ? "正在刷新" : "刷新结构状态"}
        </button>
      </header>
      {error && <p className="position-warning" role="alert">{readableWarning(error.message)}</p>}
      {data?.warnings.map(w => <p className="position-warning" role="status" key={w}>{readableWarning(w)}</p>)}
      {data && <div className="position-demand">
        <p>{covered === 0 ? "现有数据不足以判断实物需求是否增强。" : "各项按自身披露日期展示。"}
          <Link to={{ search, hash: "#market-funds" }} className="market-rail-link">对照 ETF 与管理基金持仓 →</Link>
        </p>
        <table aria-label="结构性需求证据">
          <thead><tr><th>需求指标</th><th>读数与来源</th><th>判断依据</th></tr></thead>
          <tbody>
            {series.map(s => <DemandRow key={s.name} {...s} />)}
            {extras.map(factor => <DemandRow key={factor.key} name={factor.label} factor={factor} />)}
          </tbody>
        </table>
      </div>}
      {!loading && <section className="position-reference" aria-label="贵金属比价">
        <div className="position-subhead">
          <h3>贵金属比价</h3><span>金银比只反映相对价格，不能单独验证实物需求。</span>
        </div>
        <dl>
          <SpotQuote name="现货黄金 · XAUUSD" quote={data?.quotes.xauusd} overview={findMetric(metrics, "XAUUSD")} />
          <SpotQuote name="现货白银 · XAGUSD" quote={data?.quotes.xagusd} overview={findMetric(metrics, "XAGUSD")} />
          <div>
            <dt>金银比 · XAU / XAG</dt>
            <dd>{hasRatio ? formatMetricValue(ratio.value, 2) : "暂不计算"}</dd>
            <p>{hasRatio ? [ratioFactor?.observed_at, ratio.note, ratioFactor?.source].filter(Boolean).join(" · ")
              : ratio?.note ?? "仅在同一观测日的两项报价均可用时展示"}</p>
          </div>
        </dl>
      </section>}
      {sourceTrace.length > 0 && <ResearchDetails className="position-sources" label={`查看行情总览来源（${sourceTrace.length} 条）`}>
        <SourceTracePanel sourceTrace={sourceTrace} />
      </ResearchDetails>}
    </section>
    <div className="market-sub-footer-links">
      <Link className="market-rail-link" to="/gold-mainlines">查看综合研究与数据边界 →</Link>
      <Link className="market-rail-link" to="/cme-options">查看 CME 期权结构 →</Link>
    </div>
  </div>;
}
