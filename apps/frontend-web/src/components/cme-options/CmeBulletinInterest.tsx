import { useContext } from "react";
import { QueryClientContext } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { useDailyOperations, type CmeSettlementMetrics, type VerifiedCmeInterest } from "@/adapters/systemHealth";
import type { CMEQualitySource } from "@/types/cme-quality";
import { formatCMEExpiryLabel } from "./cmeOptionsFormat";

const number = (value: number) => value.toLocaleString("zh-CN");
const change = (value: number) => `${value > 0 ? "+" : ""}${number(value)}`;
const signed = new Intl.NumberFormat("zh-CN", { signDisplay: "exceptZero", maximumFractionDigits: 2, minimumFractionDigits: 2 });
const fixed = new Intl.NumberFormat("zh-CN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const gex = (usd: number | null) => usd === null ? "持仓覆盖不足" :
  Math.abs(usd) >= 1e8 ? `${signed.format(usd / 1e8)} 亿美元` : `${signed.format(usd)} 美元`;

function SettlementAnalysis({ data, expiry }: { data: CmeSettlementMetrics; expiry?: string }) {
  const months = expiry ? data.months.filter(m => m.expiry === expiry) : data.months;
  const title = expiry ? `${formatCMEExpiryLabel(expiry)}结算分析` : "公报结算分析 · " + months.map(month => month.expiry).join(" / ");
  return <div className="space-y-2 border-t border-[var(--border)] pt-2" aria-label={title}>
    <div className="flex flex-wrap items-baseline gap-x-5 gap-y-1 text-sm">
      <h3 className="font-semibold">{title}</h3>
      {!expiry && <span>所列月全部行权价 · 净 GEX <strong>{gex(data.net_gex)}</strong> / GC 变动 1%</span>}
      {!expiry && data.gamma_flips !== null && <span>Gamma 翻转价 {data.gamma_flips.length
        ? data.gamma_flips.map(price => fixed.format(price)).join("、") : "估值区间内未出现"}</span>}
    </div>
    <div className="overflow-x-auto"><table className="w-full text-left text-sm tabular-nums">
      <thead className="text-xs text-[var(--ink-muted)]"><tr>{["到期月", "期货结算（美元/盎司）", "平值隐波", "25Δ 偏斜¹", "净 GEX / 1%", "持仓最多的行权价"].map(h =>
        <th key={h} scope="col" className="whitespace-nowrap py-1 pr-3 font-medium">{h}</th>)}</tr></thead>
      <tbody>{months.map(m => <tr key={m.expiry} className="border-t border-[var(--border)]">
        <th scope="row" className="py-1.5 pr-3">{formatCMEExpiryLabel(m.expiry)}</th>
        <td className="pr-3">{m.underlying} · {fixed.format(m.settlement)}</td>
        <td className="pr-3">{m.atm_iv === null ? "暂无估值" : `${fixed.format(m.atm_iv * 100)}%`}</td>
        <td className="pr-3">{m.skew_25d === null ? "暂无估值" : `${signed.format(m.skew_25d * 100)} 个百分点`}</td>
        <td className="pr-3">{gex(m.net_gex)}</td>
        <td>{m.peaks.map((p, i) => <span key={p.option_type + p.strike}>{i > 0 && " · "}
          <span data-option-side={p.option_type}>{p.option_type === "CALL" ? "看涨" : "看跌"}</span> {number(p.strike)}（{number(p.open_interest)} 张）
        </span>)}</td>
      </tr>)}</tbody>
    </table></div>
    <p className="text-xs text-[var(--ink-muted)]">¹ 25Δ 看跌隐波减看涨隐波。净 GEX 按公开持仓估算，看涨取正、看跌取负。</p>
    <details className="text-xs text-[var(--ink-muted)]"><summary className="cursor-pointer">结算分析依据</summary>
      <p>第 {data.bulletin} 号公报 · Black-76 结算隐波 · {data.printed_controls} 项原印持仓及变动合计已核对。</p>
      {months.map(m => <p key={m.expiry}>{formatCMEExpiryLabel(m.expiry)} · 最后交易日 {m.last_trade_at.slice(0, 10)} · 已估值 {number(m.modelled_rows)} / {number(m.rows)} 条，覆盖 {number(m.modelled_oi)} / {number(m.open_interest)} 张。</p>)}
      <p>生成于 {new Date(data.available_at).toLocaleString("zh-CN", { timeZone: "Asia/Shanghai", hour12: false })}（北京时间）</p>
      {(["PG62", "PG64"] as const).map(key => <p key={key} className="break-all">{key} SHA-256 {data.sources[key].sha256}</p>)}
    </details>
  </div>;
}

export function CmeBulletinInterest({ data }: { data: VerifiedCmeInterest }) {
  return <section className="v338-panel mb-3 space-y-2" aria-label="黄金期权公报持仓结果">
    <div className="flex flex-wrap items-baseline justify-between gap-2">
      <h2 className="text-base font-semibold">黄金期权公报持仓</h2>
      {data.report_id && <Link className="c335-text-link" to={`/reports/${encodeURIComponent(data.report_id)}`}>阅读本期完整期权研究</Link>}
      <span className="text-xs text-[var(--ink-muted)]">CME OG · {data.trade_date} · {data.phase === "FINAL" ? "最终公告" : "初步公告"} · {data.expiries} 个到期月</span>
    </div>
    <dl className="grid grid-cols-3 divide-x divide-[var(--border)] border-y border-[var(--border)] py-2">
      {([["总持仓", data], ["看涨持仓", data.sides.CALL, "CALL"], ["看跌持仓", data.sides.PUT, "PUT"]] as const).map(([label, row, side]) =>
        <div key={label} className="px-3 first:pl-0"><dt data-option-side={side} className="text-xs text-[var(--ink-muted)]">{label}</dt>
          <dd className="tabular-nums"><strong data-option-side={side} className="text-lg">{number(row.open_interest)}</strong> 张
            <span className="ml-3 text-sm">当日 {change(row.oi_change)}</span></dd></div>)}
    </dl>
    {data.concentrations.map(month => <div className="flex flex-wrap gap-x-5 gap-y-1 text-sm" key={month.expiry}>
      <strong>持仓最多 · {formatCMEExpiryLabel(month.expiry)} · {number(month.open_interest)} 张</strong>
      {month.peaks.map(p => <span key={p.side + p.strike}><span data-option-side={p.side}>{p.side === "CALL" ? "看涨" : "看跌"}</span>集中在行权价 {number(p.strike)}，
        {number(p.open_interest)} 张{p.oi_change !== null && `（${change(p.oi_change)}）`}</span>)}
    </div>)}
    <details className="text-xs text-[var(--ink-muted)]"><summary className="cursor-pointer">持仓依据</summary>
      <p>{data.checked_fields} 项持仓与持仓变化合计已核对。行权价为 GC 期货期权价格。</p>
      <p className="break-all">公报 SHA-256 {data.source_sha256}</p>
    </details>
    {data.settlement && <SettlementAnalysis data={data.settlement} />}
  </section>;
}

type BulletinSelection = {
  source?: CMEQualitySource; expiry?: string;
};

function CurrentBulletin({ expiry, source }: BulletinSelection) {
  // Operations snapshots are partitioned by Beijing availability date, not CME trade date.
  const day = new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Shanghai" }).format(source?.available_at ? new Date(source.available_at) : new Date());
  const query = useDailyOperations(day);
  const result = query.data?.cme_open_interest;
  if (query.isPending || query.isError) return <p className="fa-muted-text" role="status">
    {query.isPending ? "正在读取公报持仓汇总…" : source ? `${source.trade_date} 全量公报汇总暂不可用。` : "最新公报汇总暂不可用。"}
  </p>;
  if (!result || (source && (result.trade_date !== source.trade_date || result.phase !== source.source_phase ||
      result.binding_id !== source.binding_id || result.source_sha256 !== source.raw_sha256))) return null;
  const settlement = result.settlement?.sources.PG64.sha256 === result.source_sha256 ? result.settlement : undefined;
  if (expiry) {
    if (!source || !settlement?.months.some(m => m.expiry === expiry)) return null;
    return <details className="cme-more cme-bulletin">
      <summary>{expiry} · 同版公报结算分析</summary>
      <SettlementAnalysis data={settlement} expiry={expiry} />
    </details>;
  }
  return <details className="cme-more cme-bulletin">
    <summary>公报全量 · {result.expiries} 个到期月 · {number(result.open_interest)} 张（当日 {change(result.oi_change)}）
      {settlement && " · 含分月结算"}</summary>
    <CmeBulletinInterest data={{ ...result, settlement }} />
  </details>;
}

export function LatestCmeBulletinInterest(selection: BulletinSelection) {
  const context = useContext(QueryClientContext);
  const source = selection.source;
  if (!context || (source && (!source.binding_id || !source.raw_sha256 || !source.available_at))) return null;
  return <CurrentBulletin {...selection} />;
}
