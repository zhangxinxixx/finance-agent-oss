import { useState, type ReactNode } from "react";
import { Heatmap } from "./Heatmap";
import { Link } from "react-router-dom";
import type { GoldFact, GoldWorkspace } from "@/types/gold-workspace";
import type { MarketAgentRegimeSummary, MarketMonitorMetric, MarketMonitorSourceTraceItem } from "@/types/market-monitor";
import { useReadingChoice } from "@/components/shared/ReadingSurface";
import { ResearchDetails } from "@/components/shared/ResearchDetails";
import { goldSourceLabel, researchTime } from "@/components/gold-workspace/goldPresentation";
import { ArrowRight, ChevronRight } from "lucide-react";
import { legacyGoldImpact } from "@/components/shared/goldImpactPresentation";
import { factorChanges, metricDelta, metricReading } from "@/components/research/MetricHistory";
import { SourceTracePanel } from "./SourceTracePanel";
import { formatMetricValue, marketMonitorStatusLabel, marketMonitorMetricLabel, priceText } from "./format";
import { isDisplayable, isVerifiedCurrent, shortDate, metricChangeUnit, formatSignedChange } from "./marketMonitorQuality";

function observedFact(metric: MarketMonitorMetric | undefined, factors?: GoldFact[]) {
  if (!isDisplayable(metric) || metric.is_synthetic || !metric.latest_date) return;
  return factors?.find(fact => fact.key === (metric.source_symbol ?? metric.key) && fact.unit === metric.unit
    && fact.observed_at === metric.latest_date && fact.value === metric.latest_value
    && (isVerifiedCurrent(metric) || fact.status === "stale"));
}

const qualityLabels = { stale: "陈旧", unavailable: "缺失", unverified: "待核验", fresh: "新鲜", recent: "近期" };
const unitLabels: Record<string, string> = { index: "点", "USD/bbl": "美元/桶", "USD/barrel": "美元/桶", B: "十亿美元", tonnes: "吨", contracts: "张" };

function status(metric?: MarketMonitorMetric, fact?: GoldFact) {
  if (fact && fact.status !== "fresh" && fact.status !== "recent") return qualityLabels[fact.status];
  if (!isDisplayable(metric)) return "不可用";
  if (metric.status !== "ok") return marketMonitorStatusLabel(metric.status);
  return fact ? qualityLabels[fact.status] : "独立观测";
}

function value(metric?: MarketMonitorMetric) {
  if (!isDisplayable(metric)) return "—";
  const unit = unitLabels[metric.unit] ?? metric.unit;
  return formatMetricValue(metric.latest_value, 4) + (unit === "%" ? unit : " " + (unit || "单位待核"));
}

function change(metric: MarketMonitorMetric | undefined, period: "one_week_change" | "one_month_change") {
  if (!isDisplayable(metric)) return "—";
  const delta = metric[period];
  if (typeof delta === "number" && Number.isFinite(delta) && (unitLabels[metric.unit] || metric.unit === "%" || metric.unit === "USD/oz")) {
    return metric.unit === "%" ? metricDelta(delta * 100, "bp") : metricDelta(delta, metric.unit);
  }
  const unit = metricChangeUnit({ ...metric, one_week_change: delta });
  const signed = formatSignedChange(delta);
  return unit && signed !== "—" ? signed + " " + unit : "—";
}

function undatedClose(fact?: GoldFact) {
  return fact?.comparison_basis === "provider_previous_session" && !fact.comparison_date;
}

function MarketLead({ metrics, factors, phase }: { metrics: MarketMonitorMetric[]; factors?: GoldFact[]; phase?: string | null }) {
  const facts = ["REAL_10Y", "DXY", "COT_GOLD_NET"].map(key => observedFact(metrics.find(m => m.key === key), factors))
    .filter((fact): fact is GoldFact => fact?.status === "fresh" || fact?.status === "recent");
  const focus = facts.find(fact => fact.change_window === "1d" && fact.change != null && fact.comparison_date);
  return <div className="market-lead">
    <div className="market-lead-kicker">{phase ? "阶段模型 · " + phase : "黄金定价 · 近期变化"}</div>
    <h2>{focus ? focus.label + focus.short_term_summary.replace(/。$/, "") : "利率与美元的短线影响待核实"}</h2>
    <div className="market-lead-facts">
      {facts.map(fact => {
        const impactTone = legacyGoldImpact(fact.impact, false, fact.status).tone;
        return <span key={fact.key}>
          {shortDate(fact.observed_at)} · {fact.key === "COT_GOLD_NET" ? "CFTC 仅期货净仓" : fact.label}
          {fact.change != null && fact.change_unit && (fact.change_window === "1w" || (fact.change_window === "1d" && fact.comparison_date))
            ? <>{fact.change_window === "1w" ? " 周变动 " : " 日变动 "}<b data-impact={impactTone}>{metricDelta(fact.change, fact.change_unit)}</b></>
            : <> <b>{metricReading(fact.value, fact.unit)}</b>{undatedClose(fact) && "（前收日待核）"}</>}
        </span>;
      })}
    </div>
  </div>;
}

export function CrossAssetQuotes({ metrics, workspace, history, phase }: {
  metrics: MarketMonitorMetric[]; workspace?: GoldWorkspace | null; history?: boolean; phase?: string | null;
}) {
  const metric = metrics.find(m => m.key === "XAUUSD");
  const spot = workspace?.price.key === "XAUUSD" ? workspace.price : null;
  const amount = spot ? (spot.status === "unavailable" ? null : spot.value)
    : isDisplayable(metric) ? metric.latest_value : null;
  const time = spot ? researchTime(spot.observed_at).replace(/:00 北京时间$/, " 北京时间") : metric?.latest_date;
  const unit = spot ? spot.unit : metric?.unit;
  const comparable = spot && amount != null && spot.status !== "unverified" && spot.comparison_value != null
    && spot.comparison_reason !== "same_source_previous_close_missing";
  const delta = comparable ? spot.change_pct ?? (spot.change_unit === "%" ? spot.change : null) : null;
  return <div className="cross-asset-quotes" aria-label="各资产最近观测">
    <div className="market-spot">
      <div className="market-spot-label">黄金现货 <small>XAUUSD</small>
        <span data-state={spot?.status}>{spot?.market_open === false && "休市参考 · "}{spot ? qualityLabels[spot.status] : status(metric)}</span>
      </div>
      <div className="market-spot-value"><strong>{typeof amount === "number" ? priceText(amount) : amount || "—"}</strong>
        <small>{unit === "USD/oz" ? "美元/盎司" : unit || "单位待核"}</small>
        {delta != null && <b data-change-dir={delta > 0 ? "up" : delta < 0 ? "down" : undefined}>{priceText(delta, true)}%</b>}
      </div>
      {comparable && <div className="market-spot-base">
        较 {spot.comparison_basis === "provider_utc_daily_close" && spot.comparison_date
          ? shortDate(spot.comparison_date) + " UTC 收盘" : "参考价"} {priceText(spot.comparison_value)}
        {spot.change_abs != null && <b data-change-dir={spot.change_abs > 0 ? "up" : spot.change_abs < 0 ? "down" : undefined}>{priceText(spot.change_abs, true)} {unit === "USD/oz" ? "美元" : unit}</b>}
      </div>}
      {spot?.comparison_reason === "same_source_previous_close_missing" && <small>缺同源前收，涨跌暂缺</small>}
      <small>{time || "观测日待核"}{spot?.source && " · " + goldSourceLabel(spot.source)}</small>
    </div>
    {history ? <dl className="market-reference-quotes">
      {["DXY", "BRENT"].map(key => {
        const item = metrics.find(m => m.key === key);
        const fact = observedFact(item, workspace?.factors);
        return <div key={key}><dt>{key === "DXY" ? "美元指数" : "Brent 原油"} · 最近报价</dt>
          <dd>{value(item)}</dd><small>{item?.latest_date || "日期缺失"} · {status(item, fact)}</small>
        </div>;
      })}
    </dl> : <MarketLead metrics={metrics} factors={workspace?.factors} phase={phase} />}
  </div>;
}

const drivers = [
  ["REAL_10Y", "10Y 实际利率", "黄金不付息。实际利率下降会减少持金时放弃的利息。只要实际利率仍为正，这项成本就还在。"],
  ["DXY", "美元指数", "黄金以美元计价。美元走弱时，其他货币的购买力通常提高。还要核对实际利率和金价反应。"],
  ["US10Y", "10Y 名义利率", "名义利率同时包含实际利率和通胀补偿。对照这两项，才能分辨持金成本的变化。"],
  ["US02Y", "2Y 名义利率", "短端利率反映市场对近期政策路径的定价。可结合政策预期，核对利率变化能否延续。"],
  ["T10YIE", "10Y 通胀补偿", "通胀补偿包含通胀预期和风险溢价。要判断黄金的持有成本，还需查看实际利率。"],
  ["COT_GOLD_NET", "CFTC 净仓·仅期货", "管理基金净仓反映期货资金的配置变化。净仓增加既可能来自多头加仓，也可能来自空头减仓。周报有披露时滞。"],
  ["GLD_HOLDINGS", "GLD 持金量", "GLD 持金量反映单只黄金 ETF 的实物持仓。可与期货净仓对照，观察两类资金的配置是否一致。"],
  ["RESERVES", "银行准备金", "准备金反映银行体系的资金缓冲。需要同时看财政账户、逆回购和隔夜融资利率，才能判断资金松紧。"],
  ["BRENT", "Brent 原油", "油价上涨可能同时带来通胀压力和避险需求。要分辨哪种影响更强，需同时核对利率与金价。"],
  ["HY_OAS", "高收益信用利差", "利差走阔说明市场要求更高的风险补偿。避险需求与流动性压力对黄金的影响可能相反。"],
] as const;

type Driver = typeof drivers[number];
type DriverRow = { driver: Driver; metric?: MarketMonitorMetric; fact?: GoldFact };

function broaderImpact(fact?: GoldFact) {
  if (!fact || !["fresh", "recent"].includes(fact.status) || fact.macro_effect.basis === "unavailable") return null;
  const impact = legacyGoldImpact(fact.macro_effect.impact);
  if (fact.macro_effect.basis === "holding_cost_level") {
    if (impact.tone === "down") return { ...impact, label: "成本压制" };
    if (impact.tone === "up") return { ...impact, label: "成本缓解" };
  }
  return { ...impact, label: "近月" + impact.label };
}

/** Show independently reported movements together only when both comparison dates agree. */
function RatesComparison({ rows }: { rows: DriverRow[] }) {
  const rates = ["US10Y", "T10YIE", "REAL_10Y"].map(key => rows.find(r => r.driver[0] === key)?.fact);
  const first = rates[0];
  if (!first?.comparison_date || !rates.every(fact => fact && ["fresh", "recent"].includes(fact.status)
    && fact.change_window === "1d" && fact.change_unit === "bp" && fact.change != null
    && fact.comparison_date === first.comparison_date && fact.observed_at === first.observed_at)) return null;
  return <section className="market-rate-comparison">
    <h4>10Y 利率同日对照 <small>{shortDate(first.comparison_date)} 至 {shortDate(first.observed_at)}</small></h4>
    <dl>{rates.map((fact, index) => fact && fact.change != null && <div key={fact.key}>
      <dt>{["名义利率", "通胀补偿", "实际利率"][index]}</dt>
      <dd data-impact={legacyGoldImpact(fact.impact, false, fact.status).tone}>{metricDelta(fact.change, fact.change_unit)}</dd>
    </div>)}</dl>
  </section>;
}

function DriverReading({ driver, metric, fact, watch, rows, policy }: DriverRow & {
  rows: DriverRow[]; policy?: ReactNode; watch?: GoldWorkspace["environment_watch"];
}) {
  const current = fact?.status === "fresh" || fact?.status === "recent";
  const condition = current && watch?.conditions.find(item => item.key === fact.key);
  const undated = undatedClose(fact);
  return <aside id="market-driver-reading" className="market-driver-reading" aria-live="polite" aria-atomic="true">
    <header><h3>{driver[1]}</h3><span>{fact?.source === "cftc" ? "CFTC · 管理基金" : fact?.source ? goldSourceLabel(fact.source) : "独立观测"}</span></header>
    <p className="market-driver-dates">
      {fact?.comparison_value != null && <>{undated ? "前收" : shortDate(fact.comparison_date)} {metricReading(fact.comparison_value, fact.unit)}
        <ArrowRight size={14} aria-label="变为" /></>}
      {shortDate(metric?.latest_date)} <b>{value(metric)}</b>
    </p>
    {undated && <small>供应商未给出前收日期，无法确认同日联动。</small>}
    <p>{driver[2]}</p>
    {["REAL_10Y", "US10Y", "T10YIE"].includes(driver[0]) && <RatesComparison rows={rows} />}
    {!current && <p className="market-driver-gap">{fact?.status === "stale"
      ? "该项观测已陈旧，需等更新后再判断对黄金的影响。"
      : "缺少同一观测的有效解读，短线影响待核验。"}</p>}
    {condition && <section className="market-driver-watch">
      <h4>下一次观测</h4>
      <p><b data-impact="up">支撑黄金</b>{condition.supportive_condition}</p>
      <p><b data-impact="down">压制黄金</b>{condition.pressure_condition}</p>
      <small>仅作同口径比较，仍需金价验证。</small>
    </section>}
    {current && !condition && !undated && <p>{fact.short_term_summary}</p>}
    {["REAL_10Y", "US10Y", "US02Y", "T10YIE"].includes(driver[0]) && policy}
    <div className="market-reading-links">
      {driver[0] === "COT_GOLD_NET" || driver[0] === "GLD_HOLDINGS"
        ? <Link to={"/market-monitor" + (driver[0] === "COT_GOLD_NET" ? "?cot=futures_only" : "") + "#market-funds"}>
            查看资金持仓 <ArrowRight size={13} aria-hidden="true" /></Link>
        : <Link to="/market-monitor#market-factors">全部因子与依据 <ArrowRight size={13} aria-hidden="true" /></Link>}
      {metric?.snapshot_id && <details><summary>快照编号</summary><code>{metric.snapshot_id}</code></details>}
    </div>
  </aside>;
}

export function CrossAssetDrivers({ metrics, research, factors, watch, policy }: {
  policy?: ReactNode;
  metrics: MarketMonitorMetric[]; research?: MarketAgentRegimeSummary | null; factors?: GoldFact[]; watch?: GoldWorkspace["environment_watch"];
}) {
  const historical = research?.summary && research.createdAt && (research.snapshotId || research.runId) ? research : null;
  const rows = drivers.map(driver => {
    const metric = metrics.find(m => m.key === driver[0]);
    return { driver, metric, fact: observedFact(metric, factors) };
  });
  const [selected, setSelected] = useReadingChoice<string | null>("market-driver", null);
  const active = rows.find(row => row.driver[0] === selected) ?? rows.find(row => row.fact?.status === "fresh" || row.fact?.status === "recent")
    ?? rows.find(row => isDisplayable(row.metric)) ?? rows[0];
  return <div className="cross-asset-drivers">
    <div className="market-driver-table">
      <table aria-label="关键市场变化与黄金短线和宏观影响">
        <thead><tr><th>指标</th><th>最近读数</th><th>日变动</th><th>周变动</th><th>月变动</th><th>短线影响</th><th>宏观影响</th><th>观测日</th></tr></thead>
        <tbody>{rows.map(row => {
          const { driver: [key, label], metric, fact } = row;
          const day = fact && factorChanges(fact)[0];
          const undated = undatedClose(fact);
          const impact = undated ? {label:"日期待核", tone:"dim"} : legacyGoldImpact(fact?.impact, false, fact?.status);
          const stale = fact?.status === "stale";
          const broader = broaderImpact(fact);
          return <tr key={key} data-active={active === row} data-stale={stale} onClick={() => setSelected(key)}>
            <th scope="row"><button type="button" aria-controls="market-driver-reading" aria-pressed={active === row}>
              <ChevronRight size={15} aria-hidden="true" />{label}</button></th>
            <td>{value(metric)}</td>
            <td data-impact={!stale && !undated && day ? impact.tone : undefined}>{day ? metricDelta(day.value, day.unit) : "—"}{undated && <small>前收日未提供</small>}</td>
            <td>{change(metric, "one_week_change")}</td><td>{change(metric, "one_month_change")}</td>
            <td data-impact={impact.tone}>{stale ? "待更新" : fact?.change_window === "1w" ? "周度" + impact.label : impact.label}</td>
            <td data-impact={broader?.tone ?? "dim"}>{broader?.label ?? "—"}</td>
            <td><small title={metric?.latest_date ?? undefined}>{shortDate(metric?.latest_date)} · {status(metric, fact)}</small></td>
          </tr>;
        })}</tbody>
      </table>
      <div className="market-driver-note">选择指标查看传导和验证条件。利率变动以基点（bp）计。各项独立比较，相关利率不重复计权。</div>
      {historical && <ResearchDetails label="历史研究摘要">
        <p>{historical.summary}</p><p>{researchTime(historical.createdAt)} · 仅供复盘</p>
      </ResearchDetails>}
    </div>
    <DriverReading {...active} policy={policy} rows={rows} watch={watch} />
  </div>;
}

export function CrossAssetObservationTable({ metrics, sourceTrace }: {
  metrics: MarketMonitorMetric[]; sourceTrace: MarketMonitorSourceTraceItem[];
}) {
  const [heatmap, setHeatmap] = useState(false);
  return <ResearchDetails className="cross-asset-observations" label={`全部市场观测与来源（${metrics.length}）`}>
    <div className="market-yields-head">
      <div className="v338-seg" role="group" aria-label="观测展示方式">
        <button type="button" className={!heatmap ? "active" : ""} aria-pressed={!heatmap} onClick={() => setHeatmap(false)}>读数与变化</button>
        <button type="button" className={heatmap ? "active" : ""} aria-pressed={heatmap} onClick={() => setHeatmap(true)}>周变化热图</button>
      </div>
      <p>各源观测日不同，周、月变化的实际起止日未提供。</p>
    </div>
    {heatmap ? <Heatmap metrics={metrics} /> :
    <div className="cross-asset-table-scroll"><table>
      <thead><tr><th>指标</th><th>读数</th><th>周变动</th><th>月变动</th><th>观测日</th><th>来源与版本</th></tr></thead>
      <tbody>{metrics.map(metric => <tr key={metric.key}>
        <th scope="row">{marketMonitorMetricLabel(metric.key, metric.label)}<small>{metric.key}</small></th>
        <td>{value(metric)}</td><td>{change(metric, "one_week_change")}</td><td>{change(metric, "one_month_change")}</td>
        <td>{metric.latest_date || "—"} · {marketMonitorStatusLabel(metric.status)}</td>
        <td>{metric.source || metric.source_refs?.join(" · ") || "来源未提供"}
          <small>{[metric.snapshot_id, metric.source_version].filter(Boolean).join(" · ")}</small></td>
      </tr>)}</tbody>
    </table></div>}
    <SourceTracePanel sourceTrace={sourceTrace} />
  </ResearchDetails>;
}
