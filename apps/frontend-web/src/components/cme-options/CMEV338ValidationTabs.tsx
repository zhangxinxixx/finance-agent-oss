import { CMEPathList } from "./CMEReportReadings";
import { useMemo } from "react";
import type { useCMEQuality } from "../../hooks/useCMEQuality";
import { CMEQualityContext } from "./CMEQualityContext";
import { coordinateLabel, isGcFuturesCoordinate, roleLabel } from "./CMEOptionsEvidenceCharts";
import {
  formatCMEExpiryLabel,
  formatNumber,
  fmtSigned,
  translateDecisionText,
} from "./cmeOptionsFormat";
import {
  resolveAnchorPrice,
  type CMEV338SharedProps,
} from "./CMEV338ChainTabs";

type CMEQualityState = ReturnType<typeof useCMEQuality>;

function formatPrice(value: number | null | undefined, digits = 2): string {
  return formatNumber(value, digits);
}

function translateStrategyStatus(status: string | null | undefined): string {
  if (status === "available") return "条件就绪";
  if (status === "partial") return "部分就绪";
  return "暂未就绪";
}

/* ── 9. 关键位复核 (levels) ───────────────────────────────────────────────── */
export function CMEV338LevelsTab({ snapshot, decision, selectedExpiry, onNavigateTab }: CMEV338SharedProps) {
  const anchor = resolveAnchorPrice(snapshot, decision, selectedExpiry);
  const keyLevels = decision?.key_levels ?? [];
  const paths = decision?.scenario_paths ?? [];
  const intraday = decision?.intraday_strategy;
  const swing = decision?.swing_strategy;

  return (
    <div className="c335-view">
      <section className="ws-take">
        <div className="ws-kicker">关键位复核与情景路径</div>
        <p>
          {decision?.structure_summary?.summary
            ? translateDecisionText(decision.structure_summary.summary)
            : "核对各结构关键位相对于当前期货锚点的位置变化，并结合三路径条件评估有效区间与失效边界。"}
        </p>
      </section>

      <div className="ws-metrics">
        <div>
          <span>报告期货锚点</span>
          <strong>{formatPrice(decision?.price_context?.report_p0 ?? anchor.price, 2)}</strong>
          <small>{decision?.price_context?.report_p0_source === "pg62_futures_settlement" ? "PG62 期货结算" : decision?.price_context?.report_p0_source || "GC 期货基准"}</small>
        </div>
        <div>
          <span>实时参考价</span>
          <strong>{formatPrice(decision?.price_context?.live_p0, 2)}</strong>
          <small>{decision?.price_context?.live_price_status === "fresh" ? "实时可用" : "非同窗或待更新"}</small>
        </div>
        <div>
          <span>关键结构位</span>
          <strong>{keyLevels.length}</strong>
          <small>区分期货与现货坐标</small>
        </div>
        <div>
          <span>情景路径</span>
          <strong>{paths.length}</strong>
          <small>日内 {translateStrategyStatus(intraday?.status)}</small>
        </div>
      </div>

      <section className="ws-panel">
        <div className="ws-panel-head">
          <h2>关键位与失效条件</h2>
          <span className="ws-panel-sub">美元/盎司 · 角色有变化时显示原角色和当前角色</span>
        </div>
        <div className="c335-table-wrap">
          <table className="c335-table">
            <thead>
              <tr>
                <th>价位 / 区间</th>
                <th>角色</th>
                <th>距报告基准</th>
                <th>距当前参考价</th>
                <th>到期范围</th>
                <th>依据 / 失效条件</th>
              </tr>
            </thead>
            <tbody>
              {keyLevels.map((lvl, idx) => {
                const strikeLabel = lvl.band
                  ? `${formatPrice(lvl.band.lower, 0)}–${formatPrice(lvl.band.upper, 0)}`
                  : formatPrice(lvl.strike, 0);
                return (
                  <tr key={`${strikeLabel}-${idx}`}>
                    <td className="c335-num-strong">{strikeLabel} · {coordinateLabel(lvl.coordinate_space)}</td>
                    <td>{roleLabel(lvl.structural_role_at_report || lvl.role)}
                      {lvl.dynamic_role && lvl.dynamic_role !== (lvl.structural_role_at_report || lvl.role) && ` → ${roleLabel(lvl.dynamic_role)}`}</td>
                    <td>{typeof lvl.report_distance_pct === "number" ? `${fmtSigned(lvl.report_distance_pct, 2)}%` : "—"}</td>
                    <td>{typeof lvl.distance_pct === "number" ? `${fmtSigned(lvl.distance_pct, 2)}%` : "—"}</td>
                    <td>{lvl.expiry_scope === "aggregate" ? "合并" : formatCMEExpiryLabel(lvl.expiry_scope)}</td>
                    <td>
                      {lvl.invalidation.map(translateDecisionText).join(" · ") || "失效条件未提供"}
                      {lvl.evidence.length > 0 && <details className="cme-more">
                        <summary>查看 {lvl.evidence.length} 条依据</summary>
                        <p>{lvl.evidence.map(translateDecisionText).join(" · ")}</p>
                      </details>}
                    </td>
                  </tr>
                );
              })}
              {keyLevels.length === 0 && (
                <tr>
                  <td colSpan={6} className="c335-empty-cell">当前交易日暂无关键结构位数据。</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </section>

      <div className="c335-grid-2">
        <section className="ws-panel">
          <div className="ws-panel-head">
            <h2>三路径情景推演</h2>
          </div>
          <CMEPathList paths={paths} />
        </section>

        <section className="ws-panel">
          <div className="ws-panel-head">
            <h2>日内与波段条件边界</h2>
          </div>
          <div className="v338-clean-list">
            <div className="v338-clean-row">
              <strong>日内条件（{translateStrategyStatus(intraday?.status)}）</strong>
              <p>{intraday?.summary ? translateDecisionText(intraday.summary) : intraday?.reason ? translateDecisionText(intraday.reason) : "未满足独立日内触发条件。"}</p>
            </div>
            <div className="v338-clean-row">
              <strong>波段条件（{translateStrategyStatus(swing?.status)}）</strong>
              <p>{swing?.summary ? translateDecisionText(swing.summary) : swing?.reason ? translateDecisionText(swing.reason) : "波段样本不足或暂未就绪。"}</p>
            </div>
          </div>
          <button type="button" className="c335-text-link" onClick={() => onNavigateTab("basis")}>
            前往期现基差映射现货观察带 →
          </button>
        </section>
      </div>
    </div>
  );
}

/* 期现数据与基差试算 */
export function CMEV338BasisTab({
  snapshot,
  decision,
  selectedExpiry,
  hypBasis,
  hypBuffer,
  onHypBasisChange,
  onHypBufferChange,
}: CMEV338SharedProps & {
  hypBasis: number;
  hypBuffer: number;
  onHypBasisChange: (v: number) => void;
  onHypBufferChange: (v: number) => void;
}) {
  const pc = decision?.price_context;
  const anchor = resolveAnchorPrice(snapshot, decision, selectedExpiry);
  const basisStatus = pc?.basis_status ?? "unvalidated";
  const isValidated = basisStatus === "validated" || basisStatus === "available";
  const keyLevels = useMemo(() => {
    return (decision?.key_levels ?? [])
      .filter((k) => isGcFuturesCoordinate(k.coordinate_space) && typeof k.strike === "number" && Number.isFinite(k.strike))
      .sort((a, b) => (b.strike ?? 0) - (a.strike ?? 0));
  }, [decision]);

  const mapBand = (k: number) => {
    const lo = k - (hypBasis + hypBuffer);
    const hi = k - (hypBasis - hypBuffer);
    return `${formatPrice(lo, 1)}–${formatPrice(hi, 1)}`;
  };

  return (
    <div className="c335-view">
      <section className="ws-take">
        <div className="ws-kicker">
          期现报价与基差试算
        </div>
        <p>
          {isValidated
            ? `后端已核验同步期现基差（状态：${basisStatus}），下方可用独立假设试算期货与现货观察带。`
            : `还没有同一时刻的期货和现货基差（${pc?.basis_reason ? translateDecisionText(pc.basis_reason) : "未核对"}）。下面按假设基差 ${fmtSigned(hypBasis, 1)} ± ${hypBuffer.toFixed(1)} USD/oz 试算，只供预览，不能代替实测报价。`}
        </p>
      </section>

      <div className="ws-metrics">
        <div>
          <span>假设基差中值</span>
          <strong>{fmtSigned(hypBasis, 1)}</strong>
          <small>GC − XAUUSD · USD/oz</small>
        </div>
        <div>
          <span>容差区间</span>
          <strong>{fmtSigned(hypBasis - hypBuffer, 1)} ~ {fmtSigned(hypBasis + hypBuffer, 1)}</strong>
          <small>本地假设容差</small>
        </div>
        <div>
          <span>GC 期货锚点</span>
          <strong>{formatPrice(pc?.report_p0 ?? anchor.price, 2)}</strong>
          <small>{pc?.report_p0_source || "公告结算"}</small>
        </div>
        <div>
          <span>现货参考价</span>
          <strong>{formatPrice(pc?.live_p0, 2)}</strong>
          <small>{pc?.live_p0_source || "等待同步现货"}</small>
        </div>
      </div>

      <details className="ws-panel"><summary>期现数据与试算参数</summary>
        <div className="c335-grid-wide">
          <section className="ws-panel">
            <div className="ws-panel-head">
              <h2>本地假设基差试算参数</h2>
              <span className="ws-panel-sub">仅本地内存生效 · 不回写后端</span>
            </div>
            <div className="c335-fields">
              <label className="c335-field">
                <span>假设基差（GC − XAUUSD，USD/oz）</span>
                <input
                  type="number"
                  step={0.5}
                  className="c335-input"
                  value={hypBasis}
                  onChange={(e) => onHypBasisChange(Number(e.target.value) || 0)}
                />
              </label>
              <label className="c335-field">
                <span>假设上下容差（USD/oz）</span>
                <input
                  type="number"
                  min={0}
                  step={0.5}
                  className="c335-input"
                  value={hypBuffer}
                  onChange={(e) => onHypBufferChange(Math.max(0, Number(e.target.value) || 0))}
                />
              </label>
            </div>
            <p className="q-note">
              映射公式：XAUUSD 观察带 = [K − (基差 + 容差), K − (基差 − 容差)]。请勿将不同时间点的期货结算价与现货报价直接相减。
            </p>

          </section>

          <section className="ws-panel">
            <div className="ws-panel-head">
              <h2>后端期现数据身份</h2>
            </div>
            <div className="v338-clean-list">
              <div className="v338-clean-row">
                <strong>基差校验状态</strong>
                <p>{basisStatus} {pc?.basis_reason ? `· ${translateDecisionText(pc.basis_reason)}` : ""}</p>
              </div>
              <div className="v338-clean-row">
                <strong>公告锚点规则</strong>
                <p>{pc?.price_anchor_rule || snapshot.parameters?.price_anchor_rule || "按主力近月 GC 结算估值"}</p>
              </div>
              <div className="v338-clean-row">
                <strong>各月模型 F 值</strong>
                <p>
                  {Object.entries(pc?.model_f ?? {}).length > 0
                    ? Object.entries(pc!.model_f).map(([k, v]) => `${formatCMEExpiryLabel(k)} ${formatPrice(v, 2)}`).join(" · ")
                    : "暂无分月 F 映射"}
                </p>
              </div>
            </div>
          </section>
        </div>
      </details>
      <section className="ws-panel">
        <div className="ws-panel-head">
          <h2>GC 关键位换算 · 假设基差试算</h2>
        </div>
        <div className="c335-table-wrap">
          <table className="c335-table">
            <thead>
              <tr>
                <th>结构角色</th>
                <th>GC 关键位</th>
                <th>现货中值映射</th>
                <th>现货观察带（含容差）</th>
                <th>相对实时现货</th>
              </tr>
            </thead>
            <tbody>
              {keyLevels.map((lvl, idx) => {
                const k = lvl.strike!;
                const mid = k - hypBasis;
                const diffLive = typeof pc?.live_p0 === "number" ? mid - pc.live_p0 : null;
                return (
                  <tr key={`${k}-${idx}`}>
                    <td>{roleLabel(lvl.role)}</td>
                    <td className="c335-num-strong">{formatPrice(k, 1)}</td>
                    <td>{formatPrice(mid, 1)}</td>
                    <td>{mapBand(k)}</td>
                    <td>{diffLive !== null ? `${fmtSigned(diffLive, 1)} USD/oz` : "—"}</td>
                  </tr>
                );
              })}
              {keyLevels.length === 0 && (
                <tr>
                  <td colSpan={5} className="c335-empty-cell">当前交易日暂无可映射的 GC 关键位。</td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
        <p className="q-note">期限、融资利率与交割条件会动态改变期现基差；现货执行仍需独立 1H/4H 与 15m 结构确认。</p>
      </section>
    </div>
  );
}

function qualityMessages(warnings: string[]) {
  const messages = new Set<string>();
  const history = new Map<string, string[]>();
  for (const warning of new Set(warnings)) {
    const missing = /^history_unavailable:(\d{4}-\d{2}-\d{2}):(.+)$/.exec(warning);
    if (missing) {
      const [, date, reason] = missing;
      const label = reason === "DWD_CME_QUALITY_BLOCKED" ? "历史质量核验未通过"
        : reason === "DWD_CME_EVIDENCE_MISSING" ? "缺少历史原始证据" : "历史比较不可用";
      if (!history.has(label)) history.set(label, []);
      history.get(label)!.push(date);
      continue;
    }
    const calendar = /^([A-Z]{3}\d{2}):pg64_expiration_calendar$/.exec(warning);
    messages.add(calendar ? `${calendar[1]} 到期日取自 PG64 日历` : translateDecisionText(warning));
  }
  for (const [label, dates] of history) messages.add(`${label}（${dates.length} 个交易日） · ${dates.join("、")}`);
  return [...messages];
}

export function CMEV338QualityTab({
  snapshot,
  decision,
  quality,
}: CMEV338SharedProps & { quality: CMEQualityState }) {
  const warnings = qualityMessages([
    ...(snapshot.data_quality?.warnings ?? []),
    ...(decision?.data_quality?.warnings ?? []),
  ]);
  const traces = snapshot.source_trace ?? decision?.source_refs ?? [];
  const sources = new Map<string, { trace: typeof traces[number]; count: number }>();
  for (const trace of traces) {
    const key = JSON.stringify(trace);
    const group = sources.get(key);
    if (group) group.count++;
    else sources.set(key, { trace, count: 1 });
  }

  return (
    <div className="c335-view">
      <section className="ws-panel">
        <div className="ws-panel-head">
          <h2>合计与模型核验</h2>
          <span className="ws-panel-sub">{formatNumber(snapshot.data_source?.row_count)} 行 · {snapshot.data_source?.expiries?.join(" / ") || "到期月未提供"}</span>
        </div>
        <CMEQualityContext state={quality} onRetry={quality.refetch} />
      </section>

      <div className="c335-grid-2">
        <section className="ws-panel">
          <div className="ws-panel-head">
            <h2>质量提示 · {warnings.length}</h2>
          </div>
          {warnings.length > 0 ? (
            <ul className="cme-notices">
              {warnings.map(text => <li key={text}>{text}</li>)}
            </ul>
          ) : (
            <p className="q-note">没有额外的数据质量提示。</p>
          )}
        </section>

        <section className="ws-panel">
          <div className="ws-panel-head">
            <h2>来源 · {traces.length}</h2>
          </div>
          {traces.length > 0 ? (
            <div className="c335-table-wrap">
              <table className="c335-table">
                <thead>
                  <tr>
                    <th>来源</th>
                    <th>交易日</th>
                    <th>阶段 / 状态</th><th>引用次数</th>
                  </tr>
                </thead>
                <tbody>
                  {[...sources].map(([key, { trace, count }]) => (
                    <tr key={key}>
                      <td className="c335-num-strong">{trace.name || "未提供"}</td>
                      <td>{trace.trade_date || "—"}</td>
                      <td>{trace.source_phase === "FINAL" ? "终版" : trace.source_phase === "PRELIMINARY" ? "初步公告" :
                        ({ ok: "正常", warn: "需核对", error: "失败", unavailable: "不可用", info: "来源记录" })[trace.status]}</td>
                      <td>{count}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="q-note">这份公告没有逐条来源记录。</p>
          )}
        </section>
      </div>

      <details className="ws-panel ws-details">
        <summary>快照与运行记录</summary>
        <p>快照 ID <code>{snapshot.snapshot_id || "—"}</code></p>
        <p>运行 ID <code>{snapshot.run_id || "—"}</code></p>
        <p>定价模型 {snapshot.parameters?.model || "—"}</p>
      </details>
    </div>
  );
}
