import type { ReactNode } from "react";
import { MarkdownViewer } from "@/components/reports/MarkdownViewer";
import type { GoldWorkspace } from "@/types/gold-workspace";

export type ReadingReport = GoldWorkspace["research"];

export function reportTopic(report: ReadingReport | undefined | null, key: string) {
  return report?.topics.find(item => item.key === key && item.status !== "unavailable");
}

export interface ResearchKpiItem {
  label: string;
  value: ReactNode;
  note: string;
  tone?: "gold" | "support" | "pressure" | "blue" | "neutral";
}

function splitLongGateText(text: string): { lead: string; rest: string } | null {
  const trimmed = text.trim();
  if (trimmed.length <= 165) return null;
  // Split cleanly after the first sentence boundary so zero text is duplicated
  const match = /[。！？\n]|(?:\.\s+)/.exec(trimmed.slice(24));
  if (match && match.index !== undefined) {
    const cut = 24 + match.index + match[0].length;
    const lead = trimmed.slice(0, cut).trim();
    const rest = trimmed.slice(cut).trim();
    if (lead.length >= 16 && rest.length >= 24) {
      return { lead, rest };
    }
  }
  return { lead: trimmed.slice(0, 120).trim(), rest: trimmed.slice(120).trim() };
}

export function ResearchTake({
  title,
  text,
  next,
  bias,
  kpis,
  controls,
}: {
  title: string;
  text: string;
  next?: string | null;
  bias?: string | null;
  kpis?: ResearchKpiItem[];
  controls?: ReactNode;
}) {
  const hasKpis = Boolean(kpis && kpis.length > 0);
  const splitGate = next ? splitLongGateText(next) : null;

  if (hasKpis && kpis) {
    const cols = kpis.length <= 4 ? 2 : 3;
    return (
      <section
        className={`analysis-take v338-verdict-spotlight${next ? "" : " without-next"}`}
        data-bias={bias}
      >
        <div className="v338-verdict-main">
          <div className="v338-verdict-head">
            <h2 className="reading-eyebrow">{title}</h2>
            {controls ? <div className="v338-verdict-controls">{controls}</div> : null}
          </div>
          <div className="v338-verdict-body">
            <MarkdownViewer content={text} readingMode="full" />
          </div>
          {next ? (
            <aside className="v338-verdict-gate-box">
              <span className="v338-verdict-gate-tag">改判与验证</span>
              <div className="v338-verdict-gate-content">
                {splitGate ? (
                  <>
                    <p>{splitGate.lead}</p>
                    <details className="v338-take-gate-more">
                      <summary>展开其余验证条件</summary>
                      <p>{splitGate.rest}</p>
                    </details>
                  </>
                ) : (
                  <p>{next}</p>
                )}
              </div>
            </aside>
          ) : null}
        </div>
        <div
          className="v338-verdict-kpis"
          style={{ ["--kpi-cols" as string]: String(cols) }}
          aria-label={`${title}核心读数`}
        >
          {kpis.map(item => (
            <article key={item.label} className="v338-verdict-kpi-cell">
              <span>{item.label}</span>
              <strong className={`v338-num${item.tone ? ` is-${item.tone}` : ""}`}>
                {item.value ?? "—"}
              </strong>
              <small className="v338-num">{item.note}</small>
            </article>
          ))}
        </div>
      </section>
    );
  }

  return (
    <section className={`analysis-take${next ? "" : " without-next"}`} data-bias={bias}>
      <div>
        <div className="v338-verdict-head">
          <h2 className="reading-eyebrow">{title}</h2>
          {controls ? <div className="v338-verdict-controls">{controls}</div> : null}
        </div>
        <MarkdownViewer content={text} readingMode="full" />
      </div>
      {next && (
        <aside>
          <h3>关键验证 / 改判边界</h3>
          {splitGate ? (
            <>
              <p>{splitGate.lead}</p>
              <details className="v338-take-gate-more">
                <summary>展开其余验证条件</summary>
                <p>{splitGate.rest}</p>
              </details>
            </>
          ) : (
            <p>{next}</p>
          )}
        </aside>
      )}
    </section>
  );
}

export function ResearchMetrics({ label, items }: {
  label: string; items: { label: string; value: ReactNode; note: ReactNode; tone?: "gold" | "up" | "down" | "warn" | "neutral"; stale?: boolean }[];
}) {
  return <div className="analysis-metrics" aria-label={label}>{items.map(item =>
    <article key={item.label} data-tone={item.tone} data-stale={item.stale || undefined}><h3>{item.label}</h3><strong>{item.value ?? "—"}</strong><small>{item.note}</small></article>
  )}</div>;
}

export function ResearchRows({ rows }: { rows: [string, string | null | undefined][] }) {
  return <dl className="analysis-rows">{rows.filter(([, value]) => value).map(([label, value]) =>
    <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>;
}

export function ReadingHeading({ section, title, note }: { section: string; title: string; note?: string }) {
  return <header className="reading-section-head"><span>{section}</span><h2>{title}</h2>{note && <small>{note}</small>}</header>;
}
