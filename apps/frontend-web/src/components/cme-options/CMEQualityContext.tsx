import { formatQualityTime } from "@/adapters/cmeQuality";
import { formatCMEExpiryLabel } from "./cmeOptionsFormat";
import type { CMEQualityContextV1, CMEQualityState } from "@/types/cme-quality";
const value = (v: number | null) => v === null ? "未记录" : v.toLocaleString("en-US", { maximumFractionDigits: 12 });
const phaseLabel = (p: string) => p === "FINAL" ? "终版" : "初步公告";
const statusLabel = { pass: "通过", fail: "数值不符", unknown: "证据不足" };
const labels: Record<string, string> = {
  available: "可用", partial: "部分可用", unavailable: "不可用", provided: "已提供", not_provided: "未提供",
  pass: "通过", fail: "核验失败", unknown: "证据不足", recorded: "已记录",
  stored_binding_checks: "已存绑定核验", binding_not_provided: "未提供绑定",
  monthly: "月度", weekly: "周度", daily: "每日", product: "产品", all: "全部", aggregate: "汇总",
  CALL: "看涨", PUT: "看跌", open_interest: "持仓量", oi_change: "持仓变化",
  globex_volume: "电子盘成交量", outcry_volume: "场内成交量", pnt_volume: "协商成交量",
  total_volume: "总成交量", volume: "成交量", total: "合计",
  estimated_from_delivery_month: "由交割月估算", official: "官方记录", provided_date: "已提供日期",
  high: "高", medium: "中", low: "低",
  CME_TOTAL_UNKNOWN: "月度合计核对证据不足", CME_TOTAL_MISMATCH: "月度合计与明细不符",
  coverage_incomplete: "明细字段覆盖不完整", TOTAL_missing: "公告合计缺失",
  TOTAL_conflict: "公告合计记录冲突", TOTAL_incomplete: "公告合计字段不完整",
};
const label = (v: string | null) => v === null ? "未提供" : labels[v] ?? `记录值：${v}`;
const expiryDescription = (e: CMEQualityContextV1["expiry"]["inputs"][number]) => e.expiry_date
  ? `${e.expiry_source?.includes("estimated") ? "估算到期日" : "记录到期日"} ${e.expiry_date}`
  : "仅交割月，实际到期日未知";
const expirySummary = (q: CMEQualityContextV1) => !q.expiry.inputs.length ? "未提供，实际到期日未知"
  : [...new Set(q.expiry.inputs.map(expiryDescription))].join("；");
const messages: Record<CMEQualityState["status"], string> = {
  identity_missing: "交易日没有对上，核对结果未知。", loading: "正在读取公告核对…",
  available: "", empty: "还没有核对记录，核对结果未知。", malformed: "核对记录对不上这份公告，核对结果未知。",
  not_found: "还没有这份公告的核对记录，核对结果未知。", conflict: "这份公告和核对记录对不上，核对结果未知。",
  unavailable: "核对记录暂时读不到，核对结果未知。", error: "核对记录读取失败，核对结果未知。",
};
export function cmeTotalSummary(q: CMEQualityContextV1 | null) {
  const failed = q?.total.checks.some(c => c.status === "fail");
  const unknown = q?.total.availability !== "provided" || !q?.total.checks.length || q.total.checks.some(c => c.status === "unknown");
  return {
    text: `月度合计${failed ? "存在差额" : unknown ? "缺少完整核对" : "已逐项核验"}${failed && unknown ? " · 另有字段缺证据" : ""}`,
    warning: failed || unknown,
  };
}

export function CMEQualityContext({ state, onRetry }: { state: CMEQualityState; onRetry: () => void }) {
  const q = state.data;
  const total = cmeTotalSummary(q);
  return <section className="cme-quality-context" aria-label="公告核对" aria-busy={state.status === "loading" || state.isRefreshing}>
    <div className="cme-quality-summary" aria-live="polite">
      <strong>公告核对</strong>
      {q ? <>
        <span>公告阶段：{phaseLabel(q.source_phase)}</span>
        <span className={total.warning ? "cme-quality-warning" : undefined}>{total.text}</span>
        <span>到期：{expirySummary(q)}</span>
        <span>模型记录：{q.model.availability === "provided" ? label(q.model.status) : "未提供"}</span>
      </> : <span role={state.status === "loading" ? "status" : "alert"}>{messages[state.status]}</span>}
      {state.isRefreshing ? <span>正在刷新该版记录</span> : null}
      {state.refreshFailed ? <span role="alert">刷新失败，未沿用上次质量记录。</span> : null}
      <button type="button" className="fa-workspace-toolbar-button" onClick={onRetry} disabled={state.status === "identity_missing" || state.status === "loading" || state.isRefreshing}>重新核对</button>
    </div>
    {q ? <details>
      <summary>查看合计、到期与模型明细</summary>
      <div className="cme-quality-details">
        <p>交易日：{q.trade_date} · {q.record_kind === "research" ? "研究记录" : "原始观测"}</p>
        {q.sources.map((s, i) => <p key={i}>来源 {i + 1} · 交易日 {s.trade_date} · 实际公告日 {s.report_date} · {phaseLabel(s.source_phase)} · 来源可用时间 {formatQualityTime(s.available_at)}</p>)}
        <h3>合计核对 · {label(q.total.reason)}</h3>
        {q.selected_oi_scope && <p>
          {q.selected_oi_scope.expiries.join(" / ")} · 公告月度持仓 {value(q.selected_oi_scope.bulletin_oi)} 张
          {q.selected_oi_scope.research_oi !== null && ` · 研究样本 ${value(q.selected_oi_scope.research_oi)} 张`}
          {q.selected_oi_scope.outside_band_oi !== null
            ? ` · 存储行权价范围外 ${value(q.selected_oi_scope.outside_band_oi)} 张`
            : q.selected_oi_scope.research_oi !== q.selected_oi_scope.bulletin_oi && " · 本版未记录带外明细归因"}
        </p>}
        {!q.total.checks.length ? <p>本版尚无逐项合计核验记录。</p> : <div className="cme-quality-table-scroll" tabIndex={0} role="region" aria-label="TOTAL 逐条核验表，可横向滚动">
          <table><thead><tr>{["范围 / 到期 / 侧", "字段", "核对结果", "公告合计（张）", "明细合计（张）", "差值（张）", "原因 / 记录时间"].map(t => <th key={t}>{t}</th>)}</tr></thead>
            <tbody>{q.total.checks.map(c => <tr key={c.check_id}>
              <td>{label(c.scope)} / {formatCMEExpiryLabel(c.expiry)} / <span data-option-side={c.side}>{label(c.side)}</span></td><td>{label(c.field_code)} / {label(c.total_role)}</td>
              <td className={c.status !== "pass" ? "cme-quality-warning" : undefined}>{statusLabel[c.status]}</td>
              <td>{value(c.expected)}</td><td>{value(c.actual)}</td><td>{value(c.diff)}</td><td>{label(c.reason)} / {formatQualityTime(c.recorded_at)}</td>
            </tr>)}</tbody></table>
        </div>}
        <h3>到期日是怎么来的</h3>
        {!q.expiry.inputs.length ? <p>未提供到期输入。</p> : q.expiry.inputs.map((e, i) => <p key={i}>
          {formatCMEExpiryLabel(e.expiry_code)} · {expiryDescription(e)}
          {" · 来源 "}{label(e.expiry_source)} · 置信标记 {label(e.expiry_confidence)} · 参考交易日 {e.reference_trade_date ?? "未知"} · T（年）{value(e.time_to_expiry_years)} · {label(e.input_status)}
        </p>)}
        <h3>模型记录与覆盖（记录时）</h3>
        <p>状态 {label(q.model.status)} · 记录质量 {label(q.model.quality_status ?? "unknown")}</p>
        <p>计算时间 {formatQualityTime(q.model.computed_at)} · 写入时间 {formatQualityTime(q.model.persisted_at)}</p>
        <p>Black-76 覆盖行：{q.model.recorded_conventions?.black76_rows == null ? "未知" : String(q.model.recorded_conventions.black76_rows)} · 代理行：{q.model.recorded_conventions?.proxy_rows == null ? "未知" : String(q.model.recorded_conventions.proxy_rows)}</p>
        <p>GEX 口径：{q.model.recorded_conventions?.gex_unit === "USD per 1% move estimated settlement-implied Black-76 model gamma exposure" ? "每 1% 价格变动的美元敞口（结算价隐含 Black-76 模型估算）" : String(q.model.recorded_conventions?.gex_unit ?? "未提供")}。{q.model.recorded_conventions?.notional_warning === "GEX is an OI-signed model proxy, not delta notional and not a direct dealer inventory estimate." ? "按期权类型赋予 OI 符号的模型代理，不是 Delta 名义金额或直接做市商库存估计。" : String(q.model.recorded_conventions?.notional_warning ?? "未提供额外口径说明")}</p>
        <p>到期时间用公告参考日，单位是年。缺了的覆盖不会补成可交易结论。</p>
      </div>
    </details> : null}
  </section>;
}
