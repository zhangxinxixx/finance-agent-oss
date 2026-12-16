import type { CMEBulletinPhase, CMEOptionsDecisionResponse, CMEOptionsDecisionScenarioPath, CMEOptionsResponse } from "../../types/cme-options";
import { fmtSigned, formatCompactNumber, formatNumber, translateDecisionText } from "./cmeOptionsFormat";
import { coordinateLabel } from "./CMEOptionsEvidenceCharts";

export function CMEPathList({ paths }: { paths: CMEOptionsDecisionScenarioPath[] }) {
  if (!paths.length) return <p className="q-note">当前交易日暂无情景推演记录。</p>;
  return <div className="cme-paths">
    {paths.map(path => <section key={path.path_id}>
      <h3>{translateDecisionText(path.label)} <small>{translateDecisionText(path.status)}</small></h3>
      <p><b>触发</b>{path.triggers.map(translateDecisionText).join("；") || "未提供"}</p>
      <p><b>失效</b>{path.invalidation.map(translateDecisionText).join("；") || "未提供"}</p>
      <small>{coordinateLabel(path.coordinate_space)} · 参考位 {path.targets.map(t => formatNumber(t, 1)).join(" / ") || "—"}</small>
    </section>)}
  </div>;
}

const wallStatus = {
  new: "新入候选", invalidated: "移出候选", strengthening: "增强", weakening: "减弱", stable: "持平",
};

type ReadingProps = { snapshot: CMEOptionsResponse; decision: CMEOptionsDecisionResponse | null };

export function phaseName(phase: CMEBulletinPhase | null | undefined) {
  return phase === "PRELIMINARY" ? "初步" : phase === "FINAL" ? "终版" : "阶段未记录";
}

export function snapshotPhase(snapshot: CMEOptionsResponse) {
  const phase = snapshot.data_source.status;
  return phase === "PRELIM" ? "PRELIMINARY" : phase === "FINAL" ? "FINAL" : null;
}

export function comparisonDates(snapshot: CMEOptionsResponse, decision: CMEOptionsDecisionResponse) {
  const day = decision.meta.previous_trade_date;
  if (!day) return "前期日期未记录";
  const previous = snapshot.data_source.history_phases?.[day];
  return `${day} ${phaseName(previous)} → ${snapshot.trade_date} ${phaseName(snapshotPhase(snapshot))}`;
}

export function CMEWallChanges({ snapshot, decision, expiry, anchor, width }: ReadingProps & {
  expiry?: string; anchor: number | null; width: number;
}) {
  if (decision?.wall_change_reason === "wall_scoring_method_changed") {
    return <p className="q-note">两期墙位评分的协议成交口径不同，本期不比较分数。</p>;
  }
  const rows = decision?.wall_changes.filter(row => (!expiry || row.expiry === expiry) &&
    (!width || anchor == null || Math.abs(row.strike - anchor) <= width));
  if (!decision || !rows?.length) return <p className="q-note">本窗口没有可比较的墙位变动记录。</p>;
  return <section className="cme-wall-changes">
    <div className="ws-panel-head">
      <h2>墙位变化</h2>
      <span className="ws-panel-sub">{comparisonDates(snapshot, decision)} · 所选窗口内已记录 {rows.length} 档</span>
    </div>
    <table className="c335-table">
      <thead><tr><th>期权月</th><th>行权价</th><th>方向</th><th>前次评分</th><th>本次评分</th><th>变化</th></tr></thead>
      <tbody>{rows.map(row =>
        <tr key={row.expiry + "|" + row.strike + "|" + row.side}>
          <td>{row.expiry}</td><td>{formatNumber(row.strike)}</td>
          <td data-option-side={row.side}>{row.side === "CALL" ? "看涨" : row.side === "PUT" ? "看跌" : "双侧"}</td>
          <td>{formatNumber(row.previous_wall_score, 2)}</td><td>{formatNumber(row.current_wall_score, 2)}</td>
          <td>{wallStatus[row.trend]}{row.wall_score_change_1d !== null && " " + fmtSigned(row.wall_score_change_1d, 2)}</td>
        </tr>)}</tbody>
    </table>
  </section>;
}

export const changeReasons: Record<string, string> = {
  previous_snapshot_unavailable: "前一交易日没有通过核验的研究快照",
  snapshot_identity_mismatch: "两期快照的日期或版次无法核对",
  no_matching_expiries: "两期没有共同的期权月",
  comparison_method_mismatch: "两期估值方法不同",
  selected_expiry_window_changed: "到期月已切换，仅对比共同月份",
  selected_expiry_gex_unavailable: "研究月份的 GEX 覆盖不足",
  metric_coverage_unavailable: "没有覆盖充分且口径一致的分月指标",
  metric_coverage_partial: "仅列可比月份，缺少可比依据的指标留空",
};

function gex(value: number | null) {
  return formatCompactNumber(value, "美元", 2, true);
}

export function pointChange(value: number | null) {
  return fmtSigned(value, value !== null && value !== 0 && Math.abs(value) < 0.01 ? 4 : 2);
}

export function CMEAggregateChanges({ snapshot, decision }: ReadingProps) {
  const change = decision?.gamma_changes;
  if (!decision || !change || (change.net_gex_change_1d === null && change.gamma_zero_change_1d === null)) return null;
  return <div className="cme-daily-changes">
    <span>各期研究合计 · {comparisonDates(snapshot, decision)}</span>
    {change.net_gex_change_1d !== null && <b>净 GEX {gex(change.net_gex_previous)} → {gex(decision.gamma_summary.net_gex)}（{gex(change.net_gex_change_1d)}）</b>}
    {change.gamma_zero_change_1d !== null && <b>零点 {formatNumber(change.gamma_zero_previous, 1)} → {formatNumber(decision.gamma_summary.gamma_zero, 1)} 美元/盎司</b>}
  </div>;
}

export function resolveExpiryComparison(snapshot: CMEOptionsResponse, decision: CMEOptionsDecisionResponse | null) {
  if (!decision || snapshot.observation_only) return null;
  const data = decision.expiry_comparison;
  if (!data || data.status === "unavailable") return data;
  const historyPhase = snapshot.data_source.history_phases?.[data.previous_trade_date];
  if (data.current_phase !== snapshotPhase(snapshot) ||
      (historyPhase !== undefined && historyPhase !== data.previous_phase) ||
      data.items.some(row => !snapshot.data_source.expiries.includes(row.expiry))) {
    return { status: "unavailable", reason: "snapshot_identity_mismatch" } as const;
  }
  return data;
}

export function CMEExpiryChanges({ snapshot, decision, metric }: ReadingProps & { metric: "gex" | "iv" }) {
  if (!decision || snapshot.observation_only) return null;
  const data = resolveExpiryComparison(snapshot, decision);
  const isGex = metric === "gex";
  const title = isGex ? "分月净 GEX 变化" : "分月 IV 与偏斜变化";
  const note = (text: string) => <p className="q-note">{title}暂缺，{text}。</p>;
  if (!data) return isGex ? note("本版未保存两期分月对照")
    : <p className="q-note">本版没有上期分月对照，只能比较当期定价，无法判断下跌保护是否在变贵。</p>;
  if (data.status === "unavailable") return note(changeReasons[data.reason] ?? "本版没有可比记录");
  const range = snapshot.parameters.analysis_range;
  const before = data.previous_strike_range, now = data.current_strike_range;
  const matched = isGex && Boolean(before || now || data.items.some(row => row.matched_gex));
  if (matched && (!before || !now || now[0] !== range?.strike_min || now[1] !== range.strike_max)) {
    return note("研究区间与当前快照无法核对");
  }
  const rows = data.items.filter(row => {
    if (!isGex) return [row.atm_iv_change_pp, row.put_25d_change_pp, row.call_25d_change_pp, row.skew_25d_change_pp,
      row.put_10d_change_pp, row.call_10d_change_pp, row.skew_10d_change_pp].some(value => value !== null);
    const current = snapshot.gex.by_expiry[row.expiry]?.summary?.net_gex;
    if (current == null) return false;
    if (matched) return row.matched_gex !== null;
    return row.net_gex_change !== null && row.net_gex_previous !== null && row.net_gex_current === current;
  });
  if (!rows.length) return note(isGex ? "两期敞口覆盖或行权价范围无法核对" : "两期缺少可比的隐含波动率");
  return <section className="ws-panel cme-expiry-changes">
    <div className="ws-panel-head">
      <h2>{title}{matched && " · 共同期权腿"}</h2>
      <span className="ws-panel-sub">{data.previous_trade_date} {phaseName(data.previous_phase)} → {snapshot.trade_date} {phaseName(data.current_phase)}
        {isGex ? " · GC 变动 1%" : " · 单位为百分点，偏斜为看跌 IV − 看涨 IV"}</span>
    </div>
    {!isGex && rows.some(row => row.skew_explanation) && <div className="cme-skew-readings">
      {rows.map(row => row.skew_explanation && <p key={row.expiry}><b>{row.expiry}</b>　{row.skew_explanation}</p>)}
    </div>}
    <div className="c335-table-wrap">
      <table className="c335-table" aria-label={title}>
        <thead><tr>
          <th>期权月</th>
          {isGex ? <>
            {matched && <><th>共同腿数</th><th>上期排除</th><th>本期排除</th></>}
            <th>上期净 GEX</th><th>本期净 GEX</th><th>变化</th>
          </> : <>
            <th>平值 IV</th>
            {[25, 10].flatMap(delta => [
              <th key={delta + "p"} data-option-side="PUT">{delta}Δ 看跌</th>,
              <th key={delta + "c"} data-option-side="CALL">{delta}Δ 看涨</th>,
              <th key={delta + "s"}>{delta}Δ 偏斜</th>,
            ])}
          </>}
        </tr></thead>
        <tbody>{rows.map(row => {
          const values = row.matched_gex ?? row;
          return <tr key={row.expiry}>
          <td>{row.expiry}</td>
          {isGex ? <>
            {matched && <><td>{formatNumber(row.matched_gex?.common_legs)}</td>
              <td>{formatNumber(row.matched_gex?.previous_excluded_legs)}</td><td>{formatNumber(row.matched_gex?.current_excluded_legs)}</td></>}
            <td>{gex(values.net_gex_previous)}</td><td>{gex(values.net_gex_current)}</td><td>{gex(values.net_gex_change)}</td>
          </> : <>
            <td>{pointChange(row.atm_iv_change_pp)}</td>
            <td data-option-side="PUT">{pointChange(row.put_25d_change_pp)}</td>
            <td data-option-side="CALL">{pointChange(row.call_25d_change_pp)}</td>
            <td>{pointChange(row.skew_25d_change_pp)}</td>
            <td data-option-side="PUT">{pointChange(row.put_10d_change_pp)}</td>
            <td data-option-side="CALL">{pointChange(row.call_10d_change_pp)}</td>
            <td>{pointChange(row.skew_10d_change_pp)}</td>
          </>}
        </tr>;
        })}</tbody>
      </table>
    </div>
    {matched && before && now && <p className="q-note">研究行权价区间从 {before.map(n => formatNumber(n)).join("–")} 移至 {now.map(n => formatNumber(n)).join("–")}。
      仅比较两期同月、同行权价、同方向的模型腿，合计与各期完整样本有差别。</p>}
    {data.status === "partial" && data.reason !== "strike_window_changed" && <p className="q-note">{changeReasons[data.reason] ?? "仅部分月份或指标可比"}。</p>}
  </section>;
}
