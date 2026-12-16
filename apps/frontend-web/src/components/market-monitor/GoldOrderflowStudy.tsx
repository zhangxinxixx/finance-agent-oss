import { useState, type ReactNode } from "react";
import { RefreshCw } from "lucide-react";
import { FAPageScaffold } from "@/components/shared/FAPageScaffold";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import { LoadingSkeleton } from "@/components/shared/LoadingSkeleton";
import { useGoldOrderflowStudy, type StudyReading, type StudyStatus, type StudyReport } from "@/hooks/useGoldOrderflowStudy";
import { MarketSectionNav } from "./MarketSectionNav";
import { GoldOrderflowVisualDesk } from "./GoldOrderflowVisualDesk";
import { useCoinGlass } from "@/hooks/useCoinGlass";
import { useGateFlow } from "@/hooks/useGateFlow";
import { CoinGlassPositioning } from "./CoinGlassPositioning";
import { GateFlowDesk } from "./GateFlowDesk";
import "@/styles/gold-orderflow.css";

const venues = [
  { id: "bitfinex_xaut_usd", name: "Bitfinex", pair: "XAUT/USD", group: "spot" },
  { id: "coinbase_paxg_usd", name: "Coinbase", pair: "PAXG/USD", group: "spot" },
  { id: "kraken_paxg_usd", name: "Kraken", pair: "PAXG/USD", group: "spot" },
  { id: "binance_xauusdt", name: "Binance", pair: "XAU/USDT", group: "linear_perpetual" },
  { id: "bybit_xauusdt", name: "Bybit", pair: "XAU/USDT", group: "linear_perpetual" },
] as const;
const sourceNames: Record<string, string> = {
  coinbase_l3: "Coinbase PAXG/USD · L3 快照", binance_rest: "Binance 永续 · REST",
  binance_archive: "Binance 永续 · 历史归档",
};
const states: Record<string, string> = {
  synchronized: "已同步", captured: "已采集", partial: "部分可用", unavailable: "不可用",
  waiting: "等待发布", gap: "采集中断", no_completed_bars: "等待收盘",
};
const modelStates: Record<string, string> = {
  evaluated: "已检验", insufficient_samples: "样本不足", constant_training_feature: "训练期特征无变化",
};
const beijing = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
});
function when(value: string | number | null | undefined) {
  if (value == null) return "—";
  if (typeof value === "number" && !Number.isFinite(value)) return "—";
  const date = new Date(typeof value === "number" ? value * 1000 : value);
  return Number.isFinite(date.getTime()) ? beijing.format(date) : "—";
}
function number(value: number | null | undefined, digits = 0) {
  return typeof value === "number" && Number.isFinite(value)
    ? value.toLocaleString("zh-CN", { maximumFractionDigits: digits }) : "—";
}

function Table({ label, columns, children }: { label: string; columns: string[]; children: ReactNode }) {
  return <div className="market-table-scroll"><table className="market-v338-table" aria-label={label}>
    <thead><tr>{columns.map(column => <th key={column} scope="col">{column}</th>)}</tr></thead>
    <tbody>{children}</tbody>
  </table></div>;
}

function SourceState({ state }: { state?: string }) {
  if (!state) return <>待观测</>;
  const tone = state === "unavailable" || state === "partial" || state === "gap" ? "warn" : "neutral";
  return <FAStatusPill tone={tone} dot={false}>{states[state] ?? state}</FAStatusPill>;
}

function sourceDetail(s: StudyStatus["sources"][number], references: StudyStatus["references"]) {
  const ref = references.find(item => item.ticker === s.source);
  if (ref && s.status === "captured") return `已存 ${number(ref.bars)} 根分钟线，最近收盘 ${when(ref.last_close)}`;
  const httpStatus = s.detail.match(/(?:Client|Server) error '(\d{3})/);
  if (httpStatus) return `公开接口返回 HTTP ${httpStatus[1]}`;
  if (s.detail === "No completed UTC study day yet") return "等待首个 UTC 研究日结束";
  return s.detail;
}

function CaptureTable({ status }: { status: StudyStatus }) {
  return <Table label="各市场采集状态" columns={["市场", "品种", "市场类型", "上次连接状态", "完整分钟", "原始帧数", "最近完整收盘"]}>
    {venues.map(v => {
      const row = status.markets.find(item => item.market === v.id);
      return <tr key={v.id}><th scope="row">{v.name}</th><td>{v.pair}</td><td>{v.group === "spot" ? "代币现货" : "线性永续"}</td>
        <td><SourceState state={status.sources.find(item => item.source === v.id)?.status} /></td>
        <td>{number(row?.complete_minutes)}</td><td>{number(row?.frames)}</td><td>{when(row?.last_complete_end)}</td></tr>;
    })}
  </Table>;
}

function ReportTables({ report }: { report: StudyReport }) {
  const [horizon, setHorizon] = useState("15");
  return <>
    <section className="gold-orderflow-section" aria-labelledby="orderflow-metrics">
      <div className="gold-orderflow-section-heading"><h2 id="orderflow-metrics">分钟订单流</h2>
        <span>报告发布 {when(report.generated_at)}</span></div>
      <Table label="阶段报告中的最近完整分钟" columns={["市场", "收盘时间", "中间价", "价差（bp）", "OBI", "OFI", "成交 Delta", "CVD"]}>
        {venues.map(v => {
          const market = report.markets_by_type?.[v.group]?.[v.id];
          const m = market?.last_minute;
          return <tr key={v.id}><th scope="row">{v.name}<small>{v.pair}</small></th><td>{when(market?.last_close_epoch)}</td>
            <td>{number(m?.mid, 3)}</td><td>{number(m?.spread_bps, 3)}</td><td>{number(m?.obi, 4)}</td>
            <td>{number(m?.ofi_base, 5)}</td><td>{number(m?.delta_base, 5)}</td><td>{number(m?.cvd_base, 5)}</td></tr>;
        })}
      </Table>
      <p className="gold-orderflow-note">中间价按各市场报价币显示。OBI 介于 −1 和 +1 之间。OFI、成交 Delta 和 CVD 按各自基币计量，CVD 从连续采集段起点累计。</p>
    </section>
    <section className="gold-orderflow-section" aria-labelledby="orderflow-forward">
      <div className="gold-orderflow-section-heading"><h2 id="orderflow-forward">XAUUSD 前向检验</h2>
        <span>OANDA 参考收盘 {number(report.forward_label_reference_closes)} 根</span></div>
      {report.forward_label_reference_closes === 0
        ? <p className="gold-orderflow-note">研究窗口尚无 XAUUSD 参考收盘。1、5、15 分钟收益等待配对。</p>
        : <>
          <label>OFI 与未来收益 <select value={horizon} onChange={e => setHorizon(e.target.value)}>
            {["1", "5", "15"].map(h => <option key={h} value={h}>{h} 分钟</option>)}</select></label>
          <Table label="各市场 OFI 与未来 XAUUSD 收益" columns={["市场", "配对数", "训练样本", "测试样本", "全样本相关系数", "样本外检验"]}>
            {venues.map(v => {
              const fit = report.markets_by_type?.[v.group]?.[v.id]?.xauusd_forward?.[horizon]?.signals?.ofi_base;
              return <tr key={v.id}><th scope="row">{v.name}</th><td>{number(fit?.n)}</td><td>{number(fit?.train_n)}</td><td>{number(fit?.test_n)}</td>
                <td>{number(fit?.pearson, 4)}</td><td>{fit ? modelStates[fit.status] ?? fit.status : "待观测"}</td></tr>;
            })}
          </Table>
        </>}
    </section>
  </>;
}

function WindowEvidence({ reading }: { reading: StudyReading }) {
  return <details className="orderflow-disclosure">
    <summary>核对这五分钟的成交与盘口</summary>
    <Table label="判断使用的五分钟证据" columns={["市场", "窗口覆盖", "成交记录", "主动买量", "主动卖量", "盘口净变化 OFI", "中间价变化（bp）"]}>
      {reading.markets.map(m => <tr key={m.market}><th scope="row">{m.name}<small>{venues.find(v => v.id === m.market)?.pair}</small></th>
        <td>{m.minutes}/5{m.reason && <small>{m.reason}</small>}</td><td>{number(m.trades)}</td><td>{number(m.buy, 8)}</td>
        <td>{number(m.sell, 8)}</td><td>{number(m.ofi, 6)}</td><td>{number(m.mid_change_bps, 3)}</td></tr>)}
    </Table>
    <p className="gold-orderflow-note">按本机接收时间归入 UTC 分钟，只使用同一采集段的连续完整分钟。买量、卖量和 OFI 按各市场基币计算。Binance 使用聚合成交记录。中间价变化需要窗口起止两端的报价。</p>
    {reading.markets.map(m => {
      const sample = m.absorption;
      if (!sample) return null;
      const base = venues.find(v => v.id === m.market)?.pair.split("/")[0];
      return <p className="gold-orderflow-note" key={m.market}>{m.name} · {when(sample.minute_end)} 收盘的这一分钟，匹配到盘口变化的同侧主动成交量为 {number(sample.matched_base, 8)} {base}，其中 {number(sample.fraction * 100, 2)}% 出现成交价位补量且中间价未沿成交方向移动。</p>;
    })}
  </details>;
}

function ReadingPanel({ data, retained }: { data: StudyReading; retained: boolean }) {
  const { validation } = data;
  return <div className="orderflow-reading">
    <GoldOrderflowVisualDesk data={data} retained={retained} />
    <section className="orderflow-outlook" aria-labelledby="orderflow-use">
      <div className="orderflow-dateline"><strong>XAUUSD · 未来 1、5、15 分钟</strong>
        {validation.report_as_of && <span>检验报告 {when(validation.report_as_of)}</span>}</div>
      <h3 id="orderflow-use">{validation.headline}</h3>
      <details className="orderflow-disclosure">
        <summary>各期限的验证依据</summary>
        <p>{validation.detail}</p>
        {validation.horizons.map(h => <div className="orderflow-horizon" key={h.minutes}>
          <strong>{h.minutes} 分钟 · {h.label}</strong><p>{h.detail}</p></div>)}
      </details>
    </section>
    {data.groups.length > 0 && <details className="orderflow-disclosure">
      <summary>现货与永续的成交、盘口与承接依据</summary>
      <div className="orderflow-groups">{data.groups.map(g => <section key={g.group} aria-label={g.label + "解读"}>
        <div className="orderflow-dateline"><strong>{g.label}</strong><span>{g.covered}/{g.expected} 家窗口可核实</span></div>
        <h3>{g.verdict}</h3><p>{g.detail}</p><p>{g.response}</p>
        {g.absorption && <p className="orderflow-passive">{g.absorption}</p>}
      </section>)}</div>
    </details>}
    {data.markets.length > 0 && <WindowEvidence reading={data} />}
  </div>;
}

export function GoldOrderflowStudy() {
  const [showEvidence, setShowEvidence] = useState(false);
  const { reading, status, report, unconfigured } = useGoldOrderflowStudy(showEvidence);
  const coinGlass = useCoinGlass();
  const gate = useGateFlow();
  const period = reading.data ?? status.data ?? report.data;
  const statusAgeMinutes = status.data ? Math.floor((Date.now() - Date.parse(status.data.as_of_utc)) / 60_000) : 0;
  const refreshing = gate.saved.isFetching || coinGlass.saved.isFetching || reading.isFetching ||
    (showEvidence && (status.isFetching || report.isFetching));
  function refresh() {
    void gate.saved.refetch();
    void coinGlass.saved.refetch();
    void reading.refetch();
    if (showEvidence) { void status.refetch(); void report.refetch(); }
  }
  return <FAPageScaffold className="market-monitor-page-shell gold-orderflow" bodyClassName="fa-page-stack" toolbar={
    <header className="v338-page-head market-workspace-header">
      <div className="market-workspace-title-block"><h1 className="fa-page-title">黄金订单流</h1>
        <p className="v338-page-head-meta">{period ? `分钟研究窗口 ${when(period.start_utc)} 至 ${when(period.end_utc)} · 北京时间` : "合约持仓与主动成交 · 北京时间"}</p></div>
      <button type="button" className="v338-btn v338-btn-sm" disabled={refreshing || coinGlass.capture.isPending || gate.capture.isPending}
        onClick={refresh}><RefreshCw size={14} aria-hidden="true" />{refreshing ? "正在读取" : "重新读取"}</button>
    </header>}>
    <MarketSectionNav active="market-orderflow" />
    <div id="market-orderflow">
      <GateFlowDesk {...gate} />
    </div>
    <CoinGlassPositioning {...coinGlass} />
    {unconfigured ? <p className="gold-orderflow-note">五家交易所的分钟盘口研究尚未配置。</p> : <>
    <div>
      {reading.isPending && <div role="status" aria-busy="true">
        <p>正在核对最近五分钟的实际成交与盘口…</p>
        <div className="flow-desk-grid" aria-hidden="true"><LoadingSkeleton variant="panel" rows={4} /><LoadingSkeleton variant="panel" rows={3} /></div>
      </div>}
      {reading.isError && <p role="alert">本次盘面解读读取失败。{reading.error.message}{reading.data ? " 下方保留上次成功读取的窗口。" : ""}</p>}
      {reading.data && <ReadingPanel data={reading.data} retained={reading.isError} />}
    </div>
    <details className="orderflow-disclosure orderflow-operations" onToggle={e => setShowEvidence(e.currentTarget.open)}>
      <summary>采集状态与阶段报告明细</summary>
      {showEvidence && <>
      <section className="gold-orderflow-section" aria-labelledby="orderflow-status">
      <div className="gold-orderflow-section-heading"><h2 id="orderflow-status">市场采集</h2>
        {status.data && <span>状态更新 {when(status.data.as_of_utc)}</span>}</div>
      {status.isPending && <p role="status">正在读取采集状态…</p>}
      {statusAgeMinutes >= 1 && <p className="gold-orderflow-note" role="status">以下为 {number(statusAgeMinutes)} 分钟前保存的采集状态。</p>}
      {status.isError && <p role="alert">采集状态读取失败。{status.error.message}</p>}
      {status.data && <CaptureTable status={status.data} />}
    </section>
    {report.isPending && <p role="status">正在读取阶段报告…</p>}
    {report.isError && <p role="alert">阶段报告读取失败。{report.error.message}</p>}
    {report.data && <ReportTables report={report.data} />}
    {status.data && <details className="gold-orderflow-sources"><summary>参考行情与补充数据源</summary>
      <Table label="参考行情与补充数据源" columns={["来源", "最近状态", "最新回执", "来源说明"]}>
        {status.data.sources.filter(s => !venues.some(v => v.id === s.source)).map(s =>
          <tr key={s.source}><th scope="row">{sourceNames[s.source] ?? s.source}</th><td><SourceState state={s.status} /></td>
            <td>{when(s.at)}</td><td>{sourceDetail(s, status.data.references)}</td></tr>)}
      </Table>
    </details>}
    </>}
    </details>
    </>}
  </FAPageScaffold>;
}
