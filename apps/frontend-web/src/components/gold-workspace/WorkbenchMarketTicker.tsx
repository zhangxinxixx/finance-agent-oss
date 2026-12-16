import { changeTone, goldSourceLabel, researchTime as beijingTime } from "./goldPresentation";
import type { GoldFact, GoldWorkspace } from "@/types/gold-workspace";
import { goldNumber } from "./GoldEvidenceMatrix";

const TICKER_KEYS = ["DXY", "US10Y", "REAL10Y", "WTI_SPOT"] as const;
const tickerLabel = { DXY: "美元指数", REAL10Y: "10年实际利率", US10Y: "10年美债", WTI_SPOT: "WTI 现货", BRENT: "Brent" };
const displayNumber = (value: number | null, digits = 2) => value === null || !Number.isFinite(value) ? "—" : goldNumber(value, digits);

function tickerStatus(status: GoldFact["status"]): string {
  return ({ fresh: "", recent: "", stale: "数据滞后", unverified: "待核验", unavailable: "暂无数据" }[status]);
}

function compactFactChange(fact: GoldFact) {
  if (fact.change === null || !Number.isFinite(fact.change)) {
    return { text: "涨跌数据缺失", headline: "涨跌暂缺" };
  }
  const amount = fact.change_unit === '%' ? fact.change_abs : fact.change;
  const unit = fact.key === 'XAUUSD' ? '$/oz' : unitLabel(fact.change_unit);
  const absolute = amount === null ? '' : `${amount > 0 ? '+' : ''}${goldNumber(amount)} ${unit}`;
  const percentValue = fact.change_unit === '%' ? fact.change : fact.change_pct;
  const percent = percentValue === null ? '' : `${percentValue > 0 ? '+' : ''}${goldNumber(percentValue)}%`;
  const text = absolute && percent ? `${absolute} (${percent})` : absolute || percent;
  return { text, headline: percent || absolute };
}

function unitLabel(unit: string): string {
  if (unit === 'USD/barrel' || unit === 'USD/bbl') return '美元/桶';
  return ({ index: "点", "%": "%", percent: "%", percentage_points: "百分点", bp: "bp", "USD/bbl": "美元/桶" }[unit] ?? unit);
}

function TickerMetric({ fact, reviewOnly, label, primary = false }: { fact: GoldFact; reviewOnly: boolean; label: string; primary?: boolean }) {
  const change = compactFactChange(fact);
  const verified = !reviewOnly && (fact.status === "fresh" || (!primary && fact.status === "recent"));
  const tone = changeTone(fact.change, verified);
  const observed = beijingTime(fact.observed_at);
  const compactObserved = observed.replace(/:\d{2} 北京时间$/, '').replace('（仅日期）', '');
  const status = [reviewOnly ? '上次记录' : '', fact.market_open === false ? '休市参考' : '', tickerStatus(fact.status)].filter(Boolean).join(' · ');
  const comparison = fact.comparison_date ? `较 ${fact.comparison_date}${fact.comparison_basis === 'provider_utc_daily_close' ? ' UTC 日收盘' : ''}`
    : fact.comparison_basis === 'provider_previous_session' ? '较前交易日收盘 · 源未给日期' : '比较基准缺失';
  return <article className={primary ? 'workbench-ticker-primary' : 'workbench-ticker-metric'} data-fact-key={fact.key}>
    <div className="workbench-ticker-reading"><span className="fa-label">{label}</span><span className="workbench-ticker-status">{status}</span></div>
    <div className="workbench-ticker-reading"><strong className={primary ? 'workbench-price' : 'workbench-number'}>{displayNumber(fact.value)} <small title={primary ? '美元/盎司' : undefined}>{primary ? '$/oz' : unitLabel(fact.unit)}</small></strong>
      <span className={`workbench-ticker-change workbench-ticker-change--${tone === "dim" ? "neutral" : tone}`}>{change.headline}</span></div>
    <div className="workbench-ticker-meta"><span className="fa-faint-text" title={observed}>{compactObserved}</span>
      <details className="home-header-note workbench-ticker-details" onKeyDown={event => { if (event.key === 'Escape') event.currentTarget.open = false; }}>
        <summary aria-label={`${label}数据详情`}>详情</summary>
        <div className="home-header-note-content">
          <p>{label} · {fact.key}</p><p>涨跌：{change.text}</p><p>{comparison}</p>
          <p>观测：{observed}</p><p>来源：{goldSourceLabel(fact.source)}</p>
          <p>采集：{beijingTime(fact.retrieved_at)}</p><p>{fact.interpretation}</p>
        </div>
      </details>
    </div>
  </article>;
}

export function WorkbenchMarketTicker({ data, reviewOnly }: { data: GoldWorkspace; reviewOnly: boolean }) {
  const price = data.price;
  const keys = data.factors.some(fact => fact.key === 'BRENT') ? ['DXY', 'US10Y', 'REAL10Y', 'BRENT'] as const : TICKER_KEYS;
  return <section className="workbench-ticker" aria-label="黄金与宏观行情条">
    <TickerMetric fact={price} reviewOnly={reviewOnly} label="黄金" primary />
    {keys.map(key => {
      const fact = data.factors.find(row => row.key === key);
      return fact ? <TickerMetric key={key} fact={fact} reviewOnly={reviewOnly} label={tickerLabel[key]} /> : <article className="workbench-ticker-metric workbench-ticker-metric--empty" key={key}>
        <span className="fa-label">{tickerLabel[key]}</span><strong className="workbench-number">—</strong><span className="fa-faint-text">暂无可用观测</span>
      </article>;
    })}
  </section>;
}
