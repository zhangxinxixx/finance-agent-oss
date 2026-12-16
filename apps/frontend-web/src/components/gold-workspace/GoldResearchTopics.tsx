import { ResearchDetails } from "@/components/shared/ResearchDetails";
import { researchTime } from "./goldPresentation";
import { MarkdownViewer } from "@/components/reports/MarkdownViewer";
import { FAStatusPill } from "@/components/shared/FAStatusPill";
import type { GoldFact, GoldResearchTopic, GoldTopicGroup, GoldWorkspace } from "@/types/gold-workspace";
import { factChange, factStatus, goldNumber } from "./GoldEvidenceMatrix";

const GROUPS: Array<{ key: GoldTopicGroup; label: string; description: string }> = [
  { key: "changes", label: "更新与主线", description: "新增事实是否改变前序日报、周报的判断" },
  { key: "macro", label: "政策与利率", description: "就业、通胀 → Fed路径 → 名义／实际利率 → 美元 → 黄金" },
  { key: "funds", label: "能源与资金", description: "能源成本、避险、配置需求、杠杆仓位与融资环境" },
  { key: "price", label: "价格与策略", description: "黄金承接、关键位、三条路径与4H／1H／15m执行条件" },
  { key: "risk", label: "事件与风险", description: "事件不同结果的传导、改判开关与无法确认的结论" },
];
const FACT_KEYS: Record<string, string[]> = {
  curve_policy: ["US02Y", "US10Y", "US30Y"], treasury_turn: ["US10Y", "US30Y"],
  real_rates: ["REAL10Y", "T10YIE"], dollar: ["DXY"], oil: ["WTI_SPOT", "BRENT_SPOT"],
  flows: ["GLD_HOLDINGS", "COT_GOLD_NET"], liquidity: ["SOFR", "TGA", "RESERVES"], credit: ["HY_OAS"],
};
const FIELD_LABELS = [
  ["facts", "关键依据"], ["transmission", "如何传导到黄金"],
  ["response", "价格是否接受这一解释"], ["alternatives", "竞争解释与反证"],
  ["falsification", "观察、改判与失效条件"],
] as const;
const unit = (value: string) => ({ "%": "%", percent: "%", percentage_points: "%", index: "点", tonnes: "吨", contracts: "手", "USD/bbl": "美元/桶", B: "十亿美元" }[value] ?? value);

export function GoldTopicMetrics({ facts, reviewOnly }: { facts: GoldFact[]; reviewOnly: boolean }) {
  if (!facts.length) return null;
  return <div className="gold-topic-metrics" aria-label="该主题最近采集观测">
    <p className="gold-topic-metrics__head fa-label">相关观测</p>
    <div className="gold-topic-metrics__grid">
      {facts.map(fact => <div className="gold-topic-metric" key={fact.key}>
        <div className="gold-topic-metric__top">
          <span className="gold-topic-metric__label">{fact.label}</span>
          <span className="gold-topic-metric__status">{reviewOnly ? "等待核验" : factStatus[fact.status]}</span>
        </div>
        <strong className="gold-topic-metric__value fa-num">
          {goldNumber(fact.value)}
          <small>{unit(fact.unit)}</small>
        </strong>
        <div className="gold-topic-metric__foot">
          <span className="gold-topic-metric__change">{factChange(fact)}</span>
          <span className="gold-topic-metric__time">{researchTime(fact.observed_at)}</span>
        </div>
      </div>)}
    </div>
  </div>;
}

function TopicCard({ topic, factors, reviewOnly }: { topic: GoldResearchTopic; factors: GoldFact[]; reviewOnly: boolean }) {
  const observations = factors.filter(fact => FACT_KEYS[topic.key]?.includes(fact.key));
  const hasGuardrails = Boolean(topic.falsification || topic.pending.length);
  return <article className="research-topic-reading" aria-label={topic.label} data-gold-topic={topic.key}>
    <header className="gold-section-header"><h2 className="fa-section-title">{topic.label}</h2>
      <FAStatusPill tone={topic.status === "unavailable" || topic.pending.length ? "warn" : "dim"} dot={false}>{topic.status === "unavailable" ? "独立分析暂缺" : reviewOnly ? "历史参考 · 待核验" : "已存研究"}</FAStatusPill></header>
    <GoldTopicMetrics facts={observations} reviewOnly={reviewOnly} />
    {topic.judgment ? <div className="research-topic-judgment"><MarkdownViewer content={topic.judgment} readingMode="full" /></div> : null}
    {hasGuardrails ? <div className={`research-topic-guardrails${topic.falsification && topic.pending.length ? " is-split" : ""}`}>
      {topic.falsification ? <div className="research-topic-condition"><h3>改判与失效条件</h3><MarkdownViewer content={topic.falsification} readingMode="full" /></div> : null}
      {topic.pending.length ? <div className="research-topic-pending"><h3>待核验</h3><ul>{topic.pending.map((point, index) => <li key={index}>{point}</li>)}</ul></div> : null}
    </div> : null}
    <ResearchDetails label="阅读研究摘录：依据、传导与反证">
      {topic.basis === "report_excerpt" ? topic.sections.map((section, index) => <section key={index}><h3>{section.title}</h3><MarkdownViewer content={section.content} readingMode="full" /></section>)
        : <dl className="research-topic-excerpt">{FIELD_LABELS.slice(0, 4).map(([key, label]) => <div key={key}><dt>{label}</dt><dd><MarkdownViewer content={topic[key]} readingMode="full" /></dd></div>)}</dl>}
    </ResearchDetails>
  </article>;
}

export function GoldResearchTopics({ data, reviewOnly, groups, initialGroup = "changes", selectedTopic, onSelectTopic, showObservations = true }: {
  data: GoldWorkspace; reviewOnly: boolean; groups?: GoldTopicGroup[]; initialGroup?: GoldTopicGroup;
  showObservations?: boolean; selectedTopic?: string | null; onSelectTopic: (key: string) => void;
}) {
  const choices = groups ? GROUPS.filter(group => groups.includes(group.key)) : GROUPS;
  const topics = data.research.topics.filter(topic => choices.some(group => group.key === topic.group));
  const current = selectedTopic ? topics.find(topic => topic.key === selectedTopic)
    : topics.find(topic => topic.group === initialGroup && topic.status !== "unavailable") ?? topics.find(topic => topic.status !== "unavailable") ?? topics[0];
  return <section className="research-topic-workspace" aria-label="研究主题阅读">
    <nav className="research-topic-index" aria-label="研究主题">{choices.map(group => <div key={group.key}>
      {choices.length > 1 ? <h2>{group.label}</h2> : null}
      {topics.filter(topic => topic.group === group.key).map(topic => <button key={topic.key} type="button" data-gold-group={group.key}
        aria-current={current?.key === topic.key ? 'page' : undefined} onClick={() => onSelectTopic(topic.key)}>
        <span>{topic.label}</span>{topic.status === 'unavailable' ? <small>暂缺</small> : topic.pending.length ? <small>{topic.pending.length} 项待核</small> : null}</button>)}
    </div>)}</nav>
    <div className="research-topic-content"><p className="research-topic-asof">研究截止 {researchTime(data.research.as_of)} · {data.research.status === 'historical' ? '历史研究' : '候选研究'} · 非执行许可</p>
      {current ? <TopicCard topic={current} factors={showObservations ? data.factors : []} reviewOnly={reviewOnly} /> : <p role="status">{selectedTopic ? '所选主题尚未提供，请选择其他主题。' : '这一组尚未保存独立研究，完整报告仍可查阅。'}</p>}
    </div>
  </section>;
}
