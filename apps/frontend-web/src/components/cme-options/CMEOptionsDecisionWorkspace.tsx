import { ResearchDetails } from "@/components/shared/ResearchDetails";
import { readableWarning } from "@/lib/researchReading";
import { AlertTriangle, ArrowDownRight, ArrowUpRight, CircleGauge, Target } from "lucide-react";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { ChartReadingGuide } from "@/components/shared/ChartReadingGuide";
import type {
  CMEOptionsDecisionKeyLevel,
  CMEOptionsDecisionResponse,
  CMEOptionsDecisionSetup,
  CMEOptionsDecisionStrategy,
  CMEOptionsResponse,
} from "@/types/cme-options";
import { formatCMEExpiryLabel, formatCMEProductLabel, formatCompactNumber, translateDecisionText } from "./cmeOptionsFormat";
import { CMEOptionsSurface } from "./CMEOptionsSurface";
import { cmeLivePriceStatusLabel } from "./cmeDecisionIdentity";
import { CMEOptionsEvidenceCharts } from "./CMEOptionsEvidenceCharts";
import { pairedFiniteSegments } from "@/components/charts/AnalysisChart";

interface CMEOptionsDecisionWorkspaceProps {
  decision: CMEOptionsDecisionResponse | null;
  snapshot?: CMEOptionsResponse | null;
  isLoading: boolean;
  error: Error | null;
  isRefreshing?: boolean;
}

function coordinateLabel(value: string | null | undefined) {
  const normalized = value?.trim().toLowerCase();
  if (normalized === "gc_futures" || normalized === "gc_futures_points" || normalized === "gc futures") return "黄金期货（GC）";
  if (normalized === "xauusd_spot" || normalized === "xauusd spot" || normalized === "spot") return "现货黄金（XAUUSD）";
  return "坐标尚未确认";
}

function formatNumber(value: number | null | undefined, digits = 0) {
  return value === null || value === undefined ? "—" : value.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

function formatSigned(value: number | null | undefined, digits = 0) {
  if (value === null || value === undefined) return "—";
  return `${value > 0 ? "+" : ""}${formatNumber(value, digits)}`;
}

function formatPercent(value: number | null | undefined) {
  return value === null || value === undefined ? "—" : `${formatSigned(value, 2)}%`;
}

function signedClass(value: number | null | undefined) {
  if (value === null || value === undefined || value === 0) return "";
  return value > 0 ? "is-up" : "is-down";
}

function statusTone(status: string) {
  if (status === "available") return "up" as const;
  if (status === "partial") return "warn" as const;
  return "dim" as const;
}

function statusLabel(status: string) {
  return status === "available" ? "可用" : status === "partial" ? "部分可用" : "不可用";
}

function regimeLabel(regime: string) {
  const labels: Record<string, string> = {
    negative_gamma: "负伽马",
    positive_gamma: "正伽马",
    flip_zone: "伽马翻转区",
    unavailable: "伽马不可用",
  };
  return labels[regime] ?? "伽马环境待确认";
}

function levelRole(role: string) {
  const labels: Record<string, string> = {
    primary_support: "主支撑",
    secondary_support: "次支撑",
    primary_resistance: "主阻力",
    secondary_resistance: "次阻力",
    magnet_pin: "吸附点",
    volatility_hub: "波动枢纽",
    gamma_flip: "伽马翻转",
    tail_protection: "尾部保护",
    retest_support_candidate: "回踩支撑候选",
    retest_resistance_candidate: "反抽阻力候选",
  };
  return labels[role] ?? "价位角色待确认";
}

function levelValue(level: CMEOptionsDecisionKeyLevel) {
  if (level.strike !== null) return formatNumber(level.strike);
  if (level.band) return `${formatNumber(level.band.lower, 1)}–${formatNumber(level.band.upper, 1)}`;
  return "—";
}

function optionSideLabel(value: string) {
  if (value === "CALL") return "看涨";
  if (value === "PUT") return "看跌";
  if (value === "BALANCED") return "均衡";
  return translateDecisionText(value);
}

export function GammaProfile({ decision }: { decision: CMEOptionsDecisionResponse }) {
  const points = pairedFiniteSegments(decision.gamma_profile.price_grid, decision.gamma_profile.net_gex_values).flat();
  const maxMagnitude = Math.max(...points.map((point) => Math.abs(point.y)), 1);

  if (points.length === 0) {
    return <p className="cme-decision-empty">后端未提供伽马曲线。</p>;
  }

  return (
    <div className="cme-decision-gamma-profile" aria-label="伽马曲线">
      <div className="cme-decision-gamma-profile-heading">
        <strong>伽马曲线</strong>
        <span>{translateDecisionText(decision.gamma_profile.scope)}</span>
      </div>
      <ChartReadingGuide
        question="各价格点的净伽马敞口，条长用于同一曲线内的相对比较。"
        reference="中线 0；价格点来自当前决策曲线，范围以接口返回的 scope 为准。"
        interpretation="正负只表示模型敞口符号，用于阅读结构环境，不代表价格概率。"
        limits={[
          "坐标、新鲜度和到期范围以决策元数据为准；缺失时不补推。",
          "曲线不是实时现货走势，也不能单独确认策略触发。",
        ]}
      />
      <div className="cme-decision-gamma-profile-list">
        {points.map((point) => {
          const tone = point.y < 0 ? "is-negative" : point.y > 0 ? "is-positive" : "is-neutral";
          const width = point.y === 0
            ? "0%"
            : `${Math.max((Math.abs(point.y) / maxMagnitude) * 48, 1)}%`;
          return (
            <div className="cme-decision-gamma-profile-row" key={`${point.index}-${point.x}`}>
              <span className="fa-num">{formatNumber(point.x, 1)}</span>
              <div className="cme-decision-gamma-profile-track" aria-hidden="true">
                <i
                  className={tone}
                  style={{ width }}
                />
              </div>
              <b className={`fa-num ${tone}`}>{formatCompactNumber(point.y)}</b>
            </div>
          );
        })}
      </div>
    </div>
  );
}

function StrategySetup({ title, setup }: { title: string; setup: CMEOptionsDecisionSetup | null | undefined }) {
  if (!setup) return null;
  return (
    <section className="cme-decision-setup">
      <strong>{title}</strong>
      {setup.triggers.length > 0 ? <p><span>触发</span>{setup.triggers.map(translateDecisionText).join("；")}</p> : null}
      {setup.targets.length > 0 ? <p><span>目标</span><b className="fa-num">{setup.targets.map((value) => formatNumber(value)).join(" / ")}</b></p> : null}
      {setup.invalidation.length > 0 ? <p><span>失效</span>{setup.invalidation.map(translateDecisionText).join("；")}</p> : null}
    </section>
  );
}

function StrategyPanel({ title, strategy, icon }: { title: string; strategy: CMEOptionsDecisionStrategy; icon: "intraday" | "swing" }) {
  const Icon = icon === "intraday" ? CircleGauge : Target;
  const horizonLabel = icon === "intraday" ? "期限：日内交易（T+0）" : "期限：中期波段（跨日）";
  return (
    <CMEOptionsSurface className="cme-decision-strategy-panel" title={title} bodyStyle={{ padding: 0, background: "var(--bg-card-inner)" }}>
      <div className="cme-decision-strategy">
        <div className="cme-decision-strategy-heading">
          <div className="flex items-center gap-2">
            <Icon size={15} aria-hidden="true" />
            <span className="text-[length:var(--type-caption)] font-semibold text-[var(--fg-3)]">{horizonLabel}</span>
          </div>
          <FAStatusPill tone={statusTone(strategy.status)}>{statusLabel(strategy.status)}</FAStatusPill>
        </div>
        {strategy.status === "unavailable" ? (
          <p className="cme-decision-unavailable-copy">{translateDecisionText(strategy.reason ?? "后端未提供该策略视图。")}</p>
        ) : (
          <>
            <div className="cme-decision-strategy-overview">
              <div>
                {strategy.summary ? <p className="cme-decision-strategy-summary">{translateDecisionText(strategy.summary)}</p> : null}
                {strategy.bias || strategy.structure_bias ? <div className="cme-decision-strategy-meta">{translateDecisionText(strategy.bias ?? strategy.structure_bias)}</div> : null}
              </div>
              <div>
                {strategy.sample_window ? <p className="cme-decision-strategy-sample"><span>样本</span><b className="fa-num">{strategy.sample_count ?? "—"}</b> · {strategy.sample_window.from} → {strategy.sample_window.to}</p> : null}
                {strategy.call_oi_change !== null && strategy.call_oi_change !== undefined ? <p className="cme-decision-strategy-sample"><span>持仓变化</span>看涨 <b className="fa-num">{formatCompactNumber(strategy.call_oi_change, "张", 2, true)}</b> · 看跌 <b className="fa-num">{formatCompactNumber(strategy.put_oi_change, "张", 2, true)}</b></p> : null}
              </div>
            </div>
            <div className="cme-decision-setup-grid">
              <StrategySetup title="多头条件" setup={strategy.long_setup} />
              <StrategySetup title="空头条件" setup={strategy.short_setup} />
            </div>
            <div className="cme-decision-strategy-details">
              {strategy.targets && strategy.targets.length > 0 ? <p className="cme-decision-targets"><span>{strategy.execution_scope === "gc_report_only" ? "黄金期货（GC）结构目标" : "后端目标"}</span><b className="fa-num">{strategy.targets.map((value) => `${formatNumber(value, 1)} 点`).join(" / ")}</b></p> : null}
              {strategy.confirmation && strategy.confirmation.length > 0 ? <p className="cme-decision-targets"><span>确认</span>{strategy.confirmation.map(translateDecisionText).join("；")}</p> : null}
            </div>
          </>
        )}
        {strategy.risk_notes.length > 0 ? (
          <div className="cme-decision-risk-note">
            <strong>风险与限制</strong>
            {strategy.risk_notes.map((note) => <div key={note}>{translateDecisionText(note)}</div>)}
          </div>
        ) : null}
      </div>
    </CMEOptionsSurface>
  );
}

export function StructureDecisionPanel({ decision }: { decision: CMEOptionsDecisionResponse }) {
  const structure = decision.structure_summary;
  const intent = decision.intent_summary;
  const relationLabel = structure.gamma_zero_relation === "below"
    ? "黄金期货（GC）报告锚点仍在伽马零点（Gamma Zero）下方"
    : structure.gamma_zero_relation === "at"
      ? "黄金期货（GC）报告锚点位于伽马零点（Gamma Zero）附近"
    : structure.gamma_zero_relation === "above"
      ? "黄金期货（GC）报告锚点位于伽马零点（Gamma Zero）上方"
      : "黄金期货（GC）报告锚点与伽马零点（Gamma Zero）的关系不可用";
  const reportOnly = structure.execution_scope === "gc_report_only";
  return (
    <CMEOptionsSurface title="结构修复、机构意图与三路径" bodyStyle={{ padding: 0, background: "var(--bg-card-inner)" }}>
      <div className="cme-decision-structure-summary">
        <div><span>结构状态</span><strong>{structure.label}</strong><small>{readableWarning(structure.summary)}</small></div>
        <div><span>机构意图</span><strong>{intent.wording ?? translateDecisionText(intent.type ?? "unavailable")}</strong><small>模型评分 {formatNumber(intent.score, 2)}</small></div>
        <div><span>净伽马（NetGEX）修复</span><strong className="fa-num">{formatCompactNumber(structure.net_gex_change)}</strong><small>{structure.repair_detected ? "负伽马收窄" : "尚未确认修复"}</small></div>
        <div><span>趋势启动观察</span><strong>{structure.trend_confirmed ? "已确认" : structure.trend_launch_watch ? "观察中" : "未进入"}</strong><small>{relationLabel}</small></div>
        <div><span>记录时坐标</span><strong>{reportOnly ? "黄金期货（GC）报告结构" : "黄金期货（GC）/ 记录时已验证基差"}</strong><small>{translateDecisionText(structure.execution_note ?? "GC 期货坐标")}</small></div>
      </div>
      <div className="cme-decision-path-grid">
        {decision.scenario_paths.map((path) => (
          <article key={path.path_id}>
            <div><strong>{path.label}</strong><FAStatusPill tone={path.status === "confirmed" ? "up" : path.status === "active" ? "warn" : "dim"}>{translateDecisionText(path.status)}</FAStatusPill></div>
            <p><span>触发</span>{path.triggers.map(translateDecisionText).join("；") || "—"}</p>
            <p>
              <span>目标</span>
              <span>
                <b className="fa-num">{path.targets.map((value) => formatNumber(value, 1)).join(" / ") || "—"}</b>
                {path.execution_scope === "gc_report_only" ? <small className="ml-1 text-[var(--fg-4)]">（黄金期货 GC 报告结构）</small> : null}
              </span>
            </p>
            <p><span>失效</span>{path.invalidation.map(translateDecisionText).join("；") || "—"}</p>
          </article>
        ))}
        {decision.scenario_paths.length === 0 ? <p className="cme-decision-empty">后端未返回可复算的三路径。</p> : null}
      </div>
    </CMEOptionsSurface>
  );
}

function CmeOiInventoryPanel({ decision }: { decision: CMEOptionsDecisionResponse }) {
  const { oi_summary: oi } = decision;
  const inventoryLevels = decision.nearby_large_oi_levels.length > 0
    ? decision.nearby_large_oi_levels
    : decision.large_oi_levels;
  const inventoryTitle = decision.nearby_large_oi_levels.length > 0
    ? "关键 OI 战区 · 主战区大额持仓（约 ±6%）"
    : "关键 OI 战区 · 大额持仓点位";
  const topRows = inventoryLevels.slice(0, 8);
  const maxTotalOi = Math.max(...topRows.map((row) => row.total_oi ?? 0), 1);
  const changes = [
    ...decision.oi_change_rankings.largest_increases.slice(0, 5),
    ...decision.oi_change_rankings.largest_decreases.slice(0, 3),
  ];
  return (
    <>
      <CMEOptionsSurface title={inventoryTitle} bodyStyle={{ padding: 0, background: "var(--bg-card-inner)" }}>
        <div className="cme-decision-table-wrap">
          <table className="cme-decision-table cme-decision-table--compact">
            <thead><tr><th>点位</th><th>期限</th><th>方向</th><th>看涨/看跌持仓（OI）</th><th>持仓变化（ΔOI）</th></tr></thead>
            <tbody>
              {topRows.map((row) => {
                const total = Math.max(row.total_oi ?? 0, 0);
                const callOi = Math.max(row.call_oi ?? 0, 0);
                const barTrackPct = Math.max((total / maxTotalOi) * 100, 6);
                const callShare = total > 0 ? (callOi / total) * 100 : 50;
                return (
                  <tr key={`${row.expiry}-${row.strike}`}>
                    <th className="fa-num">{formatNumber(row.strike)}</th>
                    <td>{formatCMEExpiryLabel(row.expiry)}</td>
                    <td>{optionSideLabel(row.dominant_side)}</td>
                    <td>
                      <div className="cme-decision-oi-cell">
                        <span className="fa-num">{formatNumber(row.total_oi)}</span>
                        <div className="cme-decision-oi-track" aria-hidden="true">
                          <span className="cme-decision-oi-split" style={{ width: `${barTrackPct}%` }}>
                            <i className="is-call" style={{ width: `${callShare}%` }} />
                            <i className="is-put" style={{ width: `${Math.max(0, 100 - callShare)}%` }} />
                          </span>
                        </div>
                      </div>
                    </td>
                    <td className={(row.total_oi_change ?? 0) >= 0 ? "is-positive" : "is-negative"}>{formatSigned(row.total_oi_change)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <div className="cme-decision-pnt-summary">
          <span>PNT / 大宗成交</span>
          <strong>PNT 成交 <b className="fa-num">{formatNumber(decision.pnt_summary.pnt_totals.total)}</b></strong>
          <strong>其中大宗成交 <b className="fa-num">{formatNumber(decision.pnt_summary.block_totals.total)}</b></strong>
          <span className="cme-decision-pnt-status">{decision.pnt_summary.block_coverage_status === "observed" ? "大宗成交已观测" : decision.pnt_summary.block_coverage_status === "not_verified" ? "大宗成交未核验" : "大宗成交不可用"}</span>
        </div>
      </CMEOptionsSurface>
      <ResearchDetails label="查看近期最大增减仓与分期限持仓对比">
        <div className="cme-decision-rail">
          <CMEOptionsSurface title="近期最大增减仓" bodyStyle={{ padding: 0, background: "var(--bg-card-inner)" }}>
            <div className="cme-decision-table-wrap">
              <table className="cme-decision-table cme-decision-table--compact">
                <thead><tr><th>点位</th><th>期限</th><th>类型</th><th>当前 OI</th><th>ΔOI</th></tr></thead>
                <tbody>
                  {changes.map((row, index) => <tr key={`${row.expiry}-${row.strike}-${row.option_type}-${index}`}><th className="fa-num">{formatNumber(row.strike)}</th><td>{formatCMEExpiryLabel(row.expiry)}</td><td>{optionSideLabel(row.option_type)}</td><td>{formatNumber(row.current_oi)}</td><td className={(row.delta ?? 0) >= 0 ? "is-positive" : "is-negative"}>{formatSigned(row.delta)}</td></tr>)}
                </tbody>
              </table>
            </div>
          </CMEOptionsSurface>
          <CMEOptionsSurface title="持仓对比" bodyStyle={{ padding: 0, background: "var(--bg-card-inner)" }}>
            <div className="cme-decision-table-wrap">
              <table className="cme-decision-table cme-decision-table--compact">
                <thead><tr><th>到期</th><th>当前（张）</th><th>变化（张）</th><th>看跌（张）</th><th>看涨（张）</th></tr></thead>
                <tbody>
                  {decision.oi_by_expiry.map((row) => <tr key={row.expiry}><th>{formatCMEExpiryLabel(row.expiry)}</th><td>{formatNumber(row.total.current)}</td><td>{formatSigned(row.total.delta)}</td><td>{formatSigned(row.put.delta)}</td><td>{formatSigned(row.call.delta)}</td></tr>)}
                  <tr className="cme-decision-table-total"><th>合计</th><td>{formatNumber(oi.total.current)}</td><td>{formatSigned(oi.total.delta)}</td><td>{formatSigned(oi.put.delta)}</td><td>{formatSigned(oi.call.delta)}</td></tr>
                </tbody>
              </table>
            </div>
          </CMEOptionsSurface>
        </div>
      </ResearchDetails>
    </>
  );
}

function DecisionUnavailable({ isLoading, error }: Pick<CMEOptionsDecisionWorkspaceProps, "isLoading" | "error">) {
  if (isLoading) {
    return (
      <section className="cme-decision-skeleton" aria-live="polite" aria-busy="true">
        <div className="cme-decision-skeleton-hero">
          <div className="cme-skeleton-line cme-skeleton-line--sm" />
          <div className="cme-skeleton-line cme-skeleton-line--lg" />
          <div className="cme-skeleton-line cme-skeleton-line--md" />
        </div>
        <div className="cme-decision-skeleton-charts">
          <div className="cme-skeleton-card" />
          <div className="cme-skeleton-card" />
        </div>
        <p className="cme-decision-skeleton-note">正在读取决策与伽马结构接口，快照结构与其余专业视图已可切换查看。</p>
      </section>
    );
  }
  return (
    <section className="cme-decision-unavailable" aria-live="polite">
      <AlertTriangle size={16} aria-hidden="true" />
      <div>
        <strong>决策视图不可用</strong>
        <p>{error?.message ?? "后端未返回决策结果；下方快照分析仍可使用。"}</p>
      </div>
    </section>
  );
}

export function CMEOptionsDecisionWorkspace({ decision, snapshot = null, isLoading, error, isRefreshing = false }: CMEOptionsDecisionWorkspaceProps) {
  if (!decision) return <DecisionUnavailable isLoading={isLoading} error={error} />;

  const { oi_summary: oi, gamma_summary: gamma, price_context: prices } = decision;
  const resolvedGammaRegime = gamma.regime;
  const hasModelGex = gamma.net_gex !== null || gamma.gamma_zero !== null;
  const isObservationOnly = Boolean(decision.meta.observation_only || snapshot?.observation_only);
  const eodGexDirection = snapshot?.gex?.netgex_aggregate?.net_gex_direction
    ?? (gamma.net_gex !== null ? (gamma.net_gex < 0 ? "negative" : gamma.net_gex > 0 ? "positive" : "neutral") : null);
  const heroTone = resolvedGammaRegime !== "unavailable"
    ? resolvedGammaRegime
    : hasModelGex && eodGexDirection === "negative"
      ? "negative_gamma"
      : hasModelGex && eodGexDirection === "positive"
        ? "positive_gamma"
        : isObservationOnly
          ? "flip_zone"
          : "unavailable";
  const heroHeadline = resolvedGammaRegime !== "unavailable"
    ? regimeLabel(resolvedGammaRegime)
    : isObservationOnly && !hasModelGex
      ? "预览持仓观测"
      : hasModelGex
        ? (decision.structure_summary.label && decision.structure_summary.label !== "不可用"
            ? decision.structure_summary.label
            : eodGexDirection === "negative"
              ? "GC 负伽马结构（日终）"
              : eodGexDirection === "positive"
                ? "GC 正伽马结构（日终）"
                : "GC 日终结构参考")
        : "伽马环境待确认";
  const primarySummary = translateDecisionText(
    decision.intraday_strategy.summary
      ?? decision.intraday_strategy.reason
      ?? "等待关键价位确认后再执行。",
  );
  const heroSummary = isObservationOnly && !hasModelGex
    ? "当前公告为 CME 预览持仓观测，重点呈现实盘持仓与区间增减仓对比，尚未生成 GEX 与日内策略模型。"
    : decision.structure_summary.summary && resolvedGammaRegime === "unavailable" && hasModelGex
      ? translateDecisionText(decision.structure_summary.summary)
      : primarySummary;
  const livePriceStatus = cmeLivePriceStatusLabel(prices.live_price_status, prices.live_price_freshness_seconds);
  const intentLabel = decision.intent_summary.wording
    ?? (decision.intent_summary.type && decision.intent_summary.type !== "unavailable"
      ? translateDecisionText(decision.intent_summary.type)
      : null);
  const cmeStatusText = Array.isArray(decision.data_quality.cme_status)
    ? decision.data_quality.cme_status.map(translateDecisionText).join(" / ")
    : translateDecisionText(decision.data_quality.cme_status ?? "未标注");
  const warningCount = decision.data_quality.warnings.length;

  return (
    <section className="cme-decision-workspace" aria-label="期权决策总览">
      <section className={`cme-decision-hero cme-decision-hero--${heroTone}`}>
        <div className="cme-decision-hero-copy">
          <div className="cme-decision-hero-eyebrow">
            <span className="cme-decision-regime-dot" aria-hidden="true" />
            <span>市场结构判断</span>
            <FAStatusPill tone={statusTone(decision.intraday_strategy.status)}>记录时策略{statusLabel(decision.intraday_strategy.status)}</FAStatusPill>
            {resolvedGammaRegime === "unavailable" && hasModelGex ? (
              <FAStatusPill tone="warn">实时基差未验证 · 盘中伽马门控</FAStatusPill>
            ) : null}
          </div>
          <h2>{heroHeadline}</h2>
          <p>{heroSummary}</p>
          <div className="cme-decision-hero-meta">
            <span>{formatCMEProductLabel(decision.meta.product)}</span>
            <span>交易日 {decision.meta.current_trade_date ?? "—"}</span>
            {intentLabel ? (
              <span>
                意图 {intentLabel}
                {decision.intent_summary.score !== null ? ` · 模型评分 ${formatNumber(decision.intent_summary.score, 2)}` : ""}
              </span>
            ) : null}
            <span>换月{statusLabel(decision.roll_summary.status)}</span>
            <span>{livePriceStatus}</span>
          </div>
        </div>
        {isObservationOnly && !hasModelGex ? (
          <div className="cme-decision-hero-metrics">
            <div>
              <span>当前总持仓</span>
              <strong className="fa-num">{formatCompactNumber(oi.total.current, "张", 2)}</strong>
              <small>看涨 {formatCompactNumber(oi.call.current, "张")} · 看跌 {formatCompactNumber(oi.put.current, "张")}</small>
            </div>
            <div>
              <span>总持仓区间变化</span>
              <strong className={`fa-num ${signedClass(oi.total.delta)}`}>{formatCompactNumber(oi.total.delta, "张", 2, true)}</strong>
              <small>{decision.meta.previous_trade_date ?? "—"} → {decision.meta.current_trade_date ?? "—"} · {formatPercent(oi.total.pct_change)}</small>
            </div>
            <div>
              <span>看涨持仓变化</span>
              <strong className={`fa-num ${signedClass(oi.call.delta)}`}>{formatCompactNumber(oi.call.delta, "张", 2, true)}</strong>
              <small>区间变化率 {formatPercent(oi.call.pct_change)}</small>
            </div>
            <div>
              <span>看跌持仓变化</span>
              <strong className={`fa-num ${signedClass(oi.put.delta)}`}>{formatCompactNumber(oi.put.delta, "张", 2, true)}</strong>
              <small>区间变化率 {formatPercent(oi.put.pct_change)}</small>
            </div>
          </div>
        ) : (
          <div className="cme-decision-hero-metrics">
            <div>
              <span>GC 报告锚点</span>
              <strong className="fa-num">{formatNumber(prices.report_p0, 1)} <small>点</small></strong>
              <small>{prices.report_p0_source ? translateDecisionText(prices.report_p0_source) : "日终报告锚点未提供"}</small>
            </div>
            <div>
              <span>伽马零点</span>
              <strong className="fa-num">{formatNumber(gamma.gamma_zero, 2)} <small>点</small></strong>
              <small>{gamma.flip_band ? `翻转带 ${formatNumber(gamma.flip_band.lower, 1)}–${formatNumber(gamma.flip_band.upper, 1)}` : translateDecisionText(gamma.method)}</small>
            </div>
            <div>
              <span>净伽马敞口</span>
              <strong className={`fa-num ${signedClass(gamma.net_gex)}`}>{formatCompactNumber(gamma.net_gex)}</strong>
              <small>
                {decision.structure_summary.net_gex_change != null
                  ? `较前日 ${formatCompactNumber(decision.structure_summary.net_gex_change, "", 2, true)}`
                  : eodGexDirection === "negative"
                    ? "日终负伽马敞口"
                    : eodGexDirection === "positive"
                      ? "日终正伽马敞口"
                      : "GC 模型代理敞口"}
              </small>
            </div>
            <div>
              <span>总持仓区间变化</span>
              <strong className={`fa-num ${signedClass(oi.total.delta)}`}>{formatCompactNumber(oi.total.delta, "张", 2, true)}</strong>
              <small>{decision.meta.previous_trade_date ?? "—"} → {decision.meta.current_trade_date ?? "—"} · {formatPercent(oi.total.pct_change)}</small>
            </div>
          </div>
        )}
      </section>

      <CMEOptionsEvidenceCharts decision={decision} isRefreshing={isRefreshing} error={error} />

      <div className="cme-decision-layout">
        <div className="cme-decision-main">
          <StructureDecisionPanel decision={decision} />
          <div className="cme-decision-strategy-grid">
            <StrategyPanel title="记录时日内策略" strategy={decision.intraday_strategy} icon="intraday" />
            <StrategyPanel title="记录时中期结构判断" strategy={decision.swing_strategy} icon="swing" />
          </div>
          <CMEOptionsSurface title="伽马翻转区间与换月迁移" bodyStyle={{ padding: 0, background: "var(--bg-card-inner)" }}>
            <div className="cme-decision-gamma-grid">
              <div><span>翻转区间</span><strong className="fa-num">{gamma.flip_band ? `${formatNumber(gamma.flip_band.lower, 1)}–${formatNumber(gamma.flip_band.upper, 1)} 点` : "—"}</strong><small>{gamma.flip_band ? `步长 ${formatNumber(gamma.flip_band.step, 1)} 点` : "后端未提供翻转带"}</small></div>
              <div><span>零点推导方法</span><strong>{translateDecisionText(gamma.method)}</strong><small>伽马零点与净伽马已置于顶部结论栏</small></div>
              <div><span>换月与总持仓变化率</span><strong className="fa-num">{statusLabel(decision.roll_summary.status)} · {formatPercent(oi.total.pct_change)}</strong><small>{decision.meta.previous_trade_date ?? "—"} → {decision.meta.current_trade_date ?? "—"}</small></div>
            </div>
            {decision.roll_summary.items.length > 0 ? <div className="cme-decision-roll-list">{decision.roll_summary.items.map((roll) => <div key={`${roll.near_expiry}-${roll.far_expiry}`}><ArrowDownRight size={14} aria-hidden="true" /><strong>{formatCMEExpiryLabel(roll.near_expiry)}</strong><span className="fa-num">{formatCompactNumber(roll.near_oi_delta, "张", 2, true)}</span><ArrowUpRight size={14} aria-hidden="true" /><strong>{formatCMEExpiryLabel(roll.far_expiry)}</strong><span className="fa-num">{formatCompactNumber(roll.far_oi_delta, "张", 2, true)}</span><small>远月看跌 {formatCompactNumber(roll.far_put_delta, "张", 2, true)} · {roll.labels.map(translateDecisionText).join(" / ") || "—"}</small></div>)}</div> : <p className="cme-decision-empty">{translateDecisionText(decision.roll_summary.reason ?? "后端未提供换月对比。")}</p>}
            <ResearchDetails label="查看伽马曲线"><GammaProfile decision={decision} /></ResearchDetails>
          </CMEOptionsSurface>
        </div>

        <aside className="cme-decision-rail">
          <CmeOiInventoryPanel decision={decision} />
          <ResearchDetails label={`查看记录时数据与质量提示（${cmeStatusText}${warningCount > 0 ? ` · ${warningCount} 项` : ""}）`}>
            <div className="cme-decision-quality-compact">
              {warningCount > 0 ? (
                <ul>{decision.data_quality.warnings.map((warning) => <li key={warning}>{translateDecisionText(warning)}</li>)}</ul>
              ) : (
                <p>后端未返回额外降级提示。</p>
              )}
            </div>
          </ResearchDetails>
          <ResearchDetails label={`查看完整关键价位与失效条件表（${decision.key_levels.length} 项）`}>
            <div className="cme-decision-level-list">
              {decision.key_levels.map((level, index) => <article key={`${level.role}-${level.strike ?? level.band?.lower ?? index}`} className="cme-decision-level-row"><div><span>{levelRole(level.dynamic_role)}</span><strong className="fa-num">{levelValue(level)}</strong><small>报告角色：{levelRole(level.structural_role_at_report)} · 坐标：{coordinateLabel(level.coordinate_space)} · 期限：{level.expiry_scope === "aggregate" ? "聚合期限" : level.expiry_scope ? formatCMEExpiryLabel(level.expiry_scope) : "未提供"}</small></div><div><span>强度 / 距离</span><p>{translateDecisionText(level.strength === null ? null : String(level.strength))} / {formatPercent(level.distance_pct)}</p></div><div><span>证据</span><p>{level.evidence.map(translateDecisionText).join("；") || "—"}</p></div><div><span>失效</span><p>{level.invalidation.map(translateDecisionText).join("；") || "—"}</p></div></article>)}
              {decision.key_levels.length === 0 ? <p className="cme-decision-empty">后端未提供关键价位。</p> : null}
            </div>
          </ResearchDetails>
        </aside>
      </div>
    </section>
  );
}
