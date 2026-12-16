import { ResearchDetails } from "@/components/shared/ResearchDetails";
import type { MarketMonitorMetric, MarketMonitorSourceTraceItem } from "@/types/market-monitor";
import { findMetric, formatMetricValue, marketMonitorStatusLabel, marketMonitorUnitLabel, textOrDash } from "./format";
import { changeDirection, formatSignedChange, isDisplayable, metricChangeUnit } from "./marketMonitorQuality";
import { SourceTracePanel } from "./SourceTracePanel";

const EVIDENCE = [
  { key: "XAUUSD", label: "现货黄金", role: "价格观测" },
  { key: "DXY", label: "美元指数", role: "美元环境" },
  { key: "REAL_10Y", label: "10年实际利率", role: "持金机会成本" },
  { key: "US10Y", label: "10年名义利率", role: "利率环境" },
] as const;

export function MarketEvidenceTable({ metrics, sourceTrace }: {
  metrics: MarketMonitorMetric[];
  sourceTrace: MarketMonitorSourceTraceItem[];
}) {
  const [expandedKey, setExpandedKey] = useState<string | null>(null);
  return (
    <section className="market-evidence" aria-labelledby="market-evidence-title">
      <div className="market-evidence-heading">
        <div>
          <h2 id="market-evidence-title">核心证据</h2>
          <p>展开指标查看依据和限制；不同来源的变化窗口可能不一致。</p>
        </div>
        <span>周变化由接口提供 · 单位分别列示</span>
      </div>
      <div className="market-evidence-table-wrap">
        <table className="market-evidence-table">
          <thead><tr><th scope="col">指标 / 作用</th><th scope="col">最新观测</th><th scope="col">周变化</th><th scope="col">观测日期</th><th scope="col">数据状态</th></tr></thead>
          <tbody>
            {EVIDENCE.map(({ key, label, role }) => {
              const metric = findMetric(metrics, key);
              const displayable = isDisplayable(metric);
              const direction = displayable ? changeDirection(metric.one_week_change) : "missing";
              const unit = displayable ? metricChangeUnit(metric) : null;
              const expanded = expandedKey === key;
              return (
                <Fragment key={key}><tr>
                  <th scope="row"><strong>{label}</strong><span>{key} · {role}</span>
                    <button type="button" className="market-evidence-toggle" aria-label={`${expanded ? "收起" : "查看"}${label}证据`} aria-expanded={expanded} aria-controls={`market-evidence-${key}`} onClick={() => setExpandedKey(expanded ? null : key)}>{expanded ? "收起详情" : "展开详情"}</button>
                  </th>
                  <td className="fa-num">{displayable ? formatMetricValue(metric.latest_value, 4) : "—"}<small>{displayable ? marketMonitorUnitLabel(metric.unit) : "无观测"}</small></td>
                  <td className={`fa-num market-evidence-change market-evidence-change--${direction}`}>
                    {direction === "missing" ? "未提供" : `${formatSignedChange(metric?.one_week_change ?? null)} ${unit ?? "单位待核验"}`}
                  </td>
                  <td>{displayable ? textOrDash(metric.latest_date, "未提供") : "—"}</td>
                  <td><span className="market-evidence-status">{displayable ? marketMonitorStatusLabel(metric.status) : "不可用"}</span></td>
                </tr>
                <tr id={`market-evidence-${key}`} hidden={!expanded} className="market-evidence-detail-row"><td colSpan={5}>
                  {expanded ? <div className="market-evidence-detail-content">
                    <div><strong>{label} · 观测依据</strong><p>观测日期：{displayable ? textOrDash(metric.latest_date, "未提供") : "未提供"} · 状态：{displayable ? marketMonitorStatusLabel(metric.status) : "不可用"}</p><p>周变化的实际起止时间请以来源记录为准；当前日期不能代替变化窗口。</p></div>
                    <div>{(Array.isArray(metric?.source_refs) ? metric.source_refs : []).filter((ref) => typeof ref === "string" && /^GET \/api\//.test(ref)).map((ref) => <p className="market-evidence-ref" key={ref}>{ref}</p>)}
                      {Array.isArray(metric?.source_trace) && metric.source_trace.length ? <SourceTracePanel sourceTrace={metric.source_trace} /> : <p>逐项来源记录未提供；可查看下方汇总来源记录。</p>}
                    </div>
                  </div> : null}
                </td></tr></Fragment>
              );
            })}
          </tbody>
        </table>
      </div>
      <div className="market-evidence-footer">
        <p>单项读数可供观察；同日读数也不自动证明变化窗口一致、因果关系或交易方向。</p>
        <ResearchDetails label="查看数据来源记录"><SourceTracePanel sourceTrace={sourceTrace} /></ResearchDetails>
      </div>
    </section>
  );
}
import { Fragment, useState } from "react";
