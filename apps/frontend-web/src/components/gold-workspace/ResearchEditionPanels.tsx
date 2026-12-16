import { useState } from "react";
import { Link } from "react-router-dom";
import { MarkdownViewer } from "@/components/reports/MarkdownViewer";
import { getReportListStatus } from "@/components/reports/reportListMeta";
import { ResearchDetails } from "@/components/shared/ResearchDetails";
import { useReports } from "@/hooks/useReports";
import type { GoldResearchTopic, GoldWorkspace } from "@/types/gold-workspace";
import type { ResearchWorkbench } from "@/types/research-workbench";
import { availableBy } from "@/adapters/editionEvidence";
import type { PriorZoneReview } from "@/adapters/editionEvidence";
import { useResearchWorkbenchFulltext } from "@/hooks/useResearchWorkbenchFulltext";
import { fulltextSelection } from "@/components/research-workbench/ResearchFulltext";
import { researchTime } from "./goldPresentation";
import { EditionEvidenceRead, type EditionSelection } from "./EditionEvidenceRead";
import { reportTopic, ResearchRows } from "./ResearchReadingLayout";
import { EditionComparisonHistory } from "./EditionComparisonHistory";
import { ArchivedForecastReview } from "./ArchivedForecastReview";
import "@/styles/edition-evidence.css";

type Report = GoldWorkspace["research"];

function readableTopics(report: Report, keys: string[]) {
  return keys.flatMap(key => report.topics.filter(topic => topic.key === key && topic.status !== "unavailable"));
}

function TopicFacts({ topic }: { topic: GoldResearchTopic }) {
  if (topic.basis === "report_excerpt") return <>{topic.sections.map((section, i) => <div key={i}>
    <h4>{section.title}</h4><MarkdownViewer content={section.content} readingMode="full" /></div>)}</>;
  const rows = [["核心事实", topic.facts], ["传导机制", topic.transmission], ["价格响应", topic.response],
    ["竞争解释", topic.alternatives], ["改判条件", topic.falsification]];
  return <dl className="analysis-rows">{rows.filter(([, value]) => value).map(([label, value]) => <div key={label}>
    <dt>{label}</dt><dd>{value}</dd></div>)}</dl>;
}

export function ResearchTopicEvidence({ report, topicKey, compact = false }: { report: Report; topicKey: string; compact?: boolean }) {
  const [topic] = readableTopics(report, [topicKey]);
  return topic ? <article className="analysis-panel">
    <header><h3>{topic.label}</h3><small>{researchTime(topic.as_of)}</small></header>
    {topic.judgment && <p className="analysis-lead">{topic.judgment}</p>}
    {compact ? <ResearchDetails label="查看这项判断的事实、传导与反证"><TopicFacts topic={topic} /></ResearchDetails> : <TopicFacts topic={topic} />}
  </article> : null;
}

export function ResearchDrivers({ report, selectedKey, onSelect, onOpen }: {
  report: Report; selectedKey: string | null; onSelect: (key: string) => void; onOpen: (key: string) => void;
}) {
  const drivers = report.topics.filter(t => ["macro", "funds"].includes(t.group) && t.status !== "unavailable");
  const selected = drivers.find(t => t.key === selectedKey);
  const topic = (key: string) => reportTopic(report, key);
  const steps = [
    ["新增事实", "价格与区间", topic("market_evolution")?.facts], ["传导机制", "政策与机会成本", topic("real_rates")?.transmission],
    ["价格接受", "债汇与黄金响应", topic("gold_response")?.judgment], ["竞争解释", "资金与风险", topic("gold_response")?.alternatives],
  ];
  return <section className="analysis-view" id="research-causal-chain">
    <ol className="reading-chain" aria-label="从新增事实到竞争解释">{steps.map(([label,title,body]) => <li key={label}>
      <small className="reading-eyebrow">{label}</small><strong>{title}</strong><p>{body || "本版未提供"}</p></li>)}</ol>
    <section className="analysis-panel"><header><h3>影响黄金的因素与验证条件</h3><small>{drivers.length} 项</small></header>
      <div className="reading-driver-grid">{drivers.map((t,i) => <article key={t.key} className="reading-driver" data-active={selected?.key === t.key || undefined}>
        <header><div><small className="reading-eyebrow">{String(i+1).padStart(2,"0")} · {t.group === "macro" ? "宏观传导" : "资金与结构"}</small><h3>{t.label}</h3></div>
          <button type="button" className="gold-text-button" onClick={() => onOpen(t.key)}>专业证据 →</button></header>
        <div className="reading-driver-cols"><ResearchRows rows={[["核心事实", t.facts || t.sections[0]?.content], ["传导机制", t.transmission]]} />
          <ResearchRows rows={[["反证 / 竞争解释", t.alternatives], ["下一验证", t.falsification || t.pending.join("；")]]} /></div>
        <button type="button" className="gold-text-button" aria-expanded={selected?.key === t.key} onClick={() => onSelect(selected?.key === t.key ? "" : t.key)}>本版判断与价格验证</button>
        {selected?.key === t.key && <ResearchRows rows={[["本版判断",t.judgment],["价格验证",t.response]]} />}
      </article>)}</div>
      {!drivers.length && <p>本版没有可读取的驱动档案。</p>}</section>
    <div className="analysis-grid"><article className="analysis-panel"><h3>驱动变化记录 · 保留原时点与前值</h3>
      <ResearchRows rows={[["本版新增",topic("market_evolution")?.facts],["较前变化",topic("continuity")?.judgment],["复核条件",topic("continuity")?.falsification]]}/></article>
      <article className="analysis-panel"><h3>待补齐的裁决输入</h3><ResearchRows rows={drivers.filter(t => t.pending.length).map(t => [t.label,t.pending.join("；")])}/></article></div>
  </section>;
}

function SavedZoneTests({ reviews }: { reviews: PriorZoneReview[] }) {
  if (!reviews.length) return <p className="analysis-caption">本版没有可追溯至前序快照的价位测试记录。</p>;
  return <section className="analysis-panel"><h3>上期现货区间的后续收盘记录</h3>
    {reviews.map((zone, i) => <article key={i}>
      <h4>{zone.ticker} · {zone.lower}–{zone.upper} USD/oz · {zone.timeframe}</h4>
      <p>原区间截止 {researchTime(zone.start)} · 观测至 {researchTime(zone.end)}</p>
      <table className="analysis-table"><thead><tr><th>观察时间</th><th>实际收盘</th><th>已记录的区间反应</th></tr></thead>
        <tbody>{zone.events.map((event, i) => <tr key={i}><td>{researchTime(event.time)}</td><td>{event.close}</td><td>{event.label}</td></tr>)}</tbody>
      </table>
    </article>)}
    <small>前序快照 {reviews[0].previousSnapshot}</small>
  </section>;
}

function WorkbenchReviewText({ read }: { read: ResearchWorkbench }) {
  const selection = fulltextSelection(read);
  const body = useResearchWorkbenchFulltext(selection);
  if (!selection) return <p className="analysis-caption">所选工作台版本未提供可核验的复盘正文。</p>;
  if (body.closed || body.error) return <p role="alert">所选版本的复盘正文读取失败。 <button type="button" className="gold-text-button" onClick={body.refetch}>重新读取</button></p>;
  if (body.loading) return <p role="status">正在读取所选版本正文…</p>;
  return body.data?.status === "available" && body.data.markdown
    ? <ArchivedForecastReview markdown={body.data.markdown} />
    : <p className="analysis-caption">所选研究尚未保存可读正文。</p>;
}

export function ResearchReview({ report, read }: { report?: Report; read: ResearchWorkbench | null }) {
  const continuity = reportTopic(report, "continuity");
  const checks = report ? readableTopics(report, ["gold_response", "levels", "scenarios", "state"])
    .filter(t => t.falsification || t.pending.length).map(t => ({
      id: t.key, title: t.label, condition: t.falsification || t.pending.join("；"), evidence: t.response,
      window: report.horizons.short_term.horizon, pending: t.falsification ? t.pending : [],
    })) : (read?.sections.focus_summaries ?? []).filter(row => row.next_verification).map(row => ({
      id: row.id, title: row.label, condition: row.next_verification, evidence: row.price_response, window: row.window, pending: [] as string[],
    }));
  return <section className="analysis-view" id="research-review">
    <h2>上期判断复盘</h2>
    {report ? <>
      <ArchivedForecastReview markdown={report.narrative} />
      {continuity && <article className="analysis-panel"><h3>本版对前序的核验</h3>
        <ResearchRows rows={[["前序资料", continuity.facts], ["本期核验", continuity.response], ["研究判断", continuity.judgment]]} />
      </article>}
      <EditionEvidenceRead report={report}>{e => <><SavedZoneTests reviews={e.priorZoneReviews} />
        <EditionComparisonHistory prior={e.prior} /></>}</EditionEvidenceRead>
      {report.report_id && <Link to={`/reports/${encodeURIComponent(report.report_id)}`}>查看本版完整报告 →</Link>}
    </> : read?.mode === "frozen_research" ? <WorkbenchReviewText read={read} /> :
      <p className="analysis-caption">请从归档研究查看原预测与后续核验记录。</p>}
    <h2>留待后续核验的条件</h2>
    <div className="analysis-grid reading-review">{checks.map(check => <article key={check.id} className="analysis-panel">
      <header><h3>{check.title}</h3><small>{researchTime(report?.as_of ?? read?.identity?.as_of)}</small></header>
      <blockquote><strong>原文条件</strong><p>{check.condition}</p></blockquote>
      <ResearchRows rows={[["观察期限",check.window],["当时证据",check.evidence],["待补证据",check.pending.join("；")]]} />
    </article>)}</div>
    {!checks.length && <p className="analysis-caption">本版未列出后续核验条件。</p>}
  </section>;
}

function EditionColumn({ edition, title }: { edition: EditionSelection; title: string }) {
  return <article className="edition-chart-card"><header><h3>{title}</h3><span>{researchTime(edition.as_of)}</span></header>
    <EditionEvidenceRead report={edition}>{evidence => <>
      <MarkdownViewer content={evidence.excerpts[0]?.paragraph || evidence.coordinatorSummary || "本版未保存可引用的综合摘要。"} readingMode="full" />
      <dl className="edition-source-list">{["REAL10Y", "DXY", "XAUUSD_DAILY"].map(key => {
        const m = evidence.metrics.find(row => row.key === key);
        return m && <div key={key}><dt>{m.label}</dt><dd>{m.value === null ? "未提供" : `${m.value.toLocaleString("zh-CN", { maximumFractionDigits: 5 })} ${m.unit === "index" ? "点" : m.unit}`} <small>{m.endDate}</small></dd></div>;
      })}
      {evidence.holdings && <div><dt>GLD 持金</dt><dd>{evidence.holdings.value} 吨 <small>{evidence.holdings.endDate}</small></dd></div>}</dl>
    </>}</EditionEvidenceRead>
  </article>;
}

export function ReportArchiveList({ report }: { report?: Report }) {
  const [selected, setSelected] = useState("");
  const index = useReports({ includeDates: false });
  const items = index.indexItems.filter(item => item.type === "gold_macro_daily" && item.report_id && item.available);
  const earlier = items.filter(item => item.report_id !== report?.report_id && item.run_id && item.snapshot_id
    && availableBy(item.research_identity?.data_as_of, item.generated_at) && availableBy(item.generated_at, report?.as_of, false));
  const chosen = earlier.find(item => item.report_id === selected);
  const [opened,setOpened] = useState<string[]>([]);
  return <section className="analysis-view">
    {items.length > 0 && <div className="analysis-grid reading-archive">{items.map((item, i) => {
      const expanded = i < 2 || opened.includes(item.report_id!);
      return <article key={item.report_id} className="analysis-panel"><header><small className="reading-eyebrow">{researchTime(item.generated_at ?? item.trade_date)}</small>
        <span className="analysis-status">{getReportListStatus(item).label}</span></header>
        <h3>{item.title || item.trade_date + " 黄金宏观日报"}</h3><Link to={`/reports/${encodeURIComponent(item.report_id!)}`}>归档原文 ↗</Link>
        {expanded ? <EditionEvidenceRead report={{ ...item, report_id:item.report_id!, snapshot_id:item.snapshot_id ?? null, as_of:item.research_identity?.data_as_of ?? null }}>{e => <>
          <MarkdownViewer content={e.excerpts[0]?.paragraph || e.coordinatorSummary || "本版没有可引用的摘要。"} readingMode="full" />
          <ResearchRows rows={e.excerpts.slice(1,4).map(s => [s.title,s.paragraph.replace(/\*\*/g,"")])} />
        </>}</EditionEvidenceRead> : <button type="button" className="gold-text-button" onClick={() => setOpened(ids => [...ids,item.report_id!])}>展开当期判断与依据</button>}
      </article>;
    })}</div>}
    {report && earlier.length > 0 && <div className="edition-compare">
      <header><h3>研究版本对读</h3><label className="analysis-date">对照版本 <select value={chosen?.report_id ?? ""} onChange={e => setSelected(e.target.value)}>
        <option value="">选择较早的报告</option>
        {earlier.map(item => <option key={item.report_id} value={item.report_id!}>{researchTime(item.research_identity?.data_as_of)} · {item.run_id?.slice(0, 8)}</option>)}
      </select></label></header>
      {chosen && <><p className="analysis-caption">两列各用本版冻结输入。此处人工选择的报告与模型当时纳入的前序资料分别记录。</p>
        <div className="analysis-grid"><EditionColumn title="所选早版" edition={{ ...chosen, report_id: chosen.report_id!, snapshot_id: chosen.snapshot_id!, as_of: chosen.research_identity!.data_as_of }} />
          <EditionColumn title="正在阅读的报告" edition={report} /></div></>}
    </div>}
    {index.indexError && <p role="alert">报告目录读取失败。<button type="button" className="gold-text-button" onClick={index.refetch}>重新读取目录</button></p>}
    {!items.length && !index.indexError && <p role="status">{index.indexLoading ? "正在读取归档目录…" : "当前目录内没有可读的黄金宏观日报。"}</p>}
  </section>;
}
