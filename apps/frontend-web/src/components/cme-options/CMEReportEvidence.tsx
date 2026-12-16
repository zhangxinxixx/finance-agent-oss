import { useQuery } from "@tanstack/react-query";
import { Link, useLocation } from "react-router-dom";
import { ReportArchiveLink } from "@/components/reports/ReportArchiveLink";
import { cmeReportEvidence } from "@/adapters/cmeReportEvidence";
import { fetchReportDetail } from "@/adapters/reports";
import { fetchReportWorkspace } from "@/adapters/goldWorkspace";
import { TopicBrief } from "@/components/gold-workspace/TopicBrief";
import { useReports } from "@/hooks/useReports";
import { cmeBulletinLabel } from "@/components/reports/reportListMeta";
import { researchTime } from "@/components/gold-workspace/goldPresentation";
import { getDataStatusLabel } from "@/lib/status";
import { readableWarning } from "@/lib/researchReading";
import { FAPageScaffold } from "../shared/FAPageScaffold";
import { formatNumber } from "./cmeOptionsFormat";
import { CMEFrozenComparison } from "./CMEFrozenComparison";

const reportUrl = (id: string) => "/cme-options?" + new URLSearchParams({ report_id: id });
const percent = (v: number | null, unit: string) => v === null ? "—" : formatNumber(v * 100, 2) + unit;

export function CMEReportChoices({ date }: { date: string | null }) {
  const { search } = useLocation();
  const index = useReports({ includeDates: false, registeredOnly: true });
  const choices = index.indexItems.filter(item => item.family === "cme_options_research_markdown" && item.available
    && item.report_id && (!date || item.trade_date === date));
  return <div className="v338-clean-list">
    {index.indexError ? <p role="alert">{index.indexError.message}</p> : !index.indexHasLoaded ?
      <p role="status">正在读取报告目录…</p> : choices.length ? choices.map(item =>
        <Link key={item.report_id} to={reportUrl(item.report_id!)} state={{ announcementSearch: search }} className="c335-text-link">
          {[item.title, cmeBulletinLabel(item.bulletin_phase), researchTime(item.generated_at)].filter(Boolean).join(" · ")} →
        </Link>
      ) : <p>该公告日没有已登记的黄金期权研究报告。</p>}
    <Link className="c335-text-link" to="/reports?types=options_report">全部期权报告 →</Link>
  </div>;
}

function MacroResearchAnalysis({ reportId }: { reportId: string }) {
  const macro = reportId.startsWith("gold_macro_daily:");
  const read = useQuery({
    queryKey: ["report-workspace", reportId],
    enabled: macro,
    queryFn: ({ signal }) => fetchReportWorkspace(reportId, signal),
    retry: false,
    staleTime: 60_000,
  });
  if (!macro || !read.data) return null;
  return <TopicBrief report={read.data.research} topicKeys={["options", "levels", "scenarios"]}
    note="文字判断属于这份宏观报告。下方腿数只在该版期权输入通过核验时展示，两者不互相补数。" />;
}

export function CMEReportEvidence({ reportId }: { reportId: string }) {
  const { state } = useLocation();
  const read = useQuery({
    queryKey: ["cme", "report-evidence", reportId],
    queryFn: async ({ signal }) => cmeReportEvidence(await fetchReportDetail(reportId, signal, "reader"), reportId),
    enabled: Boolean(reportId), retry: false,
  });
  const data = read.error ? null : read.data;
  const scope = data?.range === "main +/-10% native futures settlement; full curve +/-30% with parallel dollar shifts"
    ? "主区为期货结算价 ±10%，完整扫描曲线取 ±30%，各执行价平行移动。" : data?.range;
  return <FAPageScaffold className="cme-options-page-shell"
    hero={<h1 className="fa-page-title">CME 报告冻结证据</h1>}
    actions={<><Link to={{ pathname: "/cme-options", search: state?.announcementSearch }} className="c335-btn">公告工作台</Link>
      {reportId && <ReportArchiveLink reportId={reportId} className="c335-btn">报告原文 →</ReportArchiveLink>}</>}>
    {reportId ? <MacroResearchAnalysis reportId={reportId} /> : null}
    {!reportId ? <p role="alert">缺少所选报告 ID。</p> : read.error ?
      <p role="alert">{read.error.message} <button type="button" className="c335-text-link" onClick={() => void read.refetch()}>重新读取</button></p> :
      !data ? <p role="status">正在读取本版 CME 证据…</p> :
      <div className="c335-view cme-archive">
        <div className="cme-scope">
          <h2 className="fa-section-title">{data.title}</h2>
          <span className="fa-muted-text">
            {data.historical ? "历史回放" : data.candidate ? "研究候选" : "报告归档"}
            {data.macro && " · 宏观报告封存的期权输入"} · 交易日 {data.date} · {cmeBulletinLabel(data.version === "PRELIM" ? "PRELIMINARY" : data.version) ?? data.version ?? "版本未提供"}
            {data.bulletin !== null && " · 第 " + data.bulletin + " 号"} · {data.dataStatus?.toUpperCase() === "LIVE" ? "归档时可用" : getDataStatusLabel(data.dataStatus)}
          </span>
        </div>
        {data.warnings.map((warning, i) => <p className="q-note" key={i}>{readableWarning(warning)}</p>)}
        <div className="ws-metrics ws-metrics--compact">
          <div><span>归档期权腿</span><strong>{formatNumber(data.chainRows)}</strong><small>本版分析范围</small></div>
          <div><span>净 GEX（美元）</span><strong>{formatNumber(data.netGex)}</strong><small>模型口径 · GC 变动 1%</small></div>
          <div><span>期权月份</span><strong>{data.expiries.map(row => row.month).join(" / ") || "—"}</strong><small>对应标的见下表</small></div>
        </div>
        {data.comparison && <CMEFrozenComparison data={data.comparison} />}
        <section className="ws-panel"><div className="ws-panel-head"><h2>合约、估值锚与波动率</h2></div>
          {scope && <p className="q-note">{scope}</p>}
          {data.strikeMin !== null && data.strikeMax !== null && <p className="q-note">归档研究执行价范围 {formatNumber(data.strikeMin)}–{formatNumber(data.strikeMax)} 美元/盎司</p>}
          <div className="c335-table-wrap"><table className="c335-table">
            <thead><tr>{["期权月", "期货标的", "到期", "期货估值锚 F", "ATM IV", "25Δ Put−Call", "10Δ Put−Call"].map(label => <th key={label}>{label}</th>)}</tr></thead>
            <tbody>{data.expiries.map(row => <tr key={row.month}><td>{row.month}</td><td>{row.underlying ?? "—"}</td>
              <td title={row.date ?? undefined}>{row.date?.includes("T") ? researchTime(row.date) : row.date ?? "—"}{row.estimated && "（估算）"}</td><td>{formatNumber(row.f, 2)} · {row.fSource === "parity_inferred" ? "平价估算" : row.fSource ?? "来源未提供"}</td>
              <td>{percent(row.atm,"%")}</td><td>{percent(row.skew25," pp")}</td><td>{percent(row.skew10," pp")}</td></tr>)}</tbody>
          </table></div>
        </section>
        {(data.greekScope || data.priorChain || data.officialEvents) && <section className="ws-panel"><div className="ws-panel-head"><h2>分析口径与未完成的比较</h2></div>
          {data.greekScope && <p className="q-note">{data.greekScope}</p>}
          {data.priorChain && <p className="q-note">{data.priorChain}</p>}
          {data.officialEvents && <p className="q-note">{data.officialEvents}</p>}
        </section>}
        {data.months.some(row => row.month !== "合计") && <section className="ws-panel"><div className="ws-panel-head"><h2>分月敞口与风险</h2></div>
          <div className="c335-table-wrap"><table className="c335-table"><thead><tr>
            {["月份", "范围", "期权腿", "完成估值", "持仓量", "净 GEX", "Delta（盎司）", "Vega", "Theta / 日"].map(label => <th key={label}>{label}</th>)}
          </tr></thead><tbody>{data.months.filter(row => row.month !== "合计").map(row => <tr key={row.month + row.scope}>
            <td>{row.month}</td><td>{row.scope}</td><td>{formatNumber(row.rows)}</td><td>{formatNumber(row.modelled)}</td>
            <td>{formatNumber(row.oi)}</td><td>{formatNumber(row.netGex)}</td><td>{formatNumber(row.deltaOz)}</td>
            <td>{formatNumber(row.vega)}</td><td>{formatNumber(row.theta)}</td>
          </tr>)}</tbody></table></div>
        </section>}
        {data.walls.length > 0 && <section className="ws-panel"><div className="ws-panel-head"><h2>保存的墙位</h2><span>{data.walls.length} 行</span></div>
          <div className="c335-table-wrap"><table className="c335-table"><thead><tr>
            {["期权月", "执行价", "持仓量", "公告 |ΔOI|", "常规成交", "PNT", "GEX", "墙分"].map(label => <th key={label}>{label}</th>)}
          </tr></thead><tbody>{data.walls.map((row, i) => <tr key={i}>
            <td>{row.expiry ?? "—"}</td><td>{formatNumber(row.strike)}</td><td>{formatNumber(row.oi)}</td><td>{formatNumber(row.change)}</td>
            <td>{formatNumber(row.regular)}</td><td>{formatNumber(row.pnt)}</td><td>{formatNumber(row.gex)}</td><td>{formatNumber(row.score, 2)}</td>
          </tr>)}</tbody></table></div>
        </section>}
        {data.flows.length > 0 && <section className="ws-panel"><div className="ws-panel-head"><h2>保存的主动成交</h2><span>{data.flows.length} 行</span></div>
          <div className="c335-table-wrap"><table className="c335-table"><thead><tr>
            {["期权月", "方向", "执行价", "主区", "公告 ΔOI", "常规成交", "PNT"].map(label => <th key={label}>{label}</th>)}
          </tr></thead><tbody>{data.flows.map((row, i) => <tr key={i}>
            <td>{row.expiry ?? "—"}</td><td data-option-side={row.right}>{row.right === "CALL" ? "Call" : row.right === "PUT" ? "Put" : row.right ?? "—"}</td>
            <td>{formatNumber(row.strike)}</td><td>{row.main ? "是" : "否"}</td><td>{formatNumber(row.change)}</td>
            <td>{formatNumber(row.regular)}</td><td>{formatNumber(row.pnt)}</td>
          </tr>)}</tbody></table></div>
        </section>}
        {data.ranges.length > 0 && <section className="ws-panel"><div className="ws-panel-head"><h2>合并敞口按研究范围拆分</h2></div>
          <div className="c335-table-wrap"><table className="c335-table"><thead><tr>
            <th>范围</th><th>期权腿数</th><th>完成估值</th><th>净 GEX（美元 / GC 变动 1%）</th>
          </tr></thead><tbody>{data.ranges.map((row, index) => <tr key={row.scope ?? index}>
            <td>{row.scope === "full" ? "全链" : row.scope === "main" ? "主区" : row.scope === "tail" ? "主区以外" : row.scope ?? "—"}</td>
            <td>{formatNumber(row.rows)}</td><td>{formatNumber(row.modelled)}</td><td>{formatNumber(row.netGex)}</td>
          </tr>)}</tbody></table></div>
        </section>}
        <section className="ws-panel"><div className="ws-panel-head"><h2>公告 TOTAL 对账</h2>{data.checks.length > 0 && <span>{data.checks.length} 项记录</span>}</div>
          {data.checks.length ? <div className="c335-table-wrap"><table className="c335-table">
            <thead><tr>{["期权月", "方向", "字段", "明细行数", "明细合计", "官方合计", "差额", "原件页"].map(label => <th key={label}>{label}</th>)}</tr></thead>
            <tbody>{data.checks.map((row, i) => <tr key={i}><td>{row.expiry ?? "—"}</td><td data-option-side={row.side}>{row.side ?? "—"}</td><td>{row.field ?? "—"}</td>
              <td>{formatNumber(row.rows)}</td><td>{formatNumber(row.actual)}</td><td>{formatNumber(row.expected)}</td><td>{formatNumber(row.diff)}</td><td>{formatNumber(row.page)}</td></tr>)}</tbody>
          </table></div> : <p className="q-note">本版输入未附逐项官方 TOTAL 对账。</p>}
        </section>
        <section className="ws-panel"><div className="ws-panel-head"><h2>快照与原件</h2></div>
          <p>期权快照 <code>{data.snapshotId}</code></p>
          {data.documents.map(doc => <p key={doc.section}>{doc.section} · {formatNumber(doc.pages)} 页 · SHA-256 <code className="break-all">{doc.sha256 ?? "未提供"}</code></p>)}
        </section>
      </div>}
  </FAPageScaffold>;
}
