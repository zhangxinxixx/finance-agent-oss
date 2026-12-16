import type { CMEFrozenComparisonData } from "@/adapters/cmeReportEvidence";
import { formatCompactNumber, formatNumber } from "./cmeOptionsFormat";

function points(value: number | null, unit: string) {
  return value === null ? "—" : formatNumber(value * 100, 2) + unit;
}

export function CMEFrozenComparison({ data }: { data: CMEFrozenComparisonData }) {
  return <section className="ws-panel cme-attribution">
    <div className="ws-panel-head">
      <h2>同阶段公告对比</h2>
      <span className="ws-panel-sub">{data.previousDate} → {data.currentDate} · {data.phase === "FINAL" ? "均为终版" : "均为初步公告"}</span>
    </div>
    <p className="fa-body-text">报告全范围净 GEX　<strong>{formatCompactNumber(data.previousNet, "美元", 2, true)} → {formatCompactNumber(data.currentNet, "美元", 2, true)}</strong> · GC 变动 1%</p>
    {data.effects.length ? <>
      <dl className="cme-effects">
        {data.effects.map(({ label, value }) => <div key={label}>
          <dt>{label}</dt><dd title={formatNumber(value, 2) + " 美元"}>{formatCompactNumber(value, "美元", 2, true)}</dd>
        </div>)}
      </dl>
      <p className="q-note">从左到右依次替换因素，仅分解两期共有的 {formatNumber(data.commonLegs)} 条期权腿。新增 {formatNumber(data.newLegs)} 条、移出 {formatNumber(data.removedLegs)} 条另计。替换顺序会影响各项贡献。</p>
    </> : <p className="q-note">本版未提供完整的共同期权腿归因。</p>}
    <details className="cme-more">
      <summary>分月看涨、看跌隐波与偏斜 · 两期对照</summary>
      <div className="c335-table-wrap">
        <table className="c335-table">
          <thead><tr>
            <th>期权月 / 标的</th><th>公告日</th><th>平值 IV</th>
            {[25, 10].flatMap(delta => [
              <th key={delta + "p"} data-option-side="PUT">{delta}Δ 看跌</th>,
              <th key={delta + "c"} data-option-side="CALL">{delta}Δ 看涨</th>,
              <th key={delta + "s"}>{delta}Δ 看跌−看涨</th>,
            ])}
          </tr></thead>
          <tbody>{data.months.flatMap(m => ([m.previous, m.current].map((row, i) => (
            <tr key={m.expiry + i}>
              <td>{m.expiry} / {m.underlying}</td><td>{i ? data.currentDate : data.previousDate}</td>
              <td>{points(row.atm, "%")}</td>
              <td data-option-side="PUT">{points(row.put25, "%")}</td><td data-option-side="CALL">{points(row.call25, "%")}</td>
              <td>{points(row.skew25, " 个百分点")}</td>
              <td data-option-side="PUT">{points(row.put10, "%")}</td><td data-option-side="CALL">{points(row.call10, "%")}</td>
              <td>{points(row.skew10, " 个百分点")}</td>
            </tr>
          ))))}</tbody>
        </table>
      </div>
    </details>
  </section>;
}
