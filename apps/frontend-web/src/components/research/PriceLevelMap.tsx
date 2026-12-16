import { Link } from "react-router-dom";
import { formatCMEExpiryLabel, translateDecisionText } from "@/components/cme-options/cmeOptionsFormat";
import { ArrowRight } from "lucide-react";
import { StatusPill } from "@/components/ui/primitives";
import type { GoldWorkspace } from "@/types/gold-workspace";
import type { LiveStrategyResponse } from "@/types/live-strategy";

export function strategyStatusLabel(status: LiveStrategyResponse["strategy_status"] | undefined): {
  label: string;
  tone: "neutral" | "good" | "bad" | "warn" | "info";
} {
  if (status === "TRIGGERED") return { label: "已触发观察", tone: "good" };
  if (status === "ARMED") return { label: "就绪观察", tone: "info" };
  if (status === "WATCHING") return { label: "接近关键位", tone: "warn" };
  if (status === "SUSPENDED_DATA") return { label: "数据受阻 · 暂停", tone: "bad" };
  if (status === "WAITING") return { label: "等待条件确认", tone: "neutral" };
  return { label: "状态待核验", tone: "neutral" };
}

export function formatStrategyReason(
  reasonCode: string | null | undefined,
  message: string | null | undefined,
): string {
  const code = String(reasonCode ?? "").toLowerCase();
  if (code === "canonical_candle_stale") {
    return "XAUUSD 5分钟K线数据滞后，策略触发已暂停并等待最新行情";
  }
  if (code === "canonical_candle_unavailable") {
    return "XAUUSD 5分钟K线暂缺或时间戳未通过核验，策略门控保持暂停";
  }
  if (code === "baseline_unavailable" || code === "research_unavailable") {
    return "缺少有效基线研究快照，当前保持只读观察";
  }
  if (message) {
    if (/canonical xauusd 5m candle/i.test(message)) {
      return "XAUUSD 5分钟K线缺失或滞后，策略门控暂挂待行情更新";
    }
    if (/verified directional gold daily-close baseline is required/i.test(message)) {
      return "需先取得通过核验的日收盘黄金方向基线，实时策略监控方可执行。";
    }
    return message;
  }
  return "当前处于条件观察阶段，未达到可执行触发门槛";
}

function formatNumber(value: number | null | undefined, digits = 2): string {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  return value.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

/** Both views must discard cached walls when the bulletin can no longer be read. */
export function readOptionLevels(workspace: GoldWorkspace, optionsPending: boolean, optionsError?: string) {
  const optionsRead = workspace.read_status?.options;
  const cme = workspace.cme_structure;
  const issue = optionsError ? "期权公告读取失败" : optionsPending ? "正在读取期权公告…"
    : optionsRead === "timeout" ? "期权公告读取超时"
    : cme.reason === "source_changed" ? "公告来源版本已变更，结构价位待核验。"
    : optionsRead !== "completed" || cme.status === "unavailable" ? cme.message || "暂无可核验的期权结构。" : null;
  const levels = issue ? [] : cme.levels;
  const phase = cme.version_type === "PRELIM" || cme.version_type === "PRELIMINARY" ? "初版" : translateDecisionText(cme.version_type);
  const edition = `独立公告 · ${cme.trade_date ?? "日期待核"} · ${phase}`;
  return { cme, issue, levels, edition };
}

type OptionLevels = ReturnType<typeof readOptionLevels>;

function levelPrice(level: OptionLevels["levels"][number]) {
  return level.price != null ? formatNumber(level.price, 1) : `${formatNumber(level.lower, 1)}–${formatNumber(level.upper, 1)}`;
}

/** Only bulletin prices in GC coordinates. The report excerpt next to these levels has its own date. */
export function PriceLevelMap({ options }: { options: OptionLevels }) {
  const { cme, levels, edition, issue } = options;
  const support = levels.find(level => level.nearest && ["primary_support", "secondary_support"].includes(level.role));
  const resistance = levels.find(level => level.nearest && ["primary_resistance", "secondary_resistance"].includes(level.role));
  const gamma = levels.find(level => level.role === "gamma_flip");
  const magnet = levels.find(level => level.role === "magnet_pin");
  const anchor = (label: string, level: typeof support, role: "support" | "resistance" | "gamma" | "magnet") => <div data-level-role={role}>
    <dt>{label}{level?.expiry && level.expiry !== "aggregate" && ` · ${level.expiry}`}</dt>
    <dd className="v338-num">{level ? levelPrice(level) : "—"}</dd>
  </div>;
  return (
    <section className="home-levels" aria-label="独立的 GC 期货结构">
      <div className="home-section-head">
        <h3>期权筹码重点墙位</h3>
        {!issue && <small>{edition}</small>}
        {!issue && <StatusPill tone={cme.status === "historical" ? "warn" : "neutral"}>
          {cme.status === "historical" ? "历史参考" : "公告参考"}
        </StatusPill>}
        <Link className="v338-text-link" to="/cme-options">CME 期权 <ArrowRight size={13} aria-hidden="true" /></Link>
      </div>
      {issue ? <p role="status">{issue}</p> : <>
        <dl className="home-gc-summary">
          {anchor("近端支撑", support, "support")}
          <div data-level-role="reference"><dt>GC 公告参考价</dt><dd className="v338-num">{formatNumber(cme.reference_price, 1)}</dd></div>
          {anchor("近端阻力", resistance, "resistance")}
          {gamma && anchor("Gamma 切换区", gamma, "gamma")}
          {magnet && anchor("磁吸观察", magnet, "magnet")}
        </dl>
        {(!support || !resistance) && <p className="home-footnote">横线表示本版没有可核对的近端墙位。</p>}
        <details className="home-gc-details">
          <summary>查看全部 {levels.length} 项结构与主墙</summary>
          <p className="home-footnote">近端按本版 GC 参考价两侧的距离选取。主要墙、次级墙保留公告的结构分级。</p>
          <p className="home-footnote">{cme.note}</p>
          <div className="home-table-wrap"><table aria-label="全部期权结构">
            <thead><tr><th>结构</th><th>到期</th><th>GC 价位</th><th>观察含义</th></tr></thead>
            <tbody>{levels.map((level, i) => <tr key={i}>
              <th scope="row">{level.label}{level.nearest && " · 近端"}</th>
              <td title={level.expiry && level.expiry !== "aggregate" ? formatCMEExpiryLabel(level.expiry) : undefined}>{level.expiry === "aggregate" ? "综合" : level.expiry || "—"}</td>
              <td>{levelPrice(level)}</td>
              <td>{level.meaning}</td>
            </tr>)}</tbody>
          </table></div>
        </details>
      </>}
    </section>
  );
}

export function ResearchPriceLevels({ report }: { report: GoldWorkspace["research"] | null }) {
  if (!report?.key_levels.length) return null;
  return <p className="home-report-levels">
    {report.status === "historical" ? "历史" : ""}研究参考 · {report.trade_date} · XAUUSD
    {report.key_levels.map((level, i) => <span key={i}>　{String(level.label || level.role || "参考位")} {formatNumber(typeof level.price === "number" ? level.price : null)}</span>)}
  </p>;
}
