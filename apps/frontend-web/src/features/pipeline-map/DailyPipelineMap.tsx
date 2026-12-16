import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import {
  Background, BaseEdge, Handle, MarkerType, Position, ReactFlow, ReactFlowProvider, getBezierPath,
  useNodesState, useReactFlow, useViewport, type Edge, type EdgeProps, type Node, type NodeProps,
} from "@xyflow/react";
import { ArrowLeft, ArrowRight, CalendarClock, ChevronRight, CircleHelp, Database, FileText,
  Focus, GitBranch, Layers3, Maximize, Minus, Plus, RefreshCw, RotateCcw, Search, Sparkles,
  X, Workflow, type LucideIcon } from "lucide-react";
import { usePipelineDay, useDayCalls, useSchedulerActivity } from "@/adapters/dailyPipeline";
import { useDailyOperations } from "@/adapters/systemHealth";
import { chains, columns, lanes, type Chain } from "./catalog";
import { beijingDay, connections, evidenceFor, flagFor, nodeIndex, relatedNodes, stamp, tone } from "./lineage";
import { ChainDetails, Inventory, ModelList } from "./MapDetails";
import { SchedulerActivityPanel } from "./SchedulerActivityPanel";
import "@xyflow/react/dist/style.css";
import "./map.css";

type NodeData = { item: Chain; calls?: number; isCurrent?: boolean; dimmed?: boolean; flag?: ReturnType<typeof flagFor>; first?: boolean; vertical?: boolean };
type MapNode = Node<NodeData, "operation">;
const icons: LucideIcon[] = [Database,Layers3,Workflow,Sparkles,FileText];
const width = 198, height = 88;
const initial: MapNode[] = chains.map(item => ({
  id: item.id, type: "operation", position: { x: item.col * 257, y: item.row * 118 },
  width, height, data: { item }, ariaLabel: item.title, selectable: true,
  sourcePosition: Position.Right, targetPosition: Position.Left,
}));

const compact = initial.map(n => ({
  ...n, width: 172, position: { ...n.position, x: n.data.item.col * 213 },
}));

function pathLayout(id: string) {
  const related = relatedNodes(id);
  const visible = initial.filter(n => related.has(n.id));
  return visible.map(n => {
    const level = visible.filter(other => n.data.item.col === other.data.item.col);
    return { ...n, position: { x: (level.indexOf(n) - (level.length - 1)/2) * 226, y: n.data.item.col * 127 } };
  });
}

function TaskNode({ data }: NodeProps<MapNode>) {
  const { item, isCurrent, dimmed, flag } = data;
  const Icon = icons[item.col];
  const flagTone = flag ? tone(flag.state) : undefined;
  return (
    <div className="pm-node" data-col={item.col} data-picked={isCurrent} data-muted={dimmed} data-tone={flagTone}>
      {data.first && <span className="pm-column"><Icon size={14} />{columns[item.col]}</span>}
      {item.from.length > 0 && <Handle type="target" position={data.vertical ? Position.Top : Position.Left} />}
      <strong>{item.title}</strong>
      <div className="pm-sub">{item.summary}</div>
      <div className="pm-node-line">
        <span className="pm-lane" data-lane={item.row}>{data.calls && flag?.label !== `${data.calls} 次调用`
          ? `${data.calls} 次调用` : data.vertical ? columns[item.col] : lanes[item.row]}</span>
        {flag ? <span className="pm-outcome" data-tone={tone(flag.state)}>{flag.label}</span> : <ChevronRight size={13} />}
      </div>
      {connections.some(e => e.source === item.id) && <Handle type="source" position={data.vertical ? Position.Bottom : Position.Right} />}
    </div>
  );
}

// Non-adjacent dependencies follow the gutter above their row instead of crossing a node.
function RouteEdge(props: EdgeProps) {
  const { sourceX: x, sourceY: y, targetX: tx, targetY: ty, id, style, markerEnd } = props;
  const vertical = props.sourcePosition === Position.Bottom;
  const across = !vertical && tx-x > width && Math.abs(ty-y) < height/2;
  // Keep the two parallel option branches on separate tracks.
  const bend = y - (id === "walls-optionPage" ? 52 : 64);
  const side = id === "walls-optionPage" ? x - 120 : x + 120;
  const path = vertical && ty-y > height && Math.abs(tx-x) < width/2
    ? `M${x},${y} C${x},${y+24} ${side},${y+4} ${side},${y+33} V${ty-33} C${side},${ty-4} ${tx},${ty-24} ${tx},${ty}`
    : across
    ? `M${x},${y} C${x+29},${y} ${x+10},${bend} ${x+42},${bend} H${tx-42} C${tx-10},${bend} ${tx-29},${ty} ${tx},${ty}`
    : getBezierPath(props)[0];
  return <BaseEdge id={id} path={path} style={style} markerEnd={markerEnd} />;
}
const nodeTypes = { operation: TaskNode };
const edgeTypes = { relation: RouteEdge };

function Zoom({ reset, fit }: { reset: () => void; fit: () => void }) {
  const flow = useReactFlow();
  const { zoom } = useViewport();
  return <div className="pm-zoom" aria-label="画布缩放">
    <button aria-label="缩小" onClick={() => void flow.zoomOut()}><Minus size={15} /></button>
    <button aria-label="恢复百分之百" onClick={() => void flow.zoomTo(1)}>{Math.round(zoom*100)}%</button>
    <button aria-label="放大" onClick={() => void flow.zoomIn()}><Plus size={15} /></button>
    <button aria-label="适应窗口" title="适应窗口" onClick={fit}><Maximize size={15} /></button>
    <button aria-label="重置节点位置" title="重置节点位置" onClick={reset}><RotateCcw size={15} /></button>
  </div>;
}

function MapView() {
  const [params, setParams] = useSearchParams();
  const today = beijingDay(new Date());
  const rawDay = params.get("day") ?? today;
  const day = /^\d{4}-\d\d-\d\d$/.test(rawDay) && Number.isFinite(Date.parse(rawDay)) && rawDay <= today
    && new Date(rawDay).toISOString().slice(0,10) === rawDay ? rawDay : today;
  const selected = nodeIndex.get(params.get("node") ?? "");
  const panel = selected ? "node" : params.get("panel");
  const opened = panel === "node" || panel === "jobs" || panel === "models";
  const solo = !!selected && params.has("path");
  const [search, setSearch] = useState("");
  const [nodes, setNodes, onNodesChange] = useNodesState<MapNode>(initial);
  const [narrow, setNarrow, onNarrowChange] = useNodesState<MapNode>(compact);
  const [branch, setBranch, onBranchChange] = useNodesState<MapNode>([]);
  const [over, hover] = useState<string>();
  const map = usePipelineDay(day), audit = useDayCalls(day), delivery = useDailyOperations(day);
  const activity = useSchedulerActivity();
  const results = delivery.data?.day === day ? delivery.data : undefined;
  const calls = audit.isError ? undefined : audit.data?.calls;
  const model = map.data;
  const flow = useReactFlow();
  const wrap = useRef<HTMLDivElement>(null);
  const [lane, setLane] = useState<number | null>(null);
  const focused = selected?.id ?? over;
  const scope = useMemo(() => focused ? relatedNodes(focused) : null, [focused]);
  const match = search.trim().toLowerCase();
  const found = match ? chains.filter(n => [n.title,n.summary,n.source,n.output,...n.steps,...(n.clocks ?? [])].join(" ").toLowerCase().includes(match)) : [];
  const evidence = useMemo(() => new Map(chains.map(item => [item.id,evidenceFor(item, model, calls, results?.items)])),
    [model,calls,results]);
  const visible = chains.filter(item => solo ? scope?.has(item.id) : lane == null || item.row === lane);
  const branchId = solo ? selected?.id : undefined;
  useLayoutEffect(() => {
    if (branchId) setBranch(pathLayout(branchId));
  }, [branchId, setBranch]);
  const displayed = (solo ? branch : opened ? narrow : nodes).map(n => ({
    ...n, hidden: !visible.includes(n.data.item),
    selected: selected?.id === n.id, data: { item:n.data.item,
      vertical: solo, first: !solo && visible.find(x => x.col === n.data.item.col)?.id === n.id,
      calls: evidence.get(n.id)?.models.length, flag: flagFor(evidence.get(n.id)!), isCurrent: focused === n.id || !!match && found.includes(n.data.item),
      dimmed: match ? !found.includes(n.data.item) : !!scope && !scope.has(n.id),
    },
  }));
  const edges: Edge[] = connections.map(({source,target}) => {
    const traced = scope?.has(source) && scope.has(target);
    const crossLane = nodeIndex.get(source)?.row !== nodeIndex.get(target)?.row;
    const color = traced ? "var(--gold-accent)" : "var(--pm-line)";
    return { id: source + "-" + target, source, target, type:"relation", hidden: !visible.includes(nodeIndex.get(source)!) || !visible.includes(nodeIndex.get(target)!),
      zIndex: traced ? 2 : 0,
      markerEnd: { type: MarkerType.ArrowClosed, width: 14, height: 14, color },
      style: { stroke: color, strokeWidth: traced ? 2.3 : 1.45, strokeDasharray: crossLane && !traced ? "4 4" : undefined, opacity: scope && !traced ? .16 : crossLane && !traced ? .65 : 1 },
    };
  });
  function navigate(update: Record<string,string|null>) {
    const next = new URLSearchParams(params);
    for (const [key,value] of Object.entries(update)) value == null ? next.delete(key) : next.set(key,value);
    setParams(next, { replace:true });
  }
  function pick(id: string) {
    hover(undefined); setSearch(""); setLane(null);
    navigate({node:id, panel:null});
  }
  function switchPanel(name: "jobs" | "models" | null) {
    hover(undefined); setSearch(""); navigate({node:null, path:null, panel:name});
  }
  function fit() {
    void flow.fitView({ padding: 0.14, maxZoom:1.24, minZoom:.48, duration:180 });
  }
  useEffect(() => {
    const element = wrap.current;
    if (!element) return;
    const frame = () => {
      if (opened && !solo) {
        const zoom = Math.min(1.17, element.clientWidth / 1056, element.clientHeight / 620);
        void flow.setCenter(512, 264, { zoom });
      } else {
        void flow.fitView({ padding:solo ? .12 : .14, maxZoom:1.24, minZoom:.48 });
      }
    };
    const observer = new ResizeObserver(frame);
    observer.observe(element);
    return () => observer.disconnect();
  },[flow, lane, solo, selected, opened]);
  const errors = [
    map.isError ? "运行记录读取失败" : null, model?.unavailable.includes("dagster") ? "Dagster 暂不可用" : null,
    model?.dagster?.truncated ? "Dagster 当日运行超过查询上限，部分未展示" : null,
    model?.unavailable.includes("timers") ? "系统定时器状态待核" : null,
    audit.isError ? "模型审计不可读，请核对审计权限或服务状态" : null,
    delivery.isError ? "该日没有可读的交付巡检" : results?.observation === "stale" ? "巡检记录已陈旧" : null,
  ].filter(Boolean);
  const busy = map.isFetching || audit.isFetching || delivery.isFetching;
  function refresh() { void activity.refetch(); void map.refetch(); void audit.refetch(); void delivery.refetch(); }
  function shift(n:number) { navigate({day:new Date(Date.parse(day) + 86400000 * n).toISOString().slice(0,10)}); }
  const allClocks = model?.dagster?.clocks;
  return <div className="pm-page" onKeyDown={e => {
    if (e.key === "Escape") { if (search) setSearch(""); else switchPanel(null); }
  }}>
    <header className="pm-top">
      <h1>任务链路</h1>
      <div className="pm-switch" aria-label="调度视图">
        <button aria-pressed={!opened || !!selected} onClick={() => {setLane(null);switchPanel(null);fit();}}>全景画布</button>
        <button aria-pressed={panel==="jobs"} onClick={() => switchPanel(panel === "jobs" ? null : "jobs")}><CalendarClock size={15} />每日任务</button>
        <button aria-pressed={panel==="models"} onClick={() => switchPanel(panel === "models" ? null : "models")}><Sparkles size={15} />模型与提示词 {calls?.length ?? "—"}</button>
      </div>
      <span className="pm-spacer"/>
      <Link to="/scheduler?view=dag"><GitBranch size={14} />运行 DAG</Link>
      <div className="pm-date">
        <button aria-label="前一天" onClick={() => shift(-1)}><ArrowLeft size={14}/></button>
        <input aria-label="选择北京时间日期" type="date" value={day} max={today} onChange={e => e.target.value && navigate({day:e.target.value})} />
        <button aria-label="后一天" disabled={day>=today} onClick={() => shift(1)}><ArrowRight size={14}/></button>
      </div>
      <button className="pm-refresh" title="刷新记录" aria-label="刷新记录" disabled={busy} onClick={refresh}><RefreshCw size={15} className={busy ? "animate-spin" : ""} /></button>
    </header>
    <SchedulerActivityPanel data={activity.data} error={activity.error} />
    <div className="pm-tools">
      <div className="pm-find">
        <Search size={15} />
        <input type="search" value={search} aria-label="搜索任务、来源或产物" placeholder="搜索任务、来源或产物" onChange={e=>setSearch(e.target.value)}
          onKeyDown={e=>{if(e.key==="Enter" && found.length)pick(found[0].id);}}/>
        {match && <div className="pm-results">
          {found.length ? found.map(row => <button key={row.id} onClick={()=>pick(row.id)}>{row.title}<small>{row.summary}</small></button>) : "没有匹配的节点"}
        </div>}
      </div>
      <div className="pm-filters" role="group" aria-label="业务链路">
        {["全部",...lanes].map((name,i) => <button key={name} aria-pressed={!solo && (lane ?? -1)===i-1} onClick={() => {
          setLane(i===0?null:i-1);switchPanel(null);
        }}>{i>0 && <i data-lane={i-1}/>} {name}</button>)}
      </div>
      <span className="pm-spacer"/>
      <small>{busy ? "正在核对当日记录…" : "北京时间"} · {visible.length} 个节点</small>
    </div>
    {!!errors.length && <p role="status" className="pm-warning">{errors.join(" · ")} <button onClick={refresh}>重新读取</button></p>}
    <div className="pm-area">
      <div ref={wrap} className="pm-view" data-compact={opened && !solo}>
        <ReactFlow<MapNode> key={solo ? "branch" : opened ? "compact" : "overview"} nodes={displayed} edges={edges} nodeTypes={nodeTypes} edgeTypes={edgeTypes}
          onNodesChange={solo ? onBranchChange : opened ? onNarrowChange : onNodesChange} nodesConnectable={false} deleteKeyCode={null} edgesFocusable={false}
          minZoom={.28} maxZoom={2.2} fitView fitViewOptions={{ padding:.11, minZoom:.48, maxZoom:1.24 }}
          onNodeClick={(_,n)=>pick(n.id)} onNodeMouseEnter={(_,n)=>hover(n.id)} onNodeMouseLeave={()=>hover(undefined)}
          onPaneClick={()=>{if(selected) switchPanel(null);}} onNodeDragStart={()=>hover(undefined)}
          onKeyDown={e=>{if(e.key==="Enter" || e.key===" "){
            const id=(e.target as Element).closest(".react-flow__node")?.getAttribute("data-id");
            if(id){e.preventDefault();pick(id);}
          }}}
          attributionPosition="bottom-right">
          <Background gap={19} size={1} color="var(--pm-dot)" />
        </ReactFlow>
      </div>
      {opened && <aside className="pm-side" aria-label="链路详情" key={panel + (selected?.id ?? "") + day}>
        <div className="pm-between pm-side-title">
          <h2>{selected?.title ?? (panel === "jobs"?"每日任务":"模型与提示词")}</h2>
          <button aria-label="关闭详情" onClick={() => switchPanel(null)}><X size={17}/></button>
        </div>
        {selected ? <>
          <div className="pm-actions">
            <button className="pm-isolate" aria-pressed={solo} onClick={() => navigate({path:solo?null:"1"})}><Focus size={15} />{solo?"恢复全部链路":"只看上下游"}</button>
            {selected.model && !!evidence.get(selected.id)?.models.length &&
              <button className="pm-jump" onClick={() => document.getElementById("pm-calls")?.scrollIntoView({block:"start"})}>
                <Sparkles size={14}/> 查看模型与提示词</button>}
          </div>
          <ChainDetails node={selected} info={evidence.get(selected.id)!} callsReady={!!calls} onPick={pick}/>
        </> : panel === "jobs" ? model ? <Inventory day={model} onPick={pick}/> : <p>{map.isLoading?"正在读取…":"当日运行不可用"}</p>
          : calls ? <ModelList rows={calls} tasks={model?.tasks} onPick={pick}/> : <p>{audit.isLoading?"正在读取…":"审计记录不可用"}</p>}
      </aside>}
    </div>
    <footer className="pm-footer">
      <Zoom fit={fit} reset={()=>{if (branchId) setBranch(pathLayout(branchId)); else if (opened) setNarrow(compact); else setNodes(initial);requestAnimationFrame(fit);}} />
      <span className="pm-hint"><CircleHelp size={14}/>拖动平移 · 滚轮缩放 · 实线为同类依赖，虚线为跨类依赖</span>
      <span>Dagster 已启用计划 {allClocks?.filter(c=>c.status==="RUNNING").length ?? "—"} · 本机定时器 {model?.timers?.length ?? "—"} · 巡检 {results ? stamp(results.checked_at) : "待核"}</span>
    </footer>
  </div>;
}

export default function DailyPipelineMap() {
  return <ReactFlowProvider><MapView /></ReactFlowProvider>;
}
