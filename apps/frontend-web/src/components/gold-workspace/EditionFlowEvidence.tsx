import { useState } from "react";
import type { CotScope, EditionEvidence } from "@/adapters/editionEvidence";
import type { GoldResearchTopic } from "@/types/gold-workspace";
import { goldSourceLabel } from "./goldPresentation";

function signed(value: number | null, digits = 0) {
  return value == null ? "—" : new Intl.NumberFormat("zh-CN", {
    maximumFractionDigits: digits, signDisplay: "exceptZero",
  }).format(value);
}

/** All marks in one plot share the same unit, scale and zero baseline. */
function ChangePlot({ title, unit, rows, digits = 0 }: {
  title: string; unit: string; digits?: number; rows: { label: string; value: number | null; note?: string }[];
}) {
  const values = rows.flatMap(row => row.value === null ? [] : [Math.abs(row.value)]);
  const extent = Math.max(0, ...values);
  return <figure className="edition-change-plot" aria-label={title}>
    <figcaption><strong>{title}</strong><span>{unit}</span></figcaption>
    <div className="edition-plot-axis" aria-hidden="true"><span/><div><span>{extent > 0 ? signed(-extent, digits) : ""}</span><b>0</b><span>{extent > 0 ? signed(extent, digits) : ""}</span></div><span/></div>
    {rows.map(row => <div className="edition-plot-row" key={row.label}>
      <div className="edition-row-name">{row.label}{row.note && <small>{row.note}</small>}</div>
      <div className="edition-bar-track" aria-hidden="true">{row.value !== null &&
        <i className={row.value < 0 ? "is-negative" : row.value === 0 ? "is-zero" : "is-positive"} style={{ width: extent > 0 ? Math.abs(row.value) / extent * 50 + "%" : 0 }} />}</div>
      <b className="edition-row-value">{row.value === null ? "未提供" : signed(row.value, digits)}</b>
    </div>)}
  </figure>;
}

export function EditionFlowEvidence({ evidence, topic }: { evidence: EditionEvidence; topic?: GoldResearchTopic }) {
  const [selected, setSelected] = useState<CotScope>(evidence.positioning[0]?.scope ?? "futures_only");
  const cot = evidence.positioning.find(item => item.scope === selected);
  const fund = evidence.holdings;
  const periods = [["相邻披露", fund?.day], ["周锚点", fund?.week]] as const;
  return <div className="edition-funding">
    <section className="edition-chart-card"><header><h3>GLD 实物持仓</h3><span>单只信托 · 吨</span></header>
      {fund ? <><p className="edition-reading"><strong>{fund.value?.toLocaleString("zh-CN", { maximumFractionDigits: 2 })}</strong> 吨 <time>{fund.endDate}</time></p>
        <ChangePlot title="同一终点的持仓变化" unit="吨" digits={2} rows={periods.map(([label, anchor]) => ({ label, value: anchor?.change ?? null,
          note: anchor ? anchor.date.slice(5) + " → " + fund.endDate?.slice(5) : undefined }))} />
        <dl className="edition-source-list">{periods.map(([label, anchor]) => <div key={label}><dt>{label}原值</dt><dd>{anchor ? `${anchor.value} → ${fund.value} 吨` : "比较端点不足"}</dd></div>)}</dl>
        <footer>披露来源 {goldSourceLabel(fund.source)} · 吨位变化只描述该信托的持金量。</footer>
      </> : <p role="status">本版没有可核对的 GLD 官方吨位披露。</p>}
    </section>
    <section className="edition-chart-card"><header><h3>CFTC 仓位拆解</h3>
      <div className="analysis-segment" role="group" aria-label="CFTC 报告口径">{(["futures_only", "combined"] as const).map(scope =>
        <button key={scope} type="button" aria-pressed={selected === scope} onClick={() => setSelected(scope)}>{scope === "futures_only" ? "仅期货" : "期货＋期权"}</button>)}</div></header>
      {cot ? <><p className="analysis-caption">{cot.previous ?? "前期未提供"} → {cot.date} · 总未平仓变化 {signed(cot.openInterestChange)} 手</p>
        <ChangePlot title="管理基金两期仓位变化" unit="手" rows={[
          { label: "多头", value: cot.positions[0].long }, { label: "空头", value: cot.positions[0].short }, { label: "净仓", value: cot.positions[0].net },
        ]} />
        <details className="edition-accounts"><summary>核对各类账户的多头、空头和净仓变化</summary><table className="analysis-table">
          <thead><tr>{["账户", "期初净仓", "多头 Δ", "空头 Δ", "净仓 Δ", "期末净仓"].map(col => <th key={col}>{col}</th>)}</tr></thead>
          <tbody>{cot.positions.map(row => <tr key={row.label}><th scope="row">{row.label}</th><td>{row.previousNet?.toLocaleString("zh-CN") ?? "—"}</td><td>{signed(row.long)}</td><td>{signed(row.short)}</td><td>{signed(row.net)}</td><td>{row.currentNet?.toLocaleString("zh-CN") ?? "—"}</td></tr>)}</tbody>
        </table></details><footer>来源 {cot.source === "cftc" ? "CFTC 分类持仓报告" : cot.source} · 正负号表示该类合约数量的增加或减少。</footer>
      </> : <p role="status">该口径缺少已对齐的持仓报告。</p>}
    </section>
    {topic && <section className="edition-reading-note"><div><h3>报告如何解释资金变化</h3><p>{topic.judgment}</p></div>
      <div><h3>哪条证据会改变判断</h3><p>{topic.falsification || topic.alternatives}</p></div></section>}
  </div>;
}
