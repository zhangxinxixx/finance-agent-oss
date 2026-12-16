import { Activity, Compass, Layers, NotebookPen } from "lucide-react";
import { FAStatusPill, type FAStatusTone } from "@/components/shared/FAStatusPill";
import type {
  PaStepStatus,
  PaRegimeSwitch,
  PaSwitchSeverity,
  PaTrend,
  PaZoneKind,
  StrategyPaAnalysis,
} from "@/types/strategy-pa-analysis";

/*
 * LLM price-action sections of the current strategy. They only render the
 * backend `pa_analysis` read model; no trend, level or eligibility is derived
 * here. When no readable analysis exists, a single compact strip replaces all
 * empty slots so the page stays focused on verified strategy data.
 */

type Analysis = StrategyPaAnalysis | null | undefined;

interface SectionContext {
  analysis: StrategyPaAnalysis;
  /** Live data gate or trust failure: model text is kept for review only. */
  blocked: boolean;
}

const trendLabels: Record<PaTrend, { label: string; tone: FAStatusTone }> = {
  bullish: { label: "偏多", tone: "up" },
  bearish: { label: "偏空", tone: "down" },
  range: { label: "震荡", tone: "neutral" },
  reversal_candidate: { label: "反转候选", tone: "warn" },
  unknown: { label: "未判定", tone: "dim" },
};

const stepLabels: Record<PaStepStatus, string> = {
  met: "已达成",
  in_progress: "进行中",
  pending: "未达成",
  failed: "已失败",
};

const zoneLabels: Record<PaZoneKind, string> = {
  target: "目标",
  resistance: "阻力",
  pivot: "多空分界",
  support: "支撑",
  invalidation: "失效位",
};

const severityLabels: Record<PaSwitchSeverity, string> = {
  strengthen: "增强",
  continue: "延续",
  weaken: "转弱",
  invalidate: "失效",
  unknown: "待核验",
};

const PENDING_DIMENSIONS = ["多周期结构", "确认进度", "价格行为区", "改判阶梯"] as const;

export function isPaAnalysisReadable(analysis: Analysis): analysis is StrategyPaAnalysis {
  return Boolean(analysis && analysis.status !== "unavailable");
}

function formatPrice(value: number | null | undefined) {
  return value === null || value === undefined || !Number.isFinite(value)
    ? "—"
    : value.toLocaleString("en-US", { minimumFractionDigits: 0, maximumFractionDigits: 3 });
}

function formatZone(low: number | null, high: number | null) {
  if (low !== null && high !== null && low !== high) return `${formatPrice(Math.min(low, high))} – ${formatPrice(Math.max(low, high))}`;
  return formatPrice(low ?? high);
}

function formatTime(value: string | null | undefined) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString("zh-CN", { hour12: false });
}

function timeframeLabel(value: string) {
  const normalized = value.toLowerCase();
  if (normalized === "15m" || normalized === "15min") return "15 分钟";
  if (normalized === "1h" || normalized === "60") return "1 小时";
  if (normalized === "4h" || normalized === "240") return "4 小时";
  if (normalized === "1d" || normalized === "d") return "日线";
  return value;
}

function scopeLabel(analysis: StrategyPaAnalysis, blocked: boolean) {
  if (blocked) return "模型推断 · 当前不可核验，仅供复盘";
  return analysis.status === "accepted" ? "模型推断 · 已过质量门" : "模型推断 · 未过质量门，仅观察";
}

function SectionHeading({ icon, title, analysis, blocked }: { icon: React.ReactNode; title: string } & SectionContext) {
  return (
    <header className="v338-panel-head strategy-pa-head">
      <div className="v338-panel-title">{icon}<h2>{title}</h2></div>
      <span className="strategy-pa-scope">{scopeLabel(analysis, blocked)}</span>
    </header>
  );
}

/** Single compact placeholder when backend LLM price-action analysis is absent or unavailable. */
export function StrategyPaPendingStrip({ analysis }: { analysis: Analysis }) {
  const unavailable = analysis?.status === "unavailable";
  return (
    <section className="v338-panel strategy-pa-pending" aria-label="盘面结构判断">
      <div className="strategy-pa-pending-lead">
        <div className="v338-panel-title">
          <Compass size={15} aria-hidden="true" />
          <h2>盘面结构判断</h2>
        </div>
        <FAStatusPill tone="dim" dot={false}>{unavailable ? "暂不可用" : "待 LLM 分析"}</FAStatusPill>
        <p>
          {unavailable
            ? "本次 LLM 盘面分析不可用；页面不补造分周期结构、确认进度、价格行为区与改判条件。"
            : "后端尚未提供 LLM 盘面分析；页面不补造分周期结构、确认进度、价格行为区与改判条件。"}
        </p>
      </div>
      <div className="strategy-pa-pending-slots" aria-label="预留分析维度">
        {PENDING_DIMENSIONS.map((label) => <span key={label}>{label}</span>)}
      </div>
    </section>
  );
}

/** ① Bias + ② confirmation progress + ③ multi-timeframe structure. */
export function StrategyPaStructureOverview({ analysis, blocked }: SectionContext) {
  const muted = blocked || analysis.status === "observe_only";
  const timeframes = analysis.timeframes;
  const ladder = analysis.confirmation_ladder;
  const metCount = ladder.filter((item) => item.status === "met").length;

  return (
    <section className="v338-panel strategy-pa-overview" aria-label="盘面结构判断">
      <SectionHeading icon={<Compass size={15} aria-hidden="true" />} title="盘面结构判断" analysis={analysis} blocked={blocked} />
      {analysis.bias_summary ? <p className="strategy-pa-bias">{analysis.bias_summary}</p> : null}
      <div className="strategy-pa-overview-grid">
        <div className="strategy-pa-timeframes" aria-label="多周期结构">
          <h3>多周期结构</h3>
          {timeframes.length === 0 ? <p className="strategy-pa-empty">本次分析未给出分周期结构；页面不补造分周期结构。</p> : (
            <table>
              <thead><tr><th scope="col">周期</th><th scope="col">趋势</th><th scope="col">最近结构事件</th><th scope="col">关键位</th></tr></thead>
              <tbody>
                {timeframes.map((item) => {
                  const trend = trendLabels[item.trend];
                  return (
                    <tr key={item.timeframe}>
                      <th scope="row">{timeframeLabel(item.timeframe)}</th>
                      <td><FAStatusPill tone={muted ? "dim" : trend.tone} dot={false}>{trend.label}</FAStatusPill></td>
                      <td>
                        <span>{item.last_event ?? item.headline ?? "—"}</span>
                        {item.latest_closed_time ? <small>K 线截至 {formatTime(item.latest_closed_time)}</small> : null}
                      </td>
                      <td className="fa-price-num">{formatPrice(item.key_level)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
        <div className="strategy-pa-ladder" aria-label="反转确认进度">
          <h3>确认进度{ladder.length > 0 ? <span className="fa-num">{muted ? (blocked ? "不可核验" : "仅观察") : `${metCount} / ${ladder.length}`}</span> : null}</h3>
          {ladder.length === 0 ? <p className="strategy-pa-empty">本次分析未给出确认进度；页面不补造确认进度。</p> : (
            <ol>
              {ladder.map((item) => (
                <li key={item.step_id} className={`is-${muted ? "pending" : item.status}`}>
                  <span className="strategy-pa-ladder-mark" aria-hidden="true" />
                  <div>
                    <strong>{item.label}{item.level !== null ? <b className="fa-price-num"> {formatPrice(item.level)}</b> : null}</strong>
                    {item.evidence ? <small>{item.evidence}</small> : null}
                  </div>
                  <em>{muted && item.status === "met" ? `${stepLabels[item.status]}（${blocked ? "不可核验" : "仅观察"}）` : stepLabels[item.status]}</em>
                </li>
              ))}
            </ol>
          )}
        </div>
      </div>
    </section>
  );
}

/** ④ Price-action zone map, kept separate from the deterministic CME level map. */
export function StrategyPaZoneMap({ analysis, blocked }: SectionContext) {
  const muted = blocked || analysis.status === "observe_only";
  const zones = [...analysis.zones].sort(
    (a, b) => Math.max(b.low ?? -Infinity, b.high ?? -Infinity) - Math.max(a.low ?? -Infinity, a.high ?? -Infinity),
  );
  return (
    <section className="v338-panel strategy-pa-zones" aria-label="价格行为关键区域">
      <SectionHeading icon={<Layers size={15} aria-hidden="true" />} title="价格行为关键区域" analysis={analysis} blocked={blocked} />
      {zones.length === 0 ? <p className="strategy-pa-empty">本次分析未给出价格行为区域；页面不补造价格行为区域。</p> : (
        <table>
          <thead><tr><th scope="col">价格区间</th><th scope="col">类型</th><th scope="col">结构作用</th></tr></thead>
          <tbody>
            {zones.map((item, index) => (
              <tr key={`${item.kind}-${item.low}-${item.high}-${index}`}>
                <td className="fa-price-num">{formatZone(item.low, item.high)}</td>
                <td>
                  <span className="strategy-pa-zone-kind">
                    <span className={`strategy-pa-dot is-${item.kind}${muted ? " is-muted" : ""}`} aria-hidden="true" />
                    {item.label ?? zoneLabels[item.kind]}
                  </span>
                </td>
                <td>{item.role ?? "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

function switchCondition({ level, direction }: PaRegimeSwitch) {
  if (level === null) return direction === "above" ? "上方价位未提供" : "跌破价位未提供";
  const price = formatPrice(level);
  return direction === "above" ? `${price} 上方` : `跌破 ${price}`;
}

export function StrategyPaRegimeSwitches({ analysis, blocked }: SectionContext) {
  const switches = [...analysis.regime_switches].sort((a, b) => (b.level ?? -Infinity) - (a.level ?? -Infinity));
  const muted = blocked || analysis.status === "observe_only";
  return (
    <section className="strategy-pa-switches" aria-label="改判条件">
      <header>
        <h2>什么时候需要改判？</h2>
        <span className="strategy-pa-scope">{scopeLabel(analysis, blocked)}</span>
      </header>
      {switches.length === 0 ? <p className="strategy-pa-empty">本次分析未给出改判条件。</p> : (
        <ol>
          {switches.map((item, index) => {
            const severity = severityLabels[item.severity];
            return (
              <li key={`${item.direction}-${item.level}-${index}`} data-severity={muted ? undefined : item.severity}>
                <h3>
                  <span>{switchCondition(item)}</span> — {item.title ?? severity}
                  {item.title && !item.title.includes(severity) ? <small>（{severity}）</small> : null}
                </h3>
                {item.implication ? <p>{item.implication}</p> : null}
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}

/** Boundary footnote: model identity, cutoff, missing inputs and research notes. */
export function StrategyPaFootnote({ analysis }: { analysis: StrategyPaAnalysis }) {
  return (
    <aside className="strategy-pa-footnote" aria-label="LLM 盘面分析边界">
      <div className="strategy-pa-footnote-lead">
        <Activity size={14} aria-hidden="true" />
        <span>LLM 盘面分析为模型推断，不改变上方策略状态、门禁和执行资格。</span>
      </div>
      <dl>
        <div><dt>生成时间</dt><dd className="fa-num">{formatTime(analysis.generated_at)}</dd></div>
        <div><dt>输入截止</dt><dd className="fa-num">{formatTime(analysis.input_cutoff)}</dd></div>
        <div><dt>模型 / Prompt</dt><dd>{analysis.model ?? "未提供"} · {analysis.prompt_version ?? "未提供"}</dd></div>
        <div><dt>缺失输入</dt><dd>{analysis.missing_inputs.length > 0 ? analysis.missing_inputs.join("、") : "未声明"}</dd></div>
      </dl>
      {analysis.research_notes.length > 0 ? (
        <div className="strategy-pa-notes">
          <NotebookPen size={14} aria-hidden="true" />
          <div>
            <span>研究注记（不参与策略判定）</span>
            <ul>{analysis.research_notes.map((note, index) => <li key={index}>{note}</li>)}</ul>
          </div>
        </div>
      ) : null}
    </aside>
  );
}
