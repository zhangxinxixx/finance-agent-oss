import { useContext } from "react";
import { Link } from "react-router-dom";
import { QueryClientContext } from "@tanstack/react-query";
import { ResearchDetails } from "@/components/shared/ResearchDetails";
import { useGoldWorkspace } from "@/hooks/useGoldWorkspace";
import type { GoldResearchTopic, GoldWorkspace } from "@/types/gold-workspace";
import { researchTime } from "./goldPresentation";
import { reportTopic } from "./ResearchReadingLayout";

const DEFAULT_NOTE = "研究按报告截止时间阅读，其他读数以各自时点为准。";

function TopicCard({ topic }: { topic: GoldResearchTopic }) {
  const rows: [string, string][] = [
    ["传导机制", topic.transmission],
    ["价格响应", topic.response],
    ["竞争解释", topic.alternatives],
    ["改判条件", topic.falsification],
    ["待补证据", topic.pending.filter(Boolean).join("；")],
  ].filter((entry): entry is [string, string] => Boolean(entry[1]));
  return (
    <article className="v338-topic-brief-card">
      <div className="v338-topic-brief-card-head">
        <h4>{topic.label}</h4>
        <span className="v338-num">{researchTime(topic.as_of)}</span>
      </div>
      {topic.judgment ? <p className="v338-topic-brief-judgment">{topic.judgment}</p> : null}
      {topic.facts ? (
        <p className="v338-topic-brief-facts">
          <strong>已核数据：</strong>
          {topic.facts}
        </p>
      ) : null}
      {rows.length ? (
        <div className="v338-topic-brief-more">
          <ResearchDetails label="传导、价格响应、竞争解释与改判">
            <dl className="grid gap-2 text-[12.5px] leading-relaxed">
              {rows.map(([label, value]) => (
                <div key={label}>
                  <dt className="text-[var(--ink-muted)] font-medium">{label}</dt>
                  <dd className="text-[var(--ink-1)]">{value}</dd>
                </div>
              ))}
            </dl>
          </ResearchDetails>
        </div>
      ) : null}
    </article>
  );
}

/** Shows a report topic's stored judgment and facts as a compact collapsible strip. It does not score or fill missing observations. */
export function TopicBrief({ report, topicKeys, note = DEFAULT_NOTE }: {
  report?: GoldWorkspace["research"] | null;
  topicKeys: readonly string[];
  note?: string | null;
}) {
  const topics = topicKeys.flatMap(key => {
    const topic = reportTopic(report, key);
    return topic ? [topic] : [];
  });
  if (!topics.length) return null;
  const lead = topics.find(t => t.judgment?.trim()) ?? topics[0];
  const historical = report?.status === "historical";
  const title = report?.output_mode === "candidate"
    ? (historical ? "历史候选稿 · 未发布" : "候选稿 · 未发布")
    : historical ? "历史研究" : "本版研究判断";
  return (
    <section className="v338-topic-brief-section" aria-label={title}>
      <details className="v338-topic-brief-fold">
        <summary className="v338-topic-brief-summary">
          <span className="v338-topic-brief-kicker">{title}</span>
          <span className="v338-topic-brief-tags">
            {topics.map(topic => (
              <span key={topic.key} className="v338-topic-brief-tag">{topic.label}</span>
            ))}
          </span>
          {lead.judgment && <span className="v338-topic-brief-preview">{lead.judgment}</span>}
          {lead.as_of && <span className="v338-topic-brief-time v338-num">{researchTime(lead.as_of)}</span>}
          <span className="v338-topic-brief-toggle">展开判断</span>
        </summary>
        <div className="v338-topic-brief-body">
          {(note || report?.report_id) && <p className="v338-topic-brief-note">
            {note} {report?.report_id && <Link className="v338-text-link" to={`/reports/${encodeURIComponent(report.report_id)}`}>查看报告原文 →</Link>}
          </p>}
          <div className="v338-topic-brief-grid" data-count={topics.length}>
            {topics.map(topic => <TopicCard key={topic.key} topic={topic} />)}
          </div>
        </div>
      </details>
    </section>
  );
}

/** Current workspace only. A selected report must pass its own research into TopicBrief. */
export function WorkspaceTopicBrief({ topicKeys, note, enabled = true }: {
  topicKeys: readonly string[];
  note?: string | null;
  enabled?: boolean;
}) {
  const client = useContext(QueryClientContext);
  if (!client || topicKeys.length === 0) return null;
  return <BoundWorkspaceTopicBrief topicKeys={topicKeys} note={note} enabled={enabled} />;
}

function BoundWorkspaceTopicBrief({ topicKeys, note, enabled }: {
  topicKeys: readonly string[];
  note?: string | null;
  enabled: boolean;
}) {
  const workspace = useGoldWorkspace(enabled, { includeOptions: false, includeTopics: true, includeCommentary: false });
  if (!topicKeys.length) return null;
  const report = workspace.data?.research;
  if (!report || report.status === "unavailable") {
    return workspace.loading ? <p className="fa-muted-text text-[12px]" role="status">正在读取本版研究判断…</p> : null;
  }
  return <TopicBrief report={report} topicKeys={topicKeys} note={note} />;
}
