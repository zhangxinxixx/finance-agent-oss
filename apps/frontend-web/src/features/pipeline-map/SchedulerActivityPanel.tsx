import { useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import { activityInterval, type ActivityItem, type SchedulerActivity } from "@/adapters/dailyPipeline";
import { stateLabel, tone } from "./lineage";

const kinds = { collection: "采集", processing: "处理", analysis: "分析", monitoring: "监控", other: "其他" };
const sources = { database: "任务库", dagster: "Dagster", systemd: "systemd" };
const clock = new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", month: "2-digit", day: "2-digit",
  hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
});

function when(value: string | null) {
  return value ? clock.format(new Date(value)) : "未记录";
}

function ActivityRow({ item }: { item: ActivityItem }) {
  const { status, started_at, ended_at, updated_at } = item;
  const time = ended_at ? "结束 " + when(ended_at)
    : status === "running" && started_at ? "开始 " + when(started_at)
    : updated_at ? "更新 " + when(updated_at)
    : started_at ? "开始 " + when(started_at) : "时间未记录";
  return <details className="pm-activity-row">
    <summary>
      <ChevronRight size={14} aria-hidden="true" />
      <span className="pm-outcome" data-tone={status === "unconfirmed" ? "warn" : tone(status)}>
        {status === "unconfirmed" ? "未核实" : stateLabel(status)}
      </span>
      <span>{kinds[item.kind]}</span>
      <b>{item.name}{status === "running" && item.stage && <small> · {item.stage}</small>}</b>
      <time>{time}</time>
    </summary>
    <div>
      <p>{sources[item.source]}{status !== "running" && item.stage && ` · ${item.stage}`} · <code>{item.run_id ?? item.id}</code></p>
      {item.detail && <p>{item.detail}</p>}
      <small>开始 {when(started_at)} · 更新 {when(updated_at)}{ended_at && ` · 结束 ${when(ended_at)}`}</small>
    </div>
  </details>;
}

function ActivityList({ data }: { data: SchedulerActivity }) {
  const [onlyProblems, setOnlyProblems] = useState(false);
  const running = data.items.filter(item => item.status === "running");
  const queued = data.items.filter(item => item.status === "queued");
  const uncertain = data.items.filter(item => item.status === "unconfirmed");
  const recent = data.items.filter(item => !["running", "queued", "unconfirmed"].includes(item.status));
  const partial = data.status === "partial";
  const count = (n: number) => partial ? n ? `≥${n}` : "未知" : n;
  const problems = recent.filter(item => ["bad", "warn"].includes(tone(item.status)));
  const filtered = onlyProblems && problems.length > 0;
  return <>
    <div className="pm-activity-counts">
      <b>运行中 {count(running.length)}</b>
      <span>采集中 {count(running.filter(item => item.kind === "collection").length)}</span>
      <span>加工中 {count(running.filter(item => item.kind === "processing").length)}</span>
      <span>分析中 {count(running.filter(item => item.kind === "analysis").length)}</span>
      <span>排队 {count(queued.length)}</span>
      {uncertain.length > 0 && <span className="text-[var(--warn)]">未核实 {uncertain.length}</span>}
    </div>
    <div className="pm-activity-lists" id="pm-activity-lists">
      <section aria-label="当前任务">
        {!running.length && !queued.length && <p>{partial ? "可用来源未发现运行或排队任务" : "暂无已确认运行或排队的任务"}</p>}
        {[...running, ...queued, ...uncertain].map(item => <ActivityRow key={item.id} item={item} />)}
      </section>
      <section aria-label="最近结果">
        <h3>最近结果{problems.length > 0 && <button type="button" className="text-[var(--warn)] underline underline-offset-2"
          aria-pressed={filtered} onClick={() => setOnlyProblems(!filtered)}>
          {filtered ? "查看全部" : `${problems.length} 项异常`}
        </button>}</h3>
        <div>{recent.length ? (filtered ? problems : recent).map(item => <ActivityRow key={item.id} item={item} />) : <p>暂无结束记录</p>}</div>
      </section>
    </div>
  </>;
}

export function SchedulerActivityPanel({ data, error }: { data?: SchedulerActivity; error: Error | null }) {
  const [expanded, setExpanded] = useState(true);
  const available = !error && data && data.status !== "unavailable";
  const missing = data?.sources.filter(source => source.status === "unavailable");
  return <section className="pm-activity" aria-label="实时任务" data-expanded={expanded}>
    <h2>实时任务</h2>
    <small>
      北京时间 {data && <>{error && "上次"}核对 {when(data.checked_at)} · </>}每 {activityInterval / 1000} 秒刷新
    </small>
    {available && <button type="button" aria-expanded={expanded} aria-controls="pm-activity-lists" onClick={() => setExpanded(!expanded)}>
      {expanded ? "收起" : "展开"}<ChevronDown size={14} aria-hidden="true" />
    </button>}
    {error ? <p role="status" className="pm-warning">实时任务读取失败，当前状态未知。{error.message}</p>
      : !data ? <p role="status">正在核对实时任务…</p>
      : data.status !== "ok" && <p role="status" className="pm-warning">
        {available ? "部分来源不可用，仅显示已核实的数量下限" : "实时来源不可用，当前状态未知"}
        {missing?.map(row => <span key={row.source}> · {sources[row.source]}{row.reason && `（${row.reason}）`}</span>)}
      </p>}
    {available && <ActivityList data={data} />}
  </section>;
}
