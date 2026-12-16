import { useReadingChoice } from "@/components/shared/ReadingSurface";
import { ArrowRight, ArrowUpRight, ChevronDown, FileClock, FileText, GitFork, History, ScanEye } from "lucide-react";
import { Link } from "react-router-dom";
import { sameResearchInstant } from "@/adapters/researchWorkbench";
import { biasPresentation, researchTime } from "@/components/gold-workspace/goldPresentation";
import { reportTopic, type ReadingReport } from "@/components/gold-workspace/ResearchReadingLayout";
import { InlineMarkdown } from "@/components/reports/MarkdownViewerBlocks";
import { parseInlineMarkdown, parseMarkdown, type MarkdownTableBlock } from "@/components/reports/markdownViewerModel";
import { reportEditionLink } from "@/components/reports/reportEditionLink";
import { StatusPill } from "@/components/ui/primitives";
import { getStatusLabel } from "@/components/shared/statusMeta";
import type { ReportItem } from "@/types/dashboard";
import type { useDashboardEdition } from "./useDashboardEdition";

function reportUpdateNote(research: ReadingReport, readFailed: boolean): string | null {
  if (readFailed) return "暂时无法确认是否有更新的报告。";
  if (research.latest_status === "available") return null;
  const task = research.latest_trade_date ? `${research.latest_trade_date} 的研究任务` : "最近一次研究任务";
  if (research.latest_run_status === "running") return `${task}正在运行，报告尚未生成。`;
  if (research.latest_run_status === "pending") return `${task}正在排队。`;
  if (research.latest_reason === "research_draft_needs_revision") {
    return `${research.latest_trade_date ? research.latest_trade_date + " 的" : "最近一期的"}初稿已写好，复核要求修订。`;
  }
  if (research.latest_reason === "input_validation_blocked") {
    const input = research.latest_trade_date ? `${research.latest_trade_date} 的研究数据` : "最近一次的研究数据";
    return `${input}未通过核验，尚无新的可读版本。`;
  }
  if (research.latest_run_status === "cancelled") return `${task}已取消。`;
  if (research.latest_reason === "research_generation_failed") return `${task}未能生成报告。`;
  if (research.latest_reason === "research_not_completed") return `${task}尚未完成。`;
  return null;
}

function ReportLead({ text }: { text: string }) {
  const tokens = parseInlineMarkdown(text);
  if (tokens.length === 1 && tokens[0].type === "bold") {
    const paragraph = tokens[0].text;
    const end = paragraph.indexOf("。") + 1;
    if (end > 0 && end < paragraph.length) {
      return <><strong>{paragraph.slice(0, end)}</strong>{paragraph.slice(end)}</>;
    }
  }
  return <InlineMarkdown text={text} />;
}

const positions = [["flat", "空仓"], ["long", "持多"], ["short", "持空"]] as const;

function shortScenarios(report: ReadingReport) {
  return report.horizons.short_term.sections.flatMap(section => parseMarkdown(section.content))
    .find((block): block is MarkdownTableBlock => block.type === "table" && block.headers.some(header => /情景|路径/.test(header)));
}

/** The selected position is a reading perspective, never a portfolio change. */
function ReportGuidance({ report }: { report: ReadingReport }) {
  const [selected, select] = useReadingChoice<(typeof positions)[number][0]>("position:" + report.report_id, "flat");
  const [chosenPath, choosePath] = useReadingChoice<string | null>("scenario:" + report.report_id, null);
  const plan = report.trade_plan;
  const observation = reportTopic(report, "observation");
  const label = report.status === "historical" ? "当时建议" : "本版建议";
  if (!plan) {
    return observation?.basis === "verified_report_topics"
      ? <div className="home-guidance"><p><strong>{label}　</strong><InlineMarkdown text={observation.judgment} /></p></div>
      : null;
  }
  if (!sameResearchInstant(plan.as_of, report.as_of)) {
    return <p className="home-warning">建议与本版报告的截止时间不一致，暂不展示。</p>;
  }
  const available = positions.filter(([key]) => plan.position_guidance[key].trim());
  const active = available.find(([key]) => key === selected) ?? available[0];
  const checks = plan.attention_points;
  // Only the report's explicit gap headings may appear outside the full checklist.
  const gaps = checks.flatMap(point => point.match(/^(4H|1H|15m) 数据缺口：/)?.[1] ?? []);
  const table = shortScenarios(report);
  const paths = table && /路径|情景/.test(table.headers[0]) && table.headers.length > 1
    ? table.rows.filter(row => row.every(cell => cell.trim())) : [];
  const shownPath = paths.find(row => row[0] === chosenPath);
  const actionTone = /观望|等待|暂停|谨慎|防御|轻仓/.test(plan.current_action)
    ? "warn"
    : /做多|低吸|偏多|回踩买|顺势多/.test(plan.current_action)
      ? "up"
      : /做空|偏空|逢高空|减仓/.test(plan.current_action)
        ? "down"
        : "gold";
  return <section className="home-guidance" aria-label={label}>
    <div className="home-guidance-head">
      <strong>{label}</strong>
      <b data-action-tone={actionTone}>{plan.current_action}</b>
      {gaps.length > 0 && <span className="home-warning">{gaps.join("、")} 数据缺口</span>}
      {available.length > 1 && <div className="v338-seg" role="group" aria-label="按持仓查看报告建议">
        {available.map(([key, name]) => <button type="button" key={key}
          aria-pressed={key === active[0]} className={key === active[0] ? "active" : ""}
          onClick={() => select(key)}>{name}</button>)}
      </div>}
    </div>
    {active && <p aria-live="polite"><InlineMarkdown text={plan.position_guidance[active[0]]} /></p>}
    <div className="home-links home-guidance-links">
      {paths.length > 0 && <div className="home-links" role="group" aria-label="核对报告情景">
        <span>{report.status === "historical" ? "当时情景" : "短线情景"}</span>
        {paths.map(([name]) => <button type="button" key={name} aria-expanded={chosenPath === name}
          onClick={() => choosePath(chosenPath === name ? null : name)}>
          {parseInlineMarkdown(name).map(token => token.text).join("")} <ChevronDown size={13} aria-hidden="true" />
        </button>)}
      </div>}
      {checks.length > 0 && <details>
        <summary>确认条件与风险（{checks.length}） <ChevronDown size={13} aria-hidden="true" /></summary>
        <ul>{checks.map((point, i) => <li key={i}><InlineMarkdown text={point} /></li>)}</ul>
      </details>}
      {!paths.length && report.horizons.short_term.status !== "unavailable" && <a href="#home-report-scenarios">对照短线情景 ↓</a>}
    </div>
    {table && shownPath && <div className="home-path" aria-live="polite">
      <dl>{table.headers.slice(1).map((header, i) => <div key={i}>
        <dt><InlineMarkdown text={header} /></dt><dd><InlineMarkdown text={shownPath[i + 1]} /></dd>
      </div>)}</dl>
      <a href="#home-report-scenarios">对照全部情景 ↓</a>
    </div>}
  </section>;
}

export function DashboardConclusion({
  current, report, editionId, draftUrl, registered, failed, archive, warnings, catalogLoading,
}: {
  current: ReadingReport;
  report: ReadingReport | null;
  editionId: string | null;
  draftUrl: string | null;
  registered?: ReportItem;
  failed: boolean;
  archive: ReturnType<typeof useDashboardEdition>;
  warnings: string[];
  catalogLoading: boolean;
}) {
  const checking = !failed && (catalogLoading || archive.isFetching);
  const draft = draftUrl ? current.draft_preview : null;
  const lead = report && parseMarkdown(report.summary).find(block => block.type === "paragraph");
  const conclusion = draftUrl ? draft?.conclusion : lead?.type === "paragraph" ? lead.content : null;
  const heading = report && parseMarkdown(report.narrative).find(block => block.type === "heading" && block.level === 1);
  const rawTitle = heading?.type === "heading" ? heading.content : null;
  const editionName = rawTitle?.match(/^(黄金宏观(?:早报|日报|晚报|周报))｜/)?.[1];
  const headline = editionName ? rawTitle?.slice(editionName.length + 1) : rawTitle;
  const reportUrl = report?.report_id ? `/reports/${encodeURIComponent(report.report_id)}` : null;
  const title = registered?.title || "黄金研究报告";
  const reportTitle = report?.trade_date && !title.includes(report.trade_date) ? `${report.trade_date} ${title}` : title;
  const historical = report?.status === "historical";
  const candidate = report?.output_mode === "candidate";
  const dataStatus = report?.data_status ?? (registered?.run_id === report?.run_id ? registered?.data_status : null);
  const bias = !failed && !historical && !candidate && report?.latest_status === "available" && report.bias;
  const note = draftUrl ? null : reportUpdateNote(current, failed);
  const review = report?.review_status === "pending" ? "待复核 · 未发布" : "未发布";
  return (
    <article className="v338-panel v338-compass-main">
      <div className="home-meta">
        {historical ? (
          <strong><History size={15} aria-hidden="true" />
            {candidate ? `历史候选稿 · ${review}` : "历史报告"}
          </strong>
        ) : <>
          <strong>{draftUrl ? "研究原稿" : "综合判断"}</strong>
          {draftUrl ? <StatusPill tone="warn">复核未通过 · 未发布</StatusPill> : candidate ? (
            <StatusPill tone="warn">候选稿 · {review}</StatusPill>
          ) : bias ? <StatusPill tone="info">本期对黄金的判断为{biasPresentation(bias).label}</StatusPill> : null}
        </>}
        {editionName && <span>{editionName}</span>}
        {(dataStatus === "partial" || dataStatus === "stale") &&
          <StatusPill tone="warn">{getStatusLabel(dataStatus)}</StatusPill>}
        {report?.as_of && <span>截至 {researchTime(report.as_of).replace(/:00 北京时间$/, " 北京时间")}</span>}
      </div>
      {historical && <p className="home-archive-note">
        文中价格和判断仅供复盘。刷新行情不会更新这份历史研究。
      </p>}
      {draftUrl ? (
        <h2><Link to={draftUrl}>{current.latest_trade_date} 黄金宏观日报原稿 <ArrowRight size={17} /></Link></h2>
      ) : reportUrl ? (
        <h2><Link to={reportUrl}>{headline || reportTitle}</Link></h2>
      ) : (
        <h2>{failed ? "暂时无法读取报告" : checking ? "正在核对历史报告…" : "当期没有可读研究"}</h2>
      )}
      {conclusion ? (
        <div className="home-lead">
          <h3 className="sr-only">{draftUrl ? "原稿结论" : "报告结论"}</h3>
          <p><ReportLead text={conclusion} /></p>
        </div>
      ) : reportUrl || draftUrl ? <p>本版暂无可摘录的结论。</p> : null}
      {!reportUrl && !draftUrl && !checking && warnings.length > 0 && (
        <ul className="home-gaps">{warnings.map(warning => <li key={warning}>{warning}</li>)}</ul>
      )}
      {draft && draft.review_comments.length > 0 && (
        <details className="v338-conclusion-review">
          <summary>查看这段结论的复核意见</summary>
          {draft.review_comments.map(comment => <p key={comment}>{comment}</p>)}
        </details>
      )}
      {note && <p className="home-warning">{note}</p>}
      {archive.error && <p className="home-warning" role="alert">{archive.error} <button className="v338-text-link" onClick={archive.refetch}>重读历史报告</button></p>}
      {!failed && !draftUrl && report && editionId && <ReportGuidance key={editionId} report={report} />}
      <footer className="home-edition">
        <div className="home-links">
          {reportUrl && headline && <Link to={reportUrl} title={reportTitle}>
            <FileText size={14} aria-hidden="true" />{candidate ? "候选稿原文" : "报告原文"}
          </Link>}
          {editionId && <>
            <details className="home-identity"><summary>版次信息 <ChevronDown size={13} aria-hidden="true" /></summary>
              {headline && <p>{reportTitle}</p>}
              <p>研究日 {report?.trade_date}</p>
              <p>数据截止 {researchTime(report?.as_of)}</p>
              {registered?.generated_at && registered.run_id === report?.run_id &&
                <p>报告生成 {researchTime(registered.generated_at)}</p>}
              <p>报告 {editionId}</p>
              <p>运行 {report?.run_id}</p>
              <p>快照 {report?.snapshot_id}</p>
            </details>
            <Link to={reportEditionLink("/dashboard/analysis#research-history", editionId)}>观点演进</Link>
            <Link to={reportEditionLink("/dashboard/analysis#research-review", editionId)}>预测复盘</Link>
          </>}
          {!reportUrl && !draftUrl && (archive.archive?.report_id
            ? <Link to={`/reports/${encodeURIComponent(archive.archive.report_id)}`}>查看历史报告 · {archive.archive.title}</Link>
            : <Link to="/reports">查看历史报告</Link>)}
        </div>
      </footer>
    </article>
  );
}

export function DashboardConditions({ report }: { report: ReadingReport | null }) {
  const change = reportTopic(report, "market_evolution");
  const alternative = change?.alternatives;
  const watch = change?.falsification || reportTopic(report, "risks")?.falsification;
  if (!change?.judgment && !alternative && !watch) return null;
  return <div className="home-considerations">
    <p className="home-footnote">{report?.status === "historical" ? "历史研究" : "研究"} · {report?.trade_date} · 本版判断依据</p>
    {change?.judgment && <div className="home-condition" data-kind="change"><strong><FileClock size={15} aria-hidden="true" />较上期变化</strong><p><InlineMarkdown text={change.judgment} /></p></div>}
    {alternative && <div className="home-condition" data-kind="divergence"><strong><GitFork size={15} aria-hidden="true" />主要分歧</strong><p><InlineMarkdown text={alternative} /></p></div>}
    {watch && <div className="home-condition" data-kind="watch"><strong><ScanEye size={15} aria-hidden="true" />改判条件</strong><p><InlineMarkdown text={watch} /></p></div>}
  </div>;
}

const topics = [
  ["credit", "信用风险"], ["real_rates", "实际利率"], ["dollar", "美元"],
  ["flows", "黄金资金"], ["oil", "能源"], ["liquidity", "流动性"],
  ["curve_policy", "政策路径"], ["growth_inflation", "增长与通胀"], ["labor", "就业"],
] as const;

const lenses = [
  ["compare", "综合对照"],
  ["judgment", "判断"], ["facts", "数据依据"], ["transmission", "传导"], ["response", "市场反应"],
  ["alternatives", "分歧"], ["falsification", "验证"],
] as const;

/** Only statements bound to the selected edition are compared with one another. */
export function driverTopics(report: ReadingReport) {
  return topics.flatMap(([key, label]) => {
    const topic = reportTopic(report, key);
    return topic?.basis === "verified_report_topics" ? [{ topic, label }] : [];
  });
}

export function DriverReadings({ report, editionId }: { report: ReadingReport; editionId: string | null }) {
  const [lens, setLens] = useReadingChoice<(typeof lenses)[number][0]>("lens", "compare");
  const [expanded, setExpanded] = useReadingChoice<boolean>("expanded", false);
  const rows = driverTopics(report);
  if (!rows.length) return null;
  const shown = rows.slice(0, expanded ? rows.length : 3);
  const topicLink = ({ topic, label }: (typeof rows)[number]) => editionId
    ? <Link to={reportEditionLink(`/dashboard/analysis#topic-${topic.key}`, editionId)}>{label}<ArrowUpRight size={14} aria-hidden="true" /></Link>
    : label;
  return (
    <article className="v338-panel home-drivers" id="home-drivers" tabIndex={-1}>
      <div className="home-section-head">
        <h2>驱动分析 <small>{report.status === "historical" ? "历史" : "本版"}研究 · {report.as_of ? researchTime(report.as_of).replace(/:00 北京时间$/, " 北京时间") : report.trade_date}</small></h2>
        <div className="home-views" role="group" aria-label="切换研究视角">
          {lenses.map(([key, label]) => (
            <button key={key} type="button" aria-pressed={key === lens} className={key === lens ? "active" : ""} onClick={() => setLens(key)}>{label}</button>
          ))}
        </div>
        <div className="home-links">
          {rows.length > 3 && <button type="button" onClick={() => setExpanded(!expanded)} aria-expanded={expanded}>
            {expanded ? "收起" : `全部 ${rows.length} 项`} <ChevronDown size={14} aria-hidden="true" />
          </button>}
          {editionId && <Link to={reportEditionLink("/dashboard/analysis#research-causal-chain", editionId)}>传导逻辑 <ArrowUpRight size={14} /></Link>}
        </div>
      </div>
      {lens === "compare" ? <div className="home-table-wrap">
        <table className="home-driver-grid" aria-label="同版驱动判断、反证与改判条件">
          <thead><tr>
            <th scope="col">驱动因素</th><th scope="col">报告判断</th>
            <th scope="col">竞争解释与反证</th><th scope="col">观察与改判条件</th>
          </tr></thead>
          <tbody>{shown.map(row => (
            <tr key={row.topic.key}>
              <th scope="row">{topicLink(row)}</th>
              <td><InlineMarkdown text={row.topic.judgment} /></td>
              <td><InlineMarkdown text={row.topic.alternatives} /></td>
              <td>
                <InlineMarkdown text={row.topic.falsification} />
                {row.topic.pending.length > 0 && <details>
                  <summary>待补证据（{row.topic.pending.length}）</summary>
                  <ul>{row.topic.pending.map((item, i) => <li key={i}><InlineMarkdown text={item} /></li>)}</ul>
                </details>}
              </td>
            </tr>
          ))}</tbody>
        </table>
      </div> : <dl>
        {shown.map(row => (
          <div key={row.topic.key}>
            <dt>{topicLink(row)}</dt>
            <dd><InlineMarkdown text={row.topic[lens]} /></dd>
          </div>
        ))}
      </dl>}
    </article>
  );
}

export function ResearchOutlook({ report, editionId }: { report: ReadingReport; editionId: string | null }) {
  const { short_term: short, long_term: long } = report.horizons;
  const scenarios = shortScenarios(report);
  const calendar = reportTopic(report, "calendar");
  const rows = [
    ["中长期背景", long.summary],
    ["关注事件", calendar?.judgment],
  ].filter((row): row is [string, string] => Boolean(row[1]));
  if (!rows.length && !short.summary && !scenarios) return null;
  return (
    <section className="home-split home-outlook" aria-label="研究情景与观点变化">
      {(short.summary || scenarios) && <article className="v338-panel" id="home-report-scenarios" tabIndex={-1}>
        <div className="home-section-head">
          <h2>{report.status === "historical" ? "当时的短线情景" : "短线情景"} <small>{report.trade_date} · {short.horizon}</small></h2>
          {editionId && <Link className="v338-text-link" to={reportEditionLink("/dashboard/analysis#research-reassessment", editionId)}>情景与改判 <ArrowRight size={13} /></Link>}
        </div>
        {scenarios?.type === "table" && <div className="home-table-wrap"><table>
          <thead><tr>{scenarios.headers.map((header, i) => <th key={i} scope="col"><InlineMarkdown text={header} /></th>)}</tr></thead>
          <tbody>{scenarios.rows.map((row, i) => <tr key={i}>
            {row.map((cell, j) => <td key={j}><InlineMarkdown text={cell} /></td>)}
          </tr>)}</tbody>
        </table></div>}
        {short.summary && <p>{report.status === "historical" &&
          <strong>报告原文（截至 {researchTime(report.as_of).replace(/:00 北京时间$/, " 北京时间")}） </strong>}
          <InlineMarkdown text={short.summary} /></p>}
      </article>}
      {rows.length > 0 && <article className="v338-panel">
        <div className="home-section-head">
          <h2>中长期与事件观察 <small>{report.status === "historical" ? "历史研究" : "研究"} · {report.trade_date}</small></h2>
        </div>
        <dl>{rows.map(([label, text]) => <div key={label}><dt>{label}</dt><dd><InlineMarkdown text={text} /></dd></div>)}</dl>
      </article>}
    </section>
  );
}
