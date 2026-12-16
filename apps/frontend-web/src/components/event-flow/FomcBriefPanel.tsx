import { FACard } from "@/components/shared/FACard";
import { ResearchDetails } from "@/components/shared/ResearchDetails";
import type { FomcBrief } from "@/adapters/goldFlash";

const beijing = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false,
});
const stamp = (s: string) => beijing.format(new Date(s));
const number = (n: number) => n.toLocaleString("zh-CN", { maximumFractionDigits: 4 });
const phases: Record<string, string> = { premeeting: "会前预案", statement: "决议声明", press_conference: "记者会跟踪" };
const sourceLabels: Record<string, string> = {
  statement: "决议声明", projections: "本次点阵图", press_conference: "记者会文字稿", prior_projections: "上次点阵图",
};

export function FomcBriefPanel({ brief: b }: { brief: FomcBrief }) {
  const p = b.pricing;
  const priced = p.bins.filter(bin => bin.probability > 0);
  return <section id="fomc-brief" aria-label="美联储利率决议专题" className="mb-4">
    <FACard className="event-flow-reading-card" title={`美联储利率决议 · ${phases[b.phase] ?? "会议专题"}`}
      action={<span className="event-flow-meta">本版截止 <span className="event-flow-num">{stamp(b.as_of)}</span> 北京时间</span>}>
      <div className="event-flow-reading">
        <p className="event-flow-meta">北京时间 <span className="event-flow-num">{stamp(b.decision_at)}</span> 公布决议 · <span className="event-flow-num">{stamp(b.press_at)}</span> 记者会
          {" · "}<a className="underline" href={b.calendar_url} target="_blank" rel="noreferrer">美联储日历</a></p>
        <p className="event-flow-lead">{b.headline}</p>
        {p.status !== "unavailable" && <>
          <p className="event-flow-meta">
            {p.status === "stale" ? <span className="event-flow-stale">历史定价（已过期）</span> : "会前定价"}
            {" · CME FedWatch "}
            {p.source_as_of && <><span className="event-flow-num">{stamp(p.source_as_of)}</span> 北京时间</>}
          </p>
          {priced.length > 0 && <p className="event-flow-figures">
            {priced.map(bin => <span key={bin.target_low} className="event-flow-num">{number(bin.target_low)}%–{number(bin.target_high)}%：{number(bin.probability * 100)}%</span>)}
          </p>}
        </>}
        {b.assessment.map(text => <p key={text} className="event-flow-body">{text}</p>)}
        <ResearchDetails label={`查看 ${b.scenarios.length} 种黄金情景与核验条件`}>
          <div className="event-flow-scenarios">{b.scenarios.map(s => <section key={s.label}>
            <p className="event-flow-lead">{s.label}</p>
            <p className="event-flow-body">{s.condition} {s.gold_channel}</p>
            <p className="event-flow-muted">核验 · {s.check}</p>
          </section>)}</div>
        </ResearchDetails>
        <ResearchDetails label="数据、官方原文与会议跟踪">
          <table>
            <thead><tr><th>会前及同期数据</th><th>读数</th><th>观测日或收盘时刻</th></tr></thead>
            <tbody>{b.market.observations.map(row => <tr key={row.key}>
              <td>{row.source_url ? <a className="underline" href={row.source_url} rel="noreferrer" target="_blank">{row.label}</a> : row.label}</td>
              <td>{number(row.value)} {row.unit}</td>
              <td className="event-flow-meta">{row.observed_at.includes("T") ? `${stamp(row.observed_at)} 北京时间` : row.observed_at}</td>
            </tr>)}</tbody>
          </table>
          {b.market.warnings.map(note => <p key={note} className="event-flow-note">{note}</p>)}
          {b.market.windows.map(w => <p key={w.label} className="event-flow-body">{w.label} · {w.change_pct != null
            ? <>XAUUSD <span className="event-flow-num">{number(w.change_pct)}%</span></>
            : w.status === "pending" ? "等待完整行情窗口" : "完整行情缺失"}</p>)}
          {Object.entries(b.official).map(([key, item]) => <p key={key} className="event-flow-body">
            {item.url ? <a href={item.url} target="_blank" rel="noreferrer" className="underline">{sourceLabels[key] ?? key}</a> : sourceLabels[key] ?? key}
            {" · "}{item.summary || (item.status === "scheduled" ? "尚未到发布时间" : "尚未取得官方材料")}
            {item.quote && <span className="event-flow-muted block">{item.quote}</span>}
          </p>)}
          {b.latest_fedwatch_attempt?.reason && <p className="event-flow-muted">最近一次定价采集 · {b.latest_fedwatch_attempt.reason === "source_time_in_future" ? "源时间晚于采集时刻，未纳入定价" : b.latest_fedwatch_attempt.reason}</p>}
          {b.watch_points.map(text => <p key={text} className="event-flow-body">{text}</p>)}
        </ResearchDetails>
      </div>
    </FACard>
  </section>;
}
