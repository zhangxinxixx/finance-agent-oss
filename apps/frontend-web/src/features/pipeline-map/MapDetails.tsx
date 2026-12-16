import { useState } from "react";
import { Link } from "react-router-dom";
import { ArrowUpRight, ChevronRight } from "lucide-react";
import type { Call, PipelineDay, Run } from "@/adapters/dailyPipeline";
import { chains, dormant, type Chain } from "./catalog";
import { callNode, clockNode, instructionFor, nodeIndex, roleFor, scheduleNode, scheduleName, displaySlots, stamp, stateLabel, taskNode, tone, type Evidence } from "./lineage";

type PickNode = (id: string) => void;

function Outcome({ value }: { value: string }) {
  return <span className="pm-outcome" data-tone={tone(value)}>{stateLabel(value)}</span>;
}
function Jump({ node, onPick }: { node: Chain; onPick: PickNode }) {
  return <button type="button" className="pm-jump" onClick={() => onPick(node.id)}>{node.title}<ChevronRight size={13} /></button>;
}
function Runs({ title, rows }: { title: string; rows: (Run & { note: string })[] }) {
  if (!rows.length) return null;
  return <details className="pm-disclosure">
    <summary>{title} · {rows.length}</summary>
    {rows.map(row => <div key={row.run_id} className="pm-record">
      <div className="pm-between"><time>{stamp(row.at)}</time><Outcome value={row.status} /></div>
      <p>{row.note}</p><code>{row.run_id}</code>
    </div>)}
  </details>;
}

function ModelCall({ row, onPick, tasks }: { row: Call; onPick?: PickNode; tasks?: PipelineDay["tasks"] }) {
  const task = tasks?.find(t => t.run_id === row.run_id);
  const id = callNode(row);
  const target = id && nodeIndex.get(id);
  return <details className="pm-disclosure">
    <summary>{stamp(row.at)} · {roleFor(row.caller)} <Outcome value={row.status} />
      <span className="pm-model-name">{row.model || "实际模型未记录"}{row.effort ? " · " + row.effort : ""}</span>
      <span className="pm-model-name">研究日 {row.business_day || "未绑定"} · {task
        ? <>任务 <Outcome value={task.status} /></>
        : row.kind ? "当日未见任务登记" : "未关联任务"}</span>
    </summary>
    <div className="pm-call">
      {onPick && target && <Jump node={target} onPick={onPick} />}
      <p>{row.provider || "服务商未记录"} · {row.kind || "仅按调用方归类"}</p>
      {row.requested && row.requested !== row.model && <p>请求模型 {row.requested}</p>}
      <h4>提示词要点 · 按调用方归纳</h4>
      <p>{instructionFor(row.caller) || "该调用方尚未登记指令说明。"}</p>
      <small>调用方</small><code>{row.caller}</code>
      <small>{row.kind ? "任务运行" : "调用记录中的运行号，未关联任务登记"}</small><code>{row.run_id || "未记录"}</code>
      <small>审计记录</small><code>{row.audit_id}</code>
      <small>完整请求 SHA-256</small><code>{row.request_sha256 || "未记录"}</code>
    </div>
  </details>;
}

export function ChainDetails({ node, info, onPick, callsReady }: {
  node: Chain; info: Evidence; onPick: PickNode; callsReady: boolean;
}) {
  const forward = chains.filter(next => next.from.includes(node.id));
  return <>
    {node.time && <p className="pm-when">{node.time}</p>}
    {info.runs.filter(r => r.schedule).map(r => {
      const task = info.tasks.find(t => t.run_id === r.run_id);
      return <div key={r.run_id} className="pm-record">
        <b>{stamp(r.at)} · {scheduleName(r.schedule!)}</b>
        <p>调度 <Outcome value={r.status}/>{task && <> · 任务 <Outcome value={task.status}/> · 研究日 {task.business_day || "未登记"}</>}</p>
      </div>;
    })}
    {info.items.map(item => <div className="pm-result" key={item.id}>
      <div className="pm-between"><b>{item.label}</b><Outcome value={item.status} /></div>
      <p>{item.detail}</p>
      {item.observed_at && <small>证据时间 {stamp(item.observed_at)} 北京时间</small>}
      {item.run_id && <code>{item.run_id}</code>}
    </div>)}
    <h3>数据来源</h3>
    <p>{node.source}</p>
    {node.from.length > 0 && <div className="pm-jumps">{node.from.map(id => <Jump key={id} node={nodeIndex.get(id)!} onPick={onPick} />)}</div>}
    <h3>加工过程</h3>
    <ol className="pm-steps">{node.steps.map(step => <li key={step}>{step}</li>)}</ol>
    <h3>输出与去向</h3>
    <p>{node.output}</p>
    {forward.length > 0 && <div className="pm-jumps">{forward.map(row => <Jump key={row.id} node={row} onPick={onPick} />)}</div>}
    {node.href && <Link className="pm-jump" to={node.href}>打开相关页面 <ArrowUpRight size={14} /></Link>}
    <h3 id="pm-calls">模型与提示词</h3>
    <p>{node.model ?? "此步骤按规则处理，没有独立的写作提示词。"}</p>
    {node.model && callsReady && !info.models.length && <small>所选日未匹配到此环节的调用记录。</small>}
    {info.models.map(row => <ModelCall key={row.audit_id} row={row} tasks={info.tasks} />)}
    {(info.runs.length > 0 || info.tasks.length > 0) && <>
      <h3>当日执行</h3>
      <Runs title="Dagster 运行" rows={info.runs.map(r => ({...r, note: r.schedule ?? r.job}))} />
      <Runs title="任务登记" rows={info.tasks.map(t => ({...t, note: (t.name ?? "未分类") + (t.business_day ? " · " + t.business_day : "")}))} />
    </>}
    {(info.clocks.length > 0 || info.timers.length > 0) && <>
      <h3>现行调度配置</h3>
      {info.clocks.map(c => <div key={c.name} className="pm-record"><b>{scheduleName(c.name)}</b>
        {c.status === "RUNNING" && <p>{displaySlots(c.slots)}</p>}
        <code>{c.name}</code>
        <p>{c.status === "RUNNING" ? "已开启" : c.status === "STOPPED" ? "已停用" : c.status} · {c.timezone} {c.expression}</p></div>)}
      {info.timers.map(t => <div key={t.name} className="pm-record"><code>{t.name}</code>
        <p>最近触发 {stamp(t.last_at)} · 下次 {stamp(t.next_at)}</p>
        {t.expressions.map(expr => <code key={expr}>{expr}</code>)}</div>)}
    </>}
  </>;
}

export function ModelList({ rows, onPick, tasks }: { rows: Call[]; onPick: PickNode; tasks?: PipelineDay["tasks"] }) {
  const [search, setSearch] = useState("");
  const filtered = rows.filter(r => [r.model, r.caller, roleFor(r.caller), r.run_id, r.audit_id, r.provider]
    .join(" ").toLowerCase().includes(search.toLowerCase().trim()));
  return <>
    <p>按北京时间归日。调用成功仅表示收到模型结果，交付情况请看任务状态。</p>
    <input type="search" value={search} placeholder="搜索模型、角色、运行号" aria-label="搜索模型调用" onChange={e => setSearch(e.target.value)} />
    <small>匹配 {filtered.length} / {rows.length} 次 · 未归入节点 {filtered.filter(row => !callNode(row)).length} 次</small>
    {filtered.map(row => <ModelCall key={row.audit_id} row={row} tasks={tasks} onPick={onPick} />)}
  </>;
}

export function Inventory({ day, onPick }: { day: PipelineDay; onPick: PickNode }) {
  const [filter, setFilter] = useState<"runs" | "clocks" | "off">("clocks");
  const clocks = day.dagster?.clocks ?? [];
  const off = clocks.filter(c => c.status === "STOPPED");
  const timers = day.timers ?? [];
  const jobs = day.dagster?.runs ?? [];
  const byId = new Map(jobs.map(j => [j.run_id,j]));
  const tasks = new Map(day.tasks.map(t => [t.run_id,t]));
  const all = [...new Set([...byId.keys(), ...tasks.keys()])].map(id => {
    const run = byId.get(id), task = tasks.get(id);
    const node = (run && scheduleNode(run)) || (task && taskNode(task));
    return { id, node, run, task, at: run?.at ?? task!.at };
  }).sort((a,b) => Date.parse(b.at) - Date.parse(a.at));
  const [search, setSearch] = useState("");
  const matches = (text: string) => text.toLowerCase().includes(search.toLowerCase().trim());
  const listed = all.filter(r => matches([r.node?.title,r.run?.job,r.run?.schedule,r.task?.name,r.task?.kind,r.id,r.run?.status,r.task?.status].join(" ")));
  return <>
    <div className="pm-switch" role="group" aria-label="运行和计划">
      <button aria-pressed={filter==="runs"} onClick={() => setFilter("runs")}>当天运行</button>
      <button aria-pressed={filter==="clocks"} onClick={() => setFilter("clocks")}>现行计划</button>
      <button aria-pressed={filter==="off"} onClick={() => setFilter("off")}>停用{day.dagster && ` ${off.length}`}</button>
    </div>
    <input type="search" value={search} placeholder="搜索名称、作业或编号" aria-label="搜索任务" onChange={e => setSearch(e.target.value)} />
    {filter === "runs" ? <>
      <small>匹配 {listed.length} / {all.length} 条 · 同一运行号合并展示，调度与任务结果分列</small>
      {listed.map(({id,run,task,node,at}) =>
        <details className="pm-disclosure" key={id}>
          <summary>{stamp(at)} · {run?.schedule ? scheduleName(run.schedule) : node?.title || task?.name || run?.job || "未分类"}
            <span className="pm-model-name">{run && <>调度 <Outcome value={run.status} />　</>}{task && <>任务 <Outcome value={task.status} /></>}</span>
          </summary>
          {run && <code>{run.schedule || "未记录调度计划"} · {run.job}</code>}
          {task && <code>{task.name} {task.business_day}</code>}
          <code>{id}</code>{node && <Jump node={node} onPick={onPick} />}
        </details>)}
    </> : <>
      <small>当前配置核对于 {stamp(day.checked_at)}。计划开启不代表当日已执行。</small>
      {clocks.filter(c => (c.status === "STOPPED") === (filter === "off"))
        .sort((a,b) => (a.slots[0] ?? "99").localeCompare(b.slots[0] ?? "99")).map(c => {
        const node = clockNode(c.name), title = dormant[c.name] ?? scheduleName(c.name);
        if (!matches([title, c.name, c.job, c.location, node?.time].join(" "))) return null;
        return <div key={c.location + c.name} className="pm-record">
          <div className="pm-between"><b>{title}</b><small>{c.status === "RUNNING" ? "已开启" : c.status === "STOPPED" ? "已停用" : c.status}</small></div>
          {c.status === "RUNNING" && <p>{displaySlots(c.slots)}</p>}
          <details><summary>计划规则与作业</summary><code>{c.name}</code><p>{c.timezone} {c.expression === "sensor" ? "事件传感器" : c.expression}</p>
            {c.job && <code>{c.job} · {c.location}</code>}
          </details>
          {node && <Jump node={node} onPick={onPick} />}
        </div>;
      })}
      {filter === "clocks" && timers.map(t => {
        const node = clockNode(t.name);
        if (!matches([node?.title,t.name,node?.time].join(" "))) return null;
        return <div className="pm-record" key={t.name}>
          <b>{scheduleName(t.name)}</b> · 系统定时器
          <details><summary>触发规则</summary><code>{t.name}</code>
            {t.expressions.map(expr => <code key={expr}>{expr}</code>)}</details>
          <p>最近 {stamp(t.last_at)} · {t.next_at ? "下次 " + stamp(t.next_at) : "下次触发待核"}</p>
          {node && <Jump node={node} onPick={onPick} />}
        </div>;
      })}
    </>}
  </>;
}
