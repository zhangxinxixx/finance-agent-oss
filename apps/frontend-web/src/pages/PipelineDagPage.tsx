// ── PipelineDagPage (v2) ──────────────────────────────────────
// Dify 风格交互式 DAG：React Flow + SmartNode/SmartEdge + dagre 布局
// 展示完整数据加工管线：采集 → 解析 → 特征 → 分析 → 输出

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { skipToken, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router-dom";
import {
  ReactFlow,
  ReactFlowProvider,
  Background,
  Controls,
  MiniMap,
  useNodesState,
  useEdgesState,
  type Node,
  type Edge,
  Panel,
  MarkerType,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import dagre from "dagre";
import {
  ArrowLeft, GitBranch, XCircle, RefreshCw,
  Clock, Activity, Play, Loader2, Database, Save,
  Maximize2,
} from "lucide-react";
import {
  buildDagGraph,
  fetchJobDagIndex,
  type SchedulerJob,
  STAGE_ORDER,
  STAGE_COLORS,
  STAGE_LABELS,
  type DagNodeSpec,
  type DagEdge,
} from "@/adapters/pipeline-dag";
import { buildDagsterDagGraph, fetchDagsterRunDetail, type DagsterRunSummary, type DagsterStepEvent } from "@/adapters/dagster";
import { formatDateTime } from "@/lib/date";
import { aggregateDagStatus, DAG_GROUPS, groupForTaskLike, taskNodesForTaskLike } from "@/adapters/pipeline-dag-groups";
import { ApiError, fetchJson } from "@/adapters/apiClient";
import {
  fetchAgentAnalysis,
  fetchRunDetail,
  fetchSchedulerOverview,
  fetchSchedulerTradeDay,
  pollPremarketTask,
  formatStatus,
  type AgentAnalysisItem,
  type RunDetail,
  type SchedulerTaskRun,
} from "@/adapters/scheduler";
import { SmartNode } from "@/components/dag/SmartNode";
import { SmartEdge } from "@/components/dag/SmartEdge";
import { FARuntimeLog } from "@/components/shared/FARuntimeLog";
import { RunQualificationSummary } from "@/components/shared/RunQualificationSummary";
import { EvidenceRecordActions } from "@/components/shared/EvidenceRecordActions";
import { useNodeDetail } from "@/hooks/useNodeDetail";
import { evidenceLabel, executionStatusLabel, operationEventLabel, operationReadableLabel, operationReasonLabel, operationStageLabel, operationStatusLabel } from "@/components/operations/operationsLabels";

// ═══════════════════════════════════════════════════════════════
//  Constants
// ═══════════════════════════════════════════════════════════════

const EMPTY_AGENT_OUTPUTS: AgentAnalysisItem[] = [];
const PREFLIGHT_KEY = ["pipeline-dag", "premarket_job", "preflight"] as const;

const NODE_WIDTH = 204;
const NODE_HEIGHT = 132;
const NODE_COLUMN_GAP = 78;
const NODE_ROW_GAP = 28;
const GROUP_LANE_GAP = 22;
const GROUP_MAX_ROWS = 6;
const DAG_LAYOUT_STORAGE_KEY = "finance-agent:scheduler-dag-layout:v2";
const OUTPUT_COLUMN_ORDER = [
  "daily_report",
  "strategy_card",
  "dashboard",
  "gold_mainlines_page",
  "oil_geopolitics_page",
  "processing_monitor",
  "market_monitor",
  "source_trace",
  "feishu_monitor",
];
const GROUP_COLUMN_ORDER = [
  "data_collection",
  "raw_archive",
  "raw_parse",
  "feature_processing",
  "analysis_agents",
  "decision_synthesis",
  "final_presentation",
];
const TASK_ORDER_BY_ID = new Map(
  Object.values(DAG_GROUPS).flatMap((group) =>
    group.tasks.map((task, index) => [task.id, group.order * 100 + index] as const),
  ),
);

const TASK_DISPLAY_LABELS: Record<string, string> = {
  macro_collect: "宏观采集",
  macro_feature: "宏观特征",
  report_render: "报告产出",
  cme_download: "CME 下载",
  cme_parse: "CME 解析",
  cme_ingest: "CME 入库",
  option_wall: "期权墙计算",
  options_analysis: "期权分析",
  technical: "技术行情处理",
  positioning: "持仓处理",
  news_collect: "新闻采集",
  news_feature: "新闻特征",
  news_brief: "新闻摘要",
  report_analysis: "报告分析",
  flash_article_analysis: "快讯文章分析",
  jin10_refresh_jin10_flash: "金十快讯刷新",
  jin10_refresh_jin10_quotes: "金十行情刷新",
  jin10_refresh_jin10_kline: "金十 K 线刷新",
  jin10_refresh_market_candles_daily: "市场日线补缺刷新",
  jin10_refresh_jin10_calendar: "金十日历刷新",
  premarket: "主流程",
  fred: "FRED 宏观数据",
  treasury: "美国国债利率",
  dxy: "美元指数",
  cme: "CME 结构",
  cme_pdf: "CME 公告文件",
  collectors: "采集器",
  out: "结果输出",
  agents: "分析代理",
  coordinator: "协调分析",
  reviewgate: "质量复核",
  review_gate: "质量复核",
  dashboard: "看板",
  ops: "运维监控",
  cme_agent: "CME 期权分析",
};

function findFlowNodeElement(nodeId: string): Element | null {
  return document.querySelector(`[data-id="${CSS.escape(nodeId)}"]`);
}

type PremarketReadinessSummary = {
  decision_counts?: {
    ready?: number;
    degraded_allowed?: number;
    blocked?: number;
  };
};

type PremarketLaunchPreflight = {
  force: boolean;
  can_launch: boolean;
  blocking_reasons: string[];
  stale_legacy_task_ids: string[];
  active_legacy_task?: {
    task_id: string;
    status: string;
    updated_at?: string | null;
  } | null;
  active_dagster_run?: {
    run_id: string;
    status: string;
  } | null;
  dagster_check_error?: string | null;
  source_readiness_summary?: PremarketReadinessSummary | null;
};

type PremarketLaunchResponse = {
  task_id: string;
  name: string;
  status: string;
  source_readiness_summary?: PremarketReadinessSummary | null;
};

type PremarketLaunchErrorDetail = {
  message?: string;
  reason?: string;
  force?: boolean;
  blocking_reasons?: string[];
  active_legacy_task?: PremarketLaunchPreflight["active_legacy_task"];
  active_dagster_run?: PremarketLaunchPreflight["active_dagster_run"];
  dagster_check_error?: string | null;
  source_readiness_summary?: PremarketReadinessSummary | null;
};

type DagLayoutSnapshot = {
  nodes: Record<string, { x: number; y: number }>;
  updated_at: string;
};

function nodeSpec(node: Node): DagNodeSpec | undefined {
  return (node.data as any)?.node_spec as DagNodeSpec | undefined;
}

function nodeCategory(node: Node): string {
  return nodeSpec(node)?.category || "ungrouped";
}

function groupColumnIndex(category: string): number {
  const index = GROUP_COLUMN_ORDER.indexOf(category);
  return index >= 0 ? index : GROUP_COLUMN_ORDER.length;
}

function explicitNodeOrder(node: Node): number {
  const outputIndex = OUTPUT_COLUMN_ORDER.indexOf(node.id);
  if (outputIndex >= 0) return 10_000 + outputIndex;
  return TASK_ORDER_BY_ID.get(node.id) ?? 50_000;
}

function sortNodesWithinGroup(a: Node, b: Node): number {
  const explicitDiff = explicitNodeOrder(a) - explicitNodeOrder(b);
  if (explicitDiff !== 0) return explicitDiff;
  const yDiff = a.position.y - b.position.y;
  if (Math.abs(yDiff) > 1) return yDiff;
  return a.id.localeCompare(b.id, "zh-CN");
}

function formatPreflightBlockingReasons(blockingReasons: string[]): string {
  return blockingReasons.map((reason) => {
    if (reason === "legacy_active_task") return "已有旧任务运行中";
    if (reason === "dagster_active_run") return "Dagster 有活动运行";
    return operationReasonLabel(reason);
  }).join(" / ");
}

function summarizePreflight(preflight: PremarketLaunchPreflight | null, error: string | null): string | null {
  if (error) return "启动前检查读取失败，启动条件尚未确认";
  if (!preflight) return null;

  const counts = preflight.source_readiness_summary?.decision_counts;
  const blocked = counts?.blocked ?? 0;
  const degraded = counts?.degraded_allowed ?? 0;
  const parts: string[] = [];

  parts.push(
    preflight.can_launch
      ? "可启动"
      : `预检阻塞: ${formatPreflightBlockingReasons(preflight.blocking_reasons)}`,
  );

  if (blocked > 0) parts.push(`源阻塞 ${blocked}`);
  if (degraded > 0) parts.push(`源降级 ${degraded}`);
  if (preflight.stale_legacy_task_ids.length > 0) parts.push(`发现 ${preflight.stale_legacy_task_ids.length} 项过期旧任务记录`);
  if (preflight.dagster_check_error) parts.push("调度运行检查异常");

  return parts.join(" · ");
}

function parsePremarketLaunchErrorDetail(error: unknown): PremarketLaunchErrorDetail | null {
  if (!(error instanceof ApiError) || !error.responseBody) return null;
  try {
    const parsed = JSON.parse(error.responseBody) as { detail?: PremarketLaunchErrorDetail | string };
    if (!parsed.detail || typeof parsed.detail === "string") return null;
    return parsed.detail;
  } catch {
    return null;
  }
}

function layoutStorageKey(job: SchedulerJob) {
  return job === "premarket_job" ? DAG_LAYOUT_STORAGE_KEY : `${DAG_LAYOUT_STORAGE_KEY}:${job}`;
}

function readStoredDagLayout(job: SchedulerJob): DagLayoutSnapshot | null {
  if (typeof window === "undefined") return null;
  try {
    const raw = window.localStorage.getItem(layoutStorageKey(job));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as DagLayoutSnapshot;
    if (!parsed || typeof parsed !== "object" || !parsed.nodes || typeof parsed.nodes !== "object") return null;
    return parsed;
  } catch {
    return null;
  }
}

function applyStoredDagLayout(nodes: Node[], snapshot: DagLayoutSnapshot | null): Node[] {
  if (!snapshot) return nodes;
  return nodes.map((node) => {
    const savedPosition = snapshot.nodes[node.id];
    if (!savedPosition) return node;
    return {
      ...node,
      position: savedPosition,
    };
  });
}

function persistDagLayout(nodes: Node[], job: SchedulerJob): boolean {
  if (typeof window === "undefined") return false;
  try {
    const snapshot: DagLayoutSnapshot = {
      nodes: Object.fromEntries(nodes.map((node) => [
        node.id,
        { x: node.position.x, y: node.position.y },
      ])),
      updated_at: new Date().toISOString(),
    };
    window.localStorage.setItem(layoutStorageKey(job), JSON.stringify(snapshot));
    return true;
  } catch {
    return false;
  }
}

function applyGroupedColumnLayout(nodes: Node[]): Node[] {
  if (nodes.length === 0) return nodes;

  const grouped = new Map<string, Node[]>();
  for (const node of nodes) {
    const category = nodeCategory(node);
    grouped.set(category, [...(grouped.get(category) ?? []), node]);
  }

  const orderedGroups = [...grouped.entries()].sort(([a], [b]) => groupColumnIndex(a) - groupColumnIndex(b));
  const centerY = nodes.reduce((sum, node) => sum + node.position.y + NODE_HEIGHT / 2, 0) / nodes.length;
  const startX = Math.min(...nodes.map((node) => node.position.x));
  let cursorX = startX;
  const positions = new Map<string, { x: number; y: number }>();

  for (const [, groupNodes] of orderedGroups) {
    const sortedNodes = [...groupNodes].sort(sortNodesWithinGroup);
    const laneCount = sortedNodes.length > GROUP_MAX_ROWS ? 2 : 1;
    const rowsPerLane = Math.ceil(sortedNodes.length / laneCount);
    const totalHeight = rowsPerLane * NODE_HEIGHT + Math.max(0, rowsPerLane - 1) * NODE_ROW_GAP;
    const groupStartY = centerY - totalHeight / 2;

    sortedNodes.forEach((node, index) => {
      const lane = Math.floor(index / rowsPerLane);
      const row = index % rowsPerLane;
      positions.set(node.id, {
        x: cursorX + lane * (NODE_WIDTH + GROUP_LANE_GAP),
        y: groupStartY + row * (NODE_HEIGHT + NODE_ROW_GAP),
      });
    });

    const groupWidth = laneCount * NODE_WIDTH + Math.max(0, laneCount - 1) * GROUP_LANE_GAP;
    cursorX += groupWidth + NODE_COLUMN_GAP;
  }

  return nodes.map((node) => ({
    ...node,
    position: positions.get(node.id) ?? node.position,
  }));
}

// ═══════════════════════════════════════════════════════════════
//  Dagre Layout → React Flow positions
// ═══════════════════════════════════════════════════════════════

function dagreLayout(
  rfNodes: Node[],
  rfEdges: Edge[],
  direction: "LR" | "TB" = "LR",
): { nodes: Node[] } {
  const g = new dagre.graphlib.Graph();
  g.setDefaultEdgeLabel(() => ({}));
  g.setGraph({ rankdir: direction, nodesep: 72, ranksep: 118, marginx: 36, marginy: 56 });

  for (const n of rfNodes) {
    const rank = typeof (n.data as any)?.dag_rank === "number" ? (n.data as any).dag_rank : undefined;
    g.setNode(n.id, { width: NODE_WIDTH, height: NODE_HEIGHT, rank });
  }
  for (const e of rfEdges) {
    g.setEdge(e.source, e.target);
  }
  dagre.layout(g);

  const nodes = rfNodes.map(n => {
      const pos = g.node(n.id);
      return {
        ...n,
        position: {
          x: pos.x - NODE_WIDTH / 2,
          y: pos.y - NODE_HEIGHT / 2,
        },
      };
    });

  return { nodes: applyGroupedColumnLayout(nodes) };
}

function computeDagOrdering(nodes: DagNodeSpec[], edges: DagEdge[]) {
  const indegree = new Map<string, number>();
  const outgoing = new Map<string, string[]>();
  const depth = new Map<string, number>();

  for (const node of nodes) {
    indegree.set(node.node_id, 0);
    outgoing.set(node.node_id, []);
    depth.set(node.node_id, 0);
  }

  for (const edge of edges) {
    indegree.set(edge.to, (indegree.get(edge.to) ?? 0) + 1);
    outgoing.set(edge.from, [...(outgoing.get(edge.from) ?? []), edge.to]);
  }

  const queue = nodes
    .filter((node) => (indegree.get(node.node_id) ?? 0) === 0)
    .sort((a, b) => a.label.localeCompare(b.label, "zh-CN"));

  const orderedIds: string[] = [];
  while (queue.length > 0) {
    const current = queue.shift()!;
    orderedIds.push(current.node_id);
    const nextNodes = (outgoing.get(current.node_id) ?? []).sort((a, b) => a.localeCompare(b, "zh-CN"));
    for (const nextId of nextNodes) {
      depth.set(nextId, Math.max(depth.get(nextId) ?? 0, (depth.get(current.node_id) ?? 0) + 1));
      indegree.set(nextId, (indegree.get(nextId) ?? 1) - 1);
      if ((indegree.get(nextId) ?? 0) === 0) {
        const nextNode = nodes.find((node) => node.node_id === nextId);
        if (nextNode) queue.push(nextNode);
      }
    }
    queue.sort((a, b) => {
      const depthDiff = (depth.get(a.node_id) ?? 0) - (depth.get(b.node_id) ?? 0);
      if (depthDiff !== 0) return depthDiff;
      return a.label.localeCompare(b.label, "zh-CN");
    });
  }

  for (const node of nodes) {
    if (!orderedIds.includes(node.node_id)) {
      orderedIds.push(node.node_id);
    }
  }

  return {
    orderIndex: new Map(orderedIds.map((id, index) => [id, index + 1])),
    depth,
    orderedIds,
  };
}

// ═══════════════════════════════════════════════════════════════
//  Data → React Flow Nodes & Edges
// ═══════════════════════════════════════════════════════════════

function buildRFNodes(specs: DagNodeSpec[]): Node[] {
  return specs.map((spec, i) => ({
    id: spec.node_id,
    type: "smartNode",
    position: { x: 0, y: i * 100 }, // initial — dagre will reposition
    data: { node_spec: spec, highlighted: undefined },
  }));
}

function buildRFEdges(specEdges: DagEdge[]): Edge[] {
  return specEdges.map((e, i) => ({
    id: `${e.from}→${e.to}-${i}`,
    source: e.from,
    target: e.to,
    type: "smartEdge",
    data: { edge_type: e.edge_type, edge_status: e.data_contract.status, data_contract: e.data_contract },
    markerEnd: { type: MarkerType.ArrowClosed, width: 10, height: 7, color: "var(--fg-5)" },
  }));
}

type LineageState = "selected" | "upstream" | "downstream" | "dim";

function collectLineage(nodeId: string | null, edges: DagEdge[]) {
  const upstream = new Set<string>();
  const downstream = new Set<string>();
  const incoming = new Map<string, string[]>();
  const outgoing = new Map<string, string[]>();

  for (const edge of edges) {
    incoming.set(edge.to, [...(incoming.get(edge.to) ?? []), edge.from]);
    outgoing.set(edge.from, [...(outgoing.get(edge.from) ?? []), edge.to]);
  }

  if (!nodeId) return { upstream, downstream };

  const visitUpstream = (currentId: string) => {
    for (const nextId of incoming.get(currentId) ?? []) {
      if (upstream.has(nextId)) continue;
      upstream.add(nextId);
      visitUpstream(nextId);
    }
  };
  const visitDownstream = (currentId: string) => {
    for (const nextId of outgoing.get(currentId) ?? []) {
      if (downstream.has(nextId)) continue;
      downstream.add(nextId);
      visitDownstream(nextId);
    }
  };

  visitUpstream(nodeId);
  visitDownstream(nodeId);
  return { upstream, downstream };
}

function edgeLineageState(edge: Edge, activeNodeId: string | null, upstream: Set<string>, downstream: Set<string>): LineageState | undefined {
  if (!activeNodeId) return undefined;
  if (edge.source === activeNodeId && edge.target === activeNodeId) return "selected";
  if ((edge.source === activeNodeId && downstream.has(edge.target)) || (downstream.has(edge.source) && downstream.has(edge.target))) {
    return "downstream";
  }
  if ((upstream.has(edge.source) && edge.target === activeNodeId) || (upstream.has(edge.source) && upstream.has(edge.target))) {
    return "upstream";
  }
  return "dim";
}

function DagAtmosphereStyles() {
  return (
    <style>{`
      @keyframes dag-node-progress-sheen {
        0% { transform: translateX(-140%); opacity: 0; }
        18% { opacity: 0.9; }
        100% { transform: translateX(260%); opacity: 0; }
      }
      .dag-canvas-atmosphere {
        background: var(--bg-subtle);
      }
      .dag-node-progress-sheen {
        animation: dag-node-progress-sheen 1.6s linear infinite;
      }
    `}</style>
  );
}

// ═══════════════════════════════════════════════════════════════
//  Run Pipeline (polling)
// ═══════════════════════════════════════════════════════════════

interface RunLogEntry {
  time: string;
  type: string;
  content: string;
  status: string;
  duration: string;
}

function schedulerEventLevel(eventType: string): "debug" | "info" | "warn" | "error" | "success" {
  const value = eventType.toUpperCase();
  if (value.includes("FAILED") || value.includes("ERROR")) return "error";
  if (value.includes("BLOCKED") || value.includes("FALLBACK") || value.includes("DEGRADED")) return "warn";
  if (value.includes("FINISHED") || value.includes("SUCCESS") || value.includes("WRITTEN")) return "success";
  if (value.includes("STARTED") || value.includes("STATUS_CHANGED") || value.includes("EVALUATED")) return "info";
  return "debug";
}

function schedulerEventSource(event: RunDetail["events"][number]): string {
  const payload = event.payload ?? {};
  const stepName = typeof payload.step_name === "string" ? payload.step_name : null;
  const source = typeof payload.source === "string" ? payload.source : null;
  return stepName ?? (event.task_id ? `任务 ${evidenceLabel(event.task_id)}` : source ?? "运行记录");
}

function schedulerEventMessage(event: RunDetail["events"][number]): string {
  const payload = event.payload ?? {};
  const details = [
    typeof payload.reason === "string" ? payload.reason : null,
    typeof payload.blocked_reason === "string" ? payload.blocked_reason : null,
    typeof payload.error_message === "string" ? payload.error_message : null,
    typeof payload.from_status === "string" && typeof payload.to_status === "string"
      ? `${operationStatusLabel(payload.from_status)} → ${operationStatusLabel(payload.to_status)}`
      : null,
  ].filter((item): item is string => Boolean(item));
  const eventLabel = operationEventLabel(event.event_type);
  return details.length > 0 ? `${eventLabel} · ${details.join(" · ")}` : eventLabel;
}

function schedulerEventTime(value: string | null | undefined): string {
  if (!value) return "--:--:--";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleTimeString("zh-CN", {
    hour12: false,
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function formatRunClock(value: string | null | undefined): string {
  if (!value) return "--:--";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "--:--";
  return date.toLocaleTimeString("zh-CN", {
    hour12: false,
    hour: "2-digit",
    minute: "2-digit",
  });
}

function formatRunDuration(startedAt: string | null | undefined, endedAt: string | null | undefined): string {
  if (!startedAt || !endedAt) return "—";
  const started = new Date(startedAt).getTime();
  const ended = new Date(endedAt).getTime();
  if (Number.isNaN(started) || Number.isNaN(ended) || ended < started) return "—";
  return `${((ended - started) / 1000).toFixed(1)}s`;
}

function stageFromTask(run: SchedulerTaskRun): string {
  return run.current_stage || run.category || run.task_type || "task";
}

function formatTaskDisplayLabel(value: string | null | undefined): string {
  if (!value) return "未标注";
  const normalized = value.trim().toLowerCase().replace(/[\s-]+/g, "_");
  if (normalized in STAGE_LABELS) return STAGE_LABELS[normalized as keyof typeof STAGE_LABELS];
  if (normalized in TASK_DISPLAY_LABELS) return TASK_DISPLAY_LABELS[normalized];
  const stageLabel = operationStageLabel(normalized);
  if (stageLabel !== "阶段尚未说明") return stageLabel;
  return operationReadableLabel(value, "任务类型尚未说明");
}

function readableDagSummary(value: string | null | undefined): string {
  if (!value) return "节点说明未提供";
  return /[\u4e00-\u9fff]/.test(value) ? value : "节点说明已登记，可在详情依据中核对。";
}

function matchTaskToNodeId(task: SchedulerTaskRun | null, nodes: DagNodeSpec[]): string | null {
  if (!task) return null;
  const stage = stageFromTask(task).toLowerCase();
  const taskType = task.task_type.toLowerCase();
  const taskName = task.task_name.toLowerCase();
  const exactTask = nodes.find(node => node.node_id === taskType || node.node_id === taskName);
  if (exactTask) return exactTask.node_id;
  const memberNode = nodes.find(node => {
    const matches = nodeStepMatcher(node);
    return matches(taskType) || matches(taskName) || matches(stage);
  });
  if (memberNode) return memberNode.node_id;
  const exactStage = nodes.find((node) => node.node_id === stage || node.type === stage);
  if (exactStage) return exactStage.node_id;
  const fuzzy = nodes.find((node) => {
    const haystack = `${node.node_id} ${node.label} ${node.type} ${node.sub_type} ${node.module} ${node.category}`.toLowerCase();
    return haystack.includes(taskType) || haystack.includes(taskName) || haystack.includes(stage);
  });
  return fuzzy?.node_id ?? null;
}

type NodeHistoryEvent = DagsterStepEvent & { status?: string };

function nodeStepMatcher(node: DagNodeSpec | null) {
  if (!node) return () => false;
  const { matched_ops, members } = node.input.fields;
  const names = new Set([
    node.node_id,
    ...(Array.isArray(matched_ops) ? matched_ops : []),
    ...(Array.isArray(members) ? members : []),
  ].filter((name): name is string => typeof name === "string"));
  return (name: string) => {
    const stepName = name.slice(name.lastIndexOf(".") + 1);
    return names.has(name) || names.has(stepName)
      || taskNodesForTaskLike(groupForTaskLike(stepName), stepName).includes(node.node_id);
  };
}

function historyEventStatus(status?: string, eventType = ""): DagNodeSpec["status"] {
  if (status === "failed" || /FAIL(?:ED|URE)/i.test(eventType)) return "failed";
  if (status === "unknown" || status === "skipped") return status;
  if (eventType === "STEP_SKIPPED") return "skipped";
  if (status === "success" || eventType === "STEP_SUCCESS") return "success";
  if (status === "running" || eventType === "STEP_START") return "running";
  if (["blocked", "needs_review", "degraded", "partial_success"].includes(status ?? "")) return "partial";
  return "pending";
}

function legacyNodeHistory(run: RunDetail | null, matchesStep: (name: string) => boolean) {
  if (!run) return { events: [], status: "unknown" as const };
  const steps = run.steps.filter(step => step.name && matchesStep(step.name));
  const stepsById = new Map(steps.map(step => [step.step_id, step]));
  const events: NodeHistoryEvent[] = [];
  const recordedSteps = new Set<string>();
  const recordedNames = new Set<string>();
  for (const event of run.events) {
    if (event.run_id && event.run_id !== run.run_id) continue;
    const step = stepsById.get(event.task_id ?? "");
    const payload = event.payload ?? {};
    const stepKey = step?.name ?? payload.step_name;
    if (typeof stepKey !== "string" || !matchesStep(stepKey)) continue;
    if (step) recordedSteps.add(step.step_id);
    else recordedNames.add(stepKey);
    const status = typeof payload.to_status === "string" ? payload.to_status
      : typeof payload.status === "string" ? payload.status : undefined;
    events.push({
      stepKey, eventType: event.event_type, timestamp: event.created_at ?? "", level: "",
      status,
      message: typeof payload.error_message === "string" ? payload.error_message : null,
    });
  }
  // The legacy run read model can contain a step snapshot without an event stream.
  for (const step of steps) {
    if (recordedSteps.has(step.step_id) || recordedNames.has(step.name)) continue;
    events.push({
      stepKey: step.name, eventType: "status_changed", timestamp: step.finished_at ?? step.started_at ?? "",
      level: "", status: step.execution_status ?? step.status, message: step.error,
    });
  }
  const statuses = steps.length
    ? steps.map(step => historyEventStatus(step.execution_status ?? step.status))
    : events.map(event => historyEventStatus(event.status, event.eventType));
  return { events, status: statuses.length ? aggregateDagStatus(statuses) : "unknown" as const };
}

// ═══════════════════════════════════════════════════════════════
//  Top Global Bar
// ═══════════════════════════════════════════════════════════════

function TopBar({
  job, onJobChange, runs, activeRunId, onRunChange,
  summary, running, recheckingAvailable, preflightHint, canRunPipeline, runButtonTitle, onRun, onRefresh,
  tradeDateFilter, setTradeDateFilter, tradeDates, onSaveLayout, onRestoreLayout, hasSavedLayout, layoutMessage,
}: {
  job: SchedulerJob;
  onJobChange: (job: SchedulerJob) => void;
  runs: DagsterRunSummary[];
  activeRunId: string;
  onRunChange: (id: string) => void;
  summary: { total: number; success: number; failed: number; running: number };
  running: boolean;
  recheckingAvailable: boolean;
  preflightHint: string | null;
  canRunPipeline: boolean;
  runButtonTitle?: string;
  onRun: () => void;
  onRefresh: () => void;
  tradeDateFilter: string;
  setTradeDateFilter: (v: string) => void;
  tradeDates: string[];
  onSaveLayout: () => void;
  onRestoreLayout: () => void;
  hasSavedLayout: boolean;
  layoutMessage: string | null;
}) {

  return (
    <div className="flex min-w-0 items-center gap-3 overflow-hidden border-b border-[var(--border-faint)] px-4 py-2"
      style={{ background: "var(--bg-card)", minHeight: 42 }}>
      <GitBranch size={16} className="text-[var(--brand-gold)] shrink-0" />
      <h1 className="text-[13px] font-bold text-[var(--fg-1)] tracking-wide shrink-0">
        <Link to="/scheduler" className="hover:underline">全景画布</Link>
      </h1>
      <select aria-label="调度作业" className="v338-btn" value={job} disabled={running || recheckingAvailable}
        onChange={event => onJobChange(event.target.value as SchedulerJob)}>
        <option value="premarket_job">盘前主流程</option>
        <option value="gold_perp_ingestion_job">黄金永续行情入库</option>
      </select>
      {runs.length > 0 && <select aria-label="Dagster 运行" className="v338-btn max-w-64" value={activeRunId}
        onChange={event => onRunChange(event.target.value)}>
        {!activeRunId && <option value="">选择运行</option>}
        {runs.map(run => <option key={run.runId} value={run.runId}>
          {formatDateTime(run.createdAt)} · {operationStatusLabel(run.status)} · {run.runId}
        </option>)}
      </select>}

      <div className="w-px h-5 bg-[var(--border-faint)]" />

      {job === "premarket_job" && <button
        onClick={onRun}
        disabled={running || !canRunPipeline}
        title={runButtonTitle}
        className={
          canRunPipeline && !running
            ? "inline-flex items-center gap-1 rounded-md px-3 py-1.5 text-xs font-semibold hover:opacity-90 transition-opacity shrink-0"
            : "inline-flex items-center gap-1 rounded-md border border-[var(--border)] bg-[var(--bg-subtle)] px-3 py-1.5 text-xs font-semibold text-[var(--ink-muted)] disabled:opacity-75 shrink-0"
        }
        style={
          canRunPipeline && !running
            ? { background: "var(--gold-cta-bg)", color: "var(--gold-cta-ink)" }
            : undefined
        }
      >
        {running ? <Loader2 size={11} className="animate-spin" /> : <Play size={11} />}
        {running ? "运行中..." : recheckingAvailable ? "重新查询状态" : canRunPipeline ? "执行运行" : "预检阻塞"}
      </button>}

      <button onClick={onRefresh}
        className="inline-flex items-center gap-1 rounded-md border border-[var(--border)] px-2.5 py-1.5 text-xs text-[var(--fg-3)] hover:bg-[var(--bg-hover)] transition-colors shrink-0">
        <RefreshCw size={11} /> 刷新
      </button>

      <button
        onClick={onSaveLayout}
        className="inline-flex items-center gap-1 rounded-md border border-[var(--border)] px-2.5 py-1.5 text-xs text-[var(--fg-3)] hover:bg-[var(--bg-hover)] transition-colors shrink-0"
      >
        <Save size={11} /> 保存布局
      </button>

      <button
        onClick={onRestoreLayout}
        disabled={!hasSavedLayout}
        className="inline-flex items-center gap-1 rounded-md border border-[var(--border)] px-2.5 py-1.5 text-xs text-[var(--fg-3)] hover:bg-[var(--bg-hover)] disabled:opacity-50 transition-colors shrink-0"
      >
        <RefreshCw size={11} /> 恢复布局
      </button>

      <div className="min-w-0 flex-1">
        <div className="truncate text-xs text-[var(--fg-5)]" title={[preflightHint, layoutMessage].filter(Boolean).join(" · ")}>
          {[preflightHint, layoutMessage].filter(Boolean).join(" · ")}
        </div>
      </div>

      <div className="hidden shrink-0 items-center gap-3 text-xs 2xl:flex">
        {[{ l: "总计", v: summary.total, c: "var(--fg-2)" },
          { l: "成功", v: summary.success, c: "var(--up)" },
          { l: "失败", v: summary.failed, c: summary.failed > 0 ? "var(--down)" : "var(--fg-4)" },
          { l: "运行中", v: summary.running, c: summary.running > 0 ? "var(--warn)" : "var(--fg-4)" },
        ].map(({ l, v, c }) => (
          <div key={l} className="flex items-center gap-1">
            <span className="text-[var(--fg-5)]">{l}</span>
            <span className="font-semibold" style={{ color: c }}>{v}</span>
          </div>
        ))}
      </div>

      <div className="w-px h-5 bg-[var(--border-faint)]" />

      {job === "premarket_job" && <select aria-label="交易日期" value={tradeDateFilter}
        onChange={e => setTradeDateFilter(e.target.value)}
        className="max-w-[118px] shrink-0 rounded-md border border-[var(--border)] bg-[var(--bg-card-inner)] px-2 py-1 text-xs text-[var(--fg-3)] outline-none">
        <option value="">选择日期</option>
        {tradeDates.map(d => <option key={d} value={d}>{d}</option>)}
      </select>}
    </div>
  );
}

// 节点详情只保留血缘和执行记录。
type InspectorTab = "lineage" | "execution";

const TAB_CONFIG: { key: InspectorTab; label: string; icon: typeof Database }[] = [
  { key: "lineage",   label: "血缘",   icon: GitBranch },
  { key: "execution", label: "执行",   icon: Clock },
];

function InspectorPanel({
  node, isLoading, onClose, onFitNode, historyEvents,
}: {
  node: DagNodeSpec | null;
  isLoading: boolean;
  historyEvents?: NodeHistoryEvent[];
  onClose: () => void;
  onFitNode: () => void;
}) {
  const [chosenTab, setActiveTab] = useState<InspectorTab | null>(null);
  const activeTab = chosenTab ?? (historyEvents ? "execution" : "lineage");

  if (!node) {
    return (
      <div className="flex h-full min-h-0 flex-col bg-[var(--bg-card)]">
        <div className="flex items-center justify-between gap-3 border-b border-[var(--border-faint)] px-3 py-2.5">
          <div>
            <div className="text-xs font-semibold text-[var(--fg-2)]">节点详情</div>
            <div className="text-xs text-[var(--fg-5)]">选择流程节点后查看 ADS 血缘与执行状态摘要</div>
          </div>
          <GitBranch size={13} className="text-[var(--fg-5)]" />
        </div>
        <div className="flex flex-1 items-center justify-center px-5 text-center">
          <div className="max-w-[260px]">
            <div className="mx-auto mb-3 flex h-9 w-9 items-center justify-center rounded-md border border-[var(--border)] bg-[var(--bg-panel)] text-[var(--brand-gold)]">
              <GitBranch size={16} />
            </div>
            <div className="text-xs font-semibold text-[var(--fg-3)]">未选择节点</div>
            <div className="mt-1 text-xs leading-relaxed text-[var(--fg-5)]">
              点击画布中的流程节点，右侧会同步显示节点状态、时间与上下游关系，不展示低层输入输出和文件产物。
            </div>
          </div>
        </div>
      </div>
    );
  }
  const color = STAGE_COLORS[node.type] || "var(--chart-slate)";
  const status = historyEvents ? (historyEvents.length ? node.status : null) : node.status;

  return (
    <div className="flex h-full min-h-0 flex-col bg-[var(--bg-card)]">
      {/* Header */}
      <div className="flex items-center gap-2 px-3 py-2.5 border-b border-[var(--border-faint)] shrink-0 bg-[var(--bg-card)]">
        <div className="w-2 h-2 rounded-full shrink-0" style={{ background: color }} />
        <h3 className="text-[11px] font-bold text-[var(--fg-2)] flex-1 truncate">{readableDagSummary(node.label)}</h3>
        <button onClick={onFitNode} title="定位节点"
          className="rounded p-1 hover:bg-[var(--bg-hover)] text-[var(--fg-5)]">
          <Maximize2 size={12} />
        </button>
        <button onClick={onClose}
          className="rounded p-1 hover:bg-[var(--bg-hover)] text-[var(--fg-5)]">
          <ArrowLeft size={12} />
        </button>
      </div>

      {/* Status strip */}
      <div className="flex items-center gap-2 px-3 py-1.5 border-b border-[var(--border-faint)] text-xs shrink-0"
        style={{ background: "var(--bg-panel)" }}>
        <span className="font-semibold" style={{
          color: status === "success" ? "var(--up)" : status === "failed" ? "var(--down)" : "var(--fg-4)",
        }}>{status ? executionStatusLabel(status) : "未获节点状态"}</span>
        <span className="text-[var(--fg-5)]">·</span>
        <span className="text-[var(--fg-4)]">{STAGE_LABELS[node.type] || operationStageLabel(node.type)}</span>
        {!historyEvents && node.execution.duration_ms != null && (
          <>
            <span className="text-[var(--fg-5)]">·</span>
            <span className="font-mono text-[var(--fg-4)]">{(node.execution.duration_ms / 1000).toFixed(1)}s</span>
          </>
        )}
        {node.trade_date && (
          <>
            <span className="text-[var(--fg-5)]">·</span>
            <span className="font-mono text-[var(--fg-4)]">{node.trade_date}</span>
          </>
        )}
      </div>

      {/* Tabs */}
      <div className="flex border-b border-[var(--border-faint)] shrink-0">
        {TAB_CONFIG.map(tab => {
          const Icon = tab.icon;
          return (
            <button
              key={tab.key}
              onClick={() => setActiveTab(tab.key)}
              className="flex-1 flex items-center justify-center gap-1 py-1.5 text-xs font-semibold transition-colors border-b-2"
              style={{
                borderColor: activeTab === tab.key ? "var(--brand-gold)" : "transparent",
                color: activeTab === tab.key ? "var(--fg-1)" : "var(--fg-5)",
                background: activeTab === tab.key ? "var(--bg-card-inner)" : "transparent",
              }}
            >
              <Icon size={10} />
              {tab.label}
            </button>
          );
        })}
      </div>

      {/* Tab Content */}
      <div className="flex-1 overflow-auto p-3 space-y-2">
        {isLoading && (
          <div className="flex justify-center py-6"><Loader2 size={14} className="animate-spin text-[var(--fg-5)]" /></div>
        )}

        {!isLoading && historyEvents?.length === 0 && <p role="status">该历史运行无独立节点详情</p>}
        {activeTab === "lineage" && <LineageTab node={node} />}
        {activeTab === "execution" && (historyEvents ? (
          <ul className="space-y-2 text-xs">
            {historyEvents.map((event, index) => (
              <li key={index}>
                {event.status ? executionStatusLabel(event.status)
                  : event.eventType === "STEP_FAILURE" ? "执行失败" : operationEventLabel(event.eventType)}
                {" · "}{event.stepKey}{" · "}{formatDateTime(event.timestamp)}
                {event.message && <p>{event.message}</p>}
              </li>
            ))}
          </ul>
        ) : <ExecutionTab node={node} />)}
      </div>
    </div>
  );
}

function LineageTab({ node }: { node: DagNodeSpec }) {
  return (
    <>
      <Section title="血缘" icon={<GitBranch size={10} />}>
        {node.upstream_ids.length > 0 && (
          <div className="mb-2">
            <span className="text-xs font-semibold text-[var(--fg-5)] uppercase">
              上游 ({node.upstream_ids.length})
            </span>
            <div className="mt-0.5 space-y-0.5">
              {node.upstream_ids.slice(0, 5).map(id => (
                <div key={id} className="flex items-center gap-1 text-xs">
                  <span className="w-1 h-1 rounded-full bg-[var(--brand-gold)]" />
              <EvidenceRecordActions record={id} label="上游节点依据" />
                </div>
              ))}
              {node.upstream_ids.length > 5 && <div className="text-xs text-[var(--fg-5)]">其余 {node.upstream_ids.length - 5} 项</div>}
            </div>
          </div>
        )}
        {node.downstream_ids.length > 0 && (
          <div>
            <span className="text-xs font-semibold text-[var(--fg-5)] uppercase">
              下游 ({node.downstream_ids.length})
            </span>
            <div className="mt-0.5 space-y-0.5">
              {node.downstream_ids.slice(0, 5).map(id => (
                <div key={id} className="flex items-center gap-1 text-xs">
                  <span className="w-1 h-1 rounded-full bg-[var(--up)]" />
                <EvidenceRecordActions record={id} label="下游节点依据" />
                </div>
              ))}
              {node.downstream_ids.length > 5 && <div className="text-xs text-[var(--fg-5)]">其余 {node.downstream_ids.length - 5} 项</div>}
            </div>
          </div>
        )}
        {node.upstream_ids.length === 0 && node.downstream_ids.length === 0 && (
          <div className="text-xs text-[var(--fg-5)]">暂无血缘信息</div>
        )}
      </Section>
    </>
  );
}

function ExecutionTab({ node }: { node: DagNodeSpec }) {
  const eventEntries = (node.execution.events ?? []).map((event) => {
    const payload = event.payload ?? {};
    const details = [
      typeof payload.reason === "string" ? payload.reason : null,
      typeof payload.blocked_reason === "string" ? payload.blocked_reason : null,
      typeof payload.error_message === "string" ? payload.error_message : null,
      typeof payload.from_status === "string" && typeof payload.to_status === "string"
        ? `${operationStatusLabel(payload.from_status)} → ${operationStatusLabel(payload.to_status)}`
        : null,
    ].filter((item): item is string => Boolean(item));
    const eventType = event.event_type.toUpperCase();
    const level: "debug" | "info" | "warn" | "error" | "success" =
      eventType.includes("FAILED") || eventType.includes("ERROR")
        ? "error"
        : eventType.includes("BLOCKED") || eventType.includes("FALLBACK") || eventType.includes("DEGRADED")
        ? "warn"
        : eventType.includes("FINISHED") || eventType.includes("SUCCESS") || eventType.includes("WRITTEN")
        ? "success"
        : eventType.includes("STARTED") || eventType.includes("STATUS_CHANGED") || eventType.includes("EVALUATED")
        ? "info"
        : "debug";
    return {
      id: event.id,
      time: event.created_at
        ? new Date(event.created_at).toLocaleTimeString("zh-CN", {
            hour12: false,
            hour: "2-digit",
            minute: "2-digit",
            second: "2-digit",
          })
        : "--:--:--",
      level,
      source: typeof payload.step_name === "string" ? formatTaskDisplayLabel(payload.step_name) : event.task_id ? `任务${evidenceLabel(event.task_id)}` : "运行记录",
      message: details.length > 0 ? `${operationEventLabel(event.event_type)} · ${details.join(" · ")}` : operationEventLabel(event.event_type),
    };
  });

  return (
    <>
      <Section title="执行信息" icon={<Clock size={10} />}>
        <KV label="开始" value={node.execution.started_at || "—"} />
        <KV label="结束" value={node.execution.ended_at || "—"} />
        {node.execution.duration_ms != null && (
          <KV label="耗时" value={`${(node.execution.duration_ms / 1000).toFixed(1)}s`} />
        )}
        <KV label="重试" value={String(node.execution.retries)} />
      </Section>

      <Section title="元数据" icon={<Activity size={10} />}>
          <EvidenceRecordActions record={node.node_id} label="节点依据" />
        <KV label="节点阶段" value={formatTaskDisplayLabel(node.type)} />
        <KV label="业务模块" value={formatTaskDisplayLabel(node.module)} />
        <KV label="流程分组" value={formatTaskDisplayLabel(node.category)} />
      </Section>

      <Section title="事件时间线" icon={<Activity size={10} />}>
        {eventEntries.length > 0 ? (
          <FARuntimeLog entries={eventEntries} emptyText="暂无事件时间线" className="max-h-[220px] overflow-y-auto" />
        ) : (
          <div className="text-xs text-[var(--fg-5)]">暂无事件时间线</div>
        )}
      </Section>
    </>
  );
}

function Section({ title, icon, children }: { title: string; icon: React.ReactNode; children: React.ReactNode }) {
  return (
    <div className="rounded-md border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-2.5 py-2">
      <div className="flex items-center gap-1.5 mb-1.5 text-[var(--fg-5)]">
        {icon}
        <span className="text-xs font-semibold uppercase tracking-wider">{title}</span>
      </div>
      {children}
    </div>
  );
}

function KV({ label, value, color }: { label: string; value: string; color?: string }) {
  return (
    <div className="flex items-baseline gap-2 text-xs py-px">
      <span className="text-[var(--fg-5)] shrink-0 min-w-[48px]">{label}</span>
      <span className="font-mono truncate" style={{ color: color || "var(--fg-3)" }}>{value}</span>
    </div>
  );
}

// ═══════════════════════════════════════════════════════════════
//  Execution Log Table (底部)
// ═══════════════════════════════════════════════════════════════

function DailyRunsPanel({
  tradeDate,
  tasks,
  selectedRunId,
  onSelectRun,
}: {
  tradeDate: string;
  tasks: SchedulerTaskRun[];
  selectedRunId: string | null;
  onSelectRun: (runId: string) => void;
}) {
  return (
    <section className="flex h-full min-h-0 flex-col bg-[var(--bg-card)]">
      <div className="flex shrink-0 items-center justify-between gap-3 border-b border-[var(--border-faint)] px-4 py-2">
        <div>
          <div className="text-xs font-semibold text-[var(--fg-2)]">任务索引</div>
          <div className="text-xs text-[var(--fg-5)]">{tradeDate} · {tasks.length} 条运行记录</div>
        </div>
        <div className="rounded-full border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-2.5 py-1 text-xs font-semibold uppercase tracking-[0.16em] text-[var(--fg-4)]">
          运行记录索引
        </div>
      </div>

      <div className="min-h-0 flex-1 overflow-auto">
        {tasks.length === 0 ? (
          <div className="px-4 py-10 text-xs text-[var(--fg-5)]">该日期暂无任务运行记录</div>
        ) : (
          <div>
            <div className="sticky top-0 z-10 grid grid-cols-[56px_58px_minmax(0,1fr)] items-center gap-2 border-b border-[var(--border-faint)] bg-[var(--bg-panel)] px-4 py-2 text-xs font-semibold uppercase tracking-[0.14em] text-[var(--fg-6)] backdrop-blur-sm">
              <span>时间</span>
              <span>状态</span>
              <span>任务</span>
            </div>

            <div className="divide-y divide-[var(--border-faint)]">
            {tasks.map((task) => {
              const active = task.run_id === selectedRunId;
              const status = task.status.toLowerCase();
              const accent =
                status === "success" ? "var(--up)" :
                status === "failed" ? "var(--down)" :
                status === "running" ? "var(--warn)" :
                "var(--fg-5)";
              return (
                <button
                  key={task.run_id}
                  onClick={() => onSelectRun(task.run_id)}
                  title={task.run_id}
                  className="grid w-full grid-cols-[56px_58px_minmax(0,1fr)] items-start gap-2 px-4 py-2.5 text-left transition-colors hover:bg-[var(--bg-card-inner)]"
                  style={{
                    background: active ? "var(--gold-soft)" : "transparent",
                    boxShadow: active ? "inset 2px 0 0 var(--brand-gold)" : "none",
                  }}
                >
                  <div className="pt-0.5">
                    <div className="font-mono text-xs text-[var(--fg-3)]">{formatRunClock(task.started_at)}</div>
                  </div>

                  <div className="flex items-center gap-1 pt-0.5">
                    <span className="h-1.5 w-1.5 rounded-full shrink-0" style={{ background: accent }} />
                    <span className="rounded px-1.5 py-px text-xs font-semibold" style={{ background: "var(--bg-panel)", color: accent }}>
                      {operationStatusLabel(task.status)}
                    </span>
                  </div>

                  <div className="min-w-0">
                    <div className="truncate text-xs font-semibold text-[var(--fg-2)]">{formatTaskDisplayLabel(task.task_name)}</div>
                    <div className="mt-0.5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs text-[var(--fg-5)]">
                      <span>{formatTaskDisplayLabel(stageFromTask(task))}</span>
                      <span>·</span>
                      <span>{formatTaskDisplayLabel(task.task_type)}</span>
                      <span>·</span>
                      <span>{task.step_count} 步</span>
                      <span className="font-mono">{task.run_id.slice(0, 8)}</span>
                    </div>
                    {task.error_summary && (
                      <div className="mt-0.5 space-y-1 text-xs text-[var(--down)]"><div>任务错误说明已登记</div><EvidenceRecordActions record={task.error_summary} label="任务错误依据" /></div>
                    )}
                    {active && (
                      <div className="mt-1 text-xs font-mono uppercase tracking-[0.12em] text-[var(--brand-gold)]">
                        当前选中
                      </div>
                    )}
                  </div>
                </button>
              );
            })}
            </div>
          </div>
        )}
      </div>
    </section>
  );
}

function RunDetailPanel({
  tradeDate,
  selectedTask,
  detail,
  detailLoading,
  localRunLogs,
}: {
  tradeDate: string;
  selectedTask: SchedulerTaskRun | null;
  detail: RunDetail | null;
  detailLoading: boolean;
  localRunLogs: RunLogEntry[];
}) {
  const initialTab = selectedTask?.task_type === "premarket" ? "overview" : "events";
  const [activeTab, setActiveTab] = useState<"events" | "overview" | "steps">(initialTab);

  useEffect(() => {
    setActiveTab(initialTab);
  }, [selectedTask?.run_id, initialTab]);

  const eventRows = useMemo<Array<{
    id: string;
    time: string;
    level: "debug" | "info" | "warn" | "error" | "success";
    source: string;
    message: string;
  }>>(() => {
    if (detail?.events?.length) {
      return detail.events.map((event) => ({
        id: event.id,
        time: schedulerEventTime(event.created_at),
        level: schedulerEventLevel(event.event_type),
        source: schedulerEventSource(event),
        message: schedulerEventMessage(event),
      }));
    }
    return localRunLogs.map((log, index) => ({
      id: `${log.time}-${index}`,
      time: log.time,
      level:
        log.status === "success" ? "success" :
        log.status === "failed" ? "error" :
        log.status === "pending" || log.status === "running" ? "info" :
        "warn",
      source: log.type,
      message: `${log.content}${log.duration !== "—" ? ` · ${log.duration}` : ""}`,
    }));
  }, [detail, localRunLogs]);

  const levelTone: Record<"debug" | "info" | "warn" | "error" | "success", string> = {
    debug: "var(--fg-6)",
    info: "var(--info)",
    warn: "var(--warn)",
    error: "var(--down)",
    success: "var(--up)",
  };

  return (
    <section className="flex h-full min-h-0 flex-col bg-[var(--bg-card)]">
      <div className="flex shrink-0 items-center justify-between gap-3 border-b border-[var(--border-faint)] px-4 py-2">
        <div>
          <div className="text-xs font-semibold text-[var(--fg-2)]">任务调度日志</div>
          <div className="text-xs text-[var(--fg-5)]">
            {selectedTask ? `${selectedTask.task_name} · ${tradeDate}` : `${tradeDate} · 最近运行记录`}
          </div>
        </div>
        {selectedTask && (
          <div className="text-right text-xs text-[var(--fg-5)]">
            <div>{operationStatusLabel(selectedTask.status)}</div>
            <div className="font-mono" title={selectedTask.run_id}>{selectedTask.run_id.slice(0, 8)}</div>
          </div>
        )}
      </div>

      <div className="flex shrink-0 items-center gap-1 border-b border-[var(--border-faint)] px-4 py-2">
        {[
          { key: "events", label: "事件" },
          { key: "overview", label: "概览" },
          { key: "steps", label: "步骤" },
        ].map((tab) => {
          const active = activeTab === tab.key;
          return (
            <button
              key={tab.key}
              onClick={() => setActiveTab(tab.key as "events" | "overview" | "steps")}
              className="rounded-md border px-2.5 py-1 text-xs font-semibold transition-colors"
              style={{
                borderColor: active ? "var(--brand-gold)" : "var(--border-faint)",
                background: active ? "var(--gold-soft)" : "var(--bg-panel)",
                color: active ? "var(--fg-2)" : "var(--fg-5)",
              }}
            >
              {tab.label}
            </button>
          );
        })}
      </div>

      <div className="min-h-0 flex-1 overflow-auto p-4">
        {detailLoading ? (
          <div className="flex items-center justify-center py-8 text-xs text-[var(--fg-5)]">
            <Loader2 size={14} className="mr-2 animate-spin" /> 加载任务信息...
          </div>
        ) : (
          <>
            {activeTab === "overview" && selectedTask && (
              <div className="space-y-3">
                <div className="grid grid-cols-2 gap-2 text-xs xl:grid-cols-4">
                  {[
                    { label: "状态", value: operationStatusLabel(detail?.status ?? selectedTask.status) },
                    { label: "阶段", value: selectedTask.current_stage ? formatTaskDisplayLabel(selectedTask.current_stage) : "未登记" },
                    { label: "开始", value: formatRunClock(detail?.started_at ?? selectedTask.started_at) },
                    { label: "结束", value: formatRunClock(detail?.ended_at ?? selectedTask.ended_at) },
                    { label: "耗时", value: formatRunDuration(detail?.started_at ?? selectedTask.started_at, detail?.ended_at ?? selectedTask.ended_at) },
                    { label: "步骤", value: String(detail?.steps.length ?? selectedTask.step_count) },
                    { label: "类型", value: formatTaskDisplayLabel(selectedTask.task_type) },
                    { label: "运行标识", value: selectedTask.run_id },
                  ].map((item) => (
                    <div key={item.label} className="rounded border border-[var(--border-faint)] bg-[var(--bg-panel)] px-2 py-1.5">
                      <div className="text-xs uppercase text-[var(--fg-6)]">{item.label}</div>
                      <div className="mt-0.5 truncate font-mono text-[var(--fg-2)]" title={item.value}>{item.value}</div>
                    </div>
                  ))}
                </div>

                {detail?.qualification ? <RunQualificationSummary qualification={detail.qualification} showRunStatus={false} /> : null}

                {(detail?.error_summary || detail?.error || selectedTask.error_summary) && (
                  <div className="rounded border border-[var(--down)]/20 bg-[var(--down)]/5 px-3 py-2 text-xs text-[var(--down)]">
                    {operationReadableLabel(detail?.error_summary || detail?.error || selectedTask.error_summary, "任务执行返回错误说明。")}
                    <div className="mt-2"><EvidenceRecordActions record={detail?.error_summary || detail?.error || selectedTask.error_summary} label="任务错误依据" /></div>
                  </div>
                )}
              </div>
            )}

            {activeTab === "steps" && (
              <>
                {detail?.steps && detail.steps.length > 0 ? (
                  <div className="rounded border border-[var(--border-faint)] bg-[var(--bg-panel)]">
                    <div className="flex items-center justify-between border-b border-[var(--border-faint)] px-3 py-2">
                      <div className="text-xs font-semibold text-[var(--fg-2)]">执行步骤</div>
                      <div className="text-xs tracking-[0.14em] text-[var(--fg-5)]">{detail.steps.length} 步</div>
                    </div>
                    <div className="divide-y divide-[var(--border-faint)]">
                      {detail.steps.map((step, index) => {
                        const executionStatus = step.execution_status ?? step.status;
                        const status = executionStatus.toLowerCase();
                        const accent =
                          status === "success" ? "var(--up)" :
                          status === "failed" ? "var(--down)" :
                          status === "running" ? "var(--warn)" :
                          "var(--fg-5)";
                        return (
                          <div key={step.step_id || `${step.name}-${index}`} className="grid grid-cols-[auto_minmax(0,1fr)_auto] gap-3 px-3 py-2.5">
                            <span className="mt-1 h-2 w-2 rounded-full" style={{ background: accent }} />
                            <div className="min-w-0">
                              <div className="flex items-center gap-2">
                                <span className="truncate text-xs font-semibold text-[var(--fg-2)]">{formatTaskDisplayLabel(step.name || `步骤 ${index + 1}`)}</span>
                                <span className="rounded px-1.5 py-px text-xs font-semibold" style={{ background: "var(--bg-card)", color: accent }}>
                                  {executionStatusLabel(executionStatus)}
                                </span>
                              </div>
                              <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-[var(--fg-5)]">
                                <span>{step.stage ? formatTaskDisplayLabel(step.stage) : "阶段未标注"}</span>
                                <span>·</span>
                                <span>{formatRunClock(step.started_at)}</span>
                                <span>·</span>
                                <span>{step.duration_ms != null ? `${(step.duration_ms / 1000).toFixed(1)}s` : "—"}</span>
                              </div>
                              {step.error && (
                                <div className="mt-1 space-y-1 text-xs text-[var(--down)]"><div>步骤错误说明已登记</div><EvidenceRecordActions record={step.error} label="步骤错误依据" /></div>
                              )}
                            </div>
                            <div className="text-xs font-mono text-[var(--fg-6)]">#{step.step_order ?? index + 1}</div>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                ) : (
                  <div className="rounded border border-dashed border-[var(--border)] px-4 py-8 text-center text-xs text-[var(--fg-5)]">
                    当前任务暂无步骤明细
                  </div>
                )}
              </>
            )}

            {activeTab === "events" && (
              <div className="rounded border border-[var(--border-faint)] bg-[var(--bg-panel)]">
                <div className="flex items-center justify-between border-b border-[var(--border-faint)] px-3 py-2">
                  <div className="text-xs font-semibold text-[var(--fg-2)]">事件时间线</div>
                  <div className="text-xs tracking-[0.14em] text-[var(--fg-5)]">{eventRows.length} 条事件</div>
                </div>
                <div className="p-3">
                  {eventRows.length > 0 ? (
                    <div className="rounded-lg border border-[var(--border)] bg-[var(--bg-subtle)] shadow-[inset_0_1px_0_var(--border-faint)]">
                      <div className="grid grid-cols-[74px_minmax(0,1fr)] gap-3 border-b border-[var(--border-faint)] px-3 py-2 text-xs font-semibold uppercase tracking-[0.14em] text-[var(--fg-6)]">
                        <span>时间</span>
                        <span>事件流</span>
                      </div>
                      <div className="max-h-[320px] overflow-y-auto">
                        {eventRows.map((entry) => (
                          <div
                            key={entry.id}
                            className="grid grid-cols-[74px_minmax(0,1fr)] gap-3 border-b border-[var(--border-faint)] px-3 py-2.5 last:border-b-0"
                          >
                            <div className="pt-0.5 font-mono text-xs text-[var(--fg-5)]">{entry.time}</div>
                            <div className="min-w-0">
                              <div className="flex items-start gap-2">
                                <span className="mt-[5px] h-1.5 w-1.5 rounded-full shrink-0" style={{ background: levelTone[entry.level] }} />
                                <div className="min-w-0 flex-1">
                                  {entry.source ? (
                                    <div className="mb-0.5 text-xs uppercase tracking-[0.12em] text-[var(--fg-6)]">
                                      {entry.source}
                                    </div>
                                  ) : null}
                                  <div className="break-words font-mono text-xs leading-relaxed text-[var(--fg-2)]">
                                    {entry.message}
                                  </div>
                                </div>
                                <div
                                  className="shrink-0 rounded px-1.5 py-px text-xs font-semibold uppercase"
                                  style={{ color: levelTone[entry.level], background: "var(--bg-hover)" }}
                                >
                                  {entry.level}
                                </div>
                              </div>
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                  ) : (
                    <div className="rounded border border-dashed border-[var(--border)] px-4 py-8 text-center text-xs text-[var(--fg-5)]">
                      {selectedTask ? "当前任务暂无事件日志" : "暂无运行日志"}
                    </div>
                  )}
                </div>
              </div>
            )}

            {!selectedTask && (
              <div className="rounded border border-dashed border-[var(--border)] px-4 py-6 text-center text-xs text-[var(--fg-5)]">
                选择左侧任务后查看对应步骤、状态与事件时间线
              </div>
            )}
          </>
        )}
      </div>
    </section>
  );
}

type WorkbenchTab = "node" | "runs" | "events";

function SchedulerWorkbenchPanel({
  node,
  nodeLoading,
  historyEvents,
  onCloseNode,
  onFitNode,
  tradeDate,
  tasks,
  selectedRunId,
  onSelectRun,
  selectedTask,
  detail,
  detailLoading,
  localRunLogs,
}: {
  node: DagNodeSpec | null;
  nodeLoading: boolean;
  historyEvents?: NodeHistoryEvent[];
  onCloseNode: () => void;
  onFitNode: () => void;
  tradeDate: string;
  tasks: SchedulerTaskRun[];
  selectedRunId: string | null;
  onSelectRun: (runId: string) => void;
  selectedTask: SchedulerTaskRun | null;
  detail: RunDetail | null;
  detailLoading: boolean;
  localRunLogs: RunLogEntry[];
}) {
  const [activeTab, setActiveTab] = useState<WorkbenchTab>("runs");

  useEffect(() => {
    if (node) {
      setActiveTab("node");
      return;
    }
    setActiveTab((current) => (current === "node" ? "runs" : current));
  }, [node?.node_id, selectedRunId]);

  const tabs: Array<{ key: WorkbenchTab; label: string; meta: string }> = [
    { key: "node", label: "节点", meta: node ? formatTaskDisplayLabel(node.type) : "未选中" },
    { key: "runs", label: "运行", meta: `${tasks.length} 条` },
    { key: "events", label: "事件", meta: selectedTask ? operationStatusLabel(selectedTask.status) : "无任务" },
  ];

  return (
    <aside
      data-testid="scheduler-workbench-panel"
      className="flex h-full min-h-0 w-[360px] max-w-[40vw] shrink-0 flex-col border-l border-[var(--border)] bg-[var(--bg-card)] shadow-[var(--shadow-card)]"
    >
      <div className="shrink-0 border-b border-[var(--border-faint)] bg-[var(--bg-panel)] px-3 py-2.5">
        <div className="flex items-center justify-between gap-3">
          <div className="min-w-0">
            <div className="truncate text-xs font-semibold text-[var(--fg-2)]">调度作战面板</div>
            <div className="mt-0.5 truncate text-xs text-[var(--fg-5)]">
              {tradeDate || "最新日期"} · DAG 节点、运行索引、事件流
            </div>
          </div>
          <div className="rounded-full border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-2 py-1 text-xs font-semibold uppercase tracking-[0.14em] text-[var(--fg-4)]">
            运维
          </div>
        </div>
      </div>

      <div className="grid shrink-0 grid-cols-3 border-b border-[var(--border-faint)] bg-[var(--bg-panel)]">
        {tabs.map((tab) => {
          const active = activeTab === tab.key;
          return (
            <button
              key={tab.key}
              onClick={() => setActiveTab(tab.key)}
              className="min-w-0 border-b-2 px-2 py-2 text-left transition-colors"
              style={{
                borderColor: active ? "var(--brand-gold)" : "transparent",
                background: active ? "var(--gold-soft)" : "transparent",
              }}
            >
              <div className="truncate text-xs font-semibold" style={{ color: active ? "var(--fg-2)" : "var(--fg-5)" }}>
                {tab.label}
              </div>
              <div className="mt-0.5 truncate text-xs text-[var(--fg-6)]">{tab.meta}</div>
            </button>
          );
        })}
      </div>

      <div className="min-h-0 flex-1 overflow-hidden">
        {activeTab === "node" && (
          <InspectorPanel
            node={node}
            isLoading={nodeLoading}
            historyEvents={historyEvents}
            onClose={onCloseNode}
            onFitNode={onFitNode}
          />
        )}
        {activeTab === "runs" && (
          <DailyRunsPanel
            tradeDate={tradeDate}
            tasks={tasks}
            selectedRunId={selectedRunId}
            onSelectRun={id => {
              setActiveTab("events");
              onSelectRun(id);
            }}
          />
        )}
        {activeTab === "events" && (
          <RunDetailPanel
            tradeDate={tradeDate}
            selectedTask={selectedTask}
            detail={detail}
            detailLoading={detailLoading}
            localRunLogs={localRunLogs}
          />
        )}
      </div>
    </aside>
  );
}

// ═══════════════════════════════════════════════════════════════
//  MiniMap Node Colors
// ═══════════════════════════════════════════════════════════════

function nodeColor(node: Node): string {
  const spec = (node.data as any)?.node_spec as DagNodeSpec | undefined;
  if (!spec) return "var(--chart-slate)";
  if (spec.status === "success") return "var(--up)";
  if (spec.status === "failed") return "var(--down)";
  if (spec.status === "running") return "var(--warn)";
  return STAGE_COLORS[spec.type] || "var(--chart-slate)";
}

// ═══════════════════════════════════════════════════════════════
//  React Flow DAG Canvas
// ═══════════════════════════════════════════════════════════════

function FlowCanvas({
  rfNodes, rfEdges, onNodesChange, onEdgesChange, onNodeClick, onNodeMouseEnter, onNodeMouseLeave, onPaneClick,
}: {
  rfNodes: Node[];
  rfEdges: Edge[];
  onNodesChange: any;
  onEdgesChange: any;
  onNodeClick: (_: any, node: Node) => void;
  onNodeMouseEnter: (_: any, node: Node) => void;
  onNodeMouseLeave: () => void;
  onPaneClick: () => void;
}) {
  const flowRef = useRef<any>(null);

  return (
    <ReactFlow
      ref={flowRef}
      nodes={rfNodes}
      edges={rfEdges}
      onNodesChange={onNodesChange}
      onEdgesChange={onEdgesChange}
      onNodeClick={onNodeClick}
      onNodeMouseEnter={onNodeMouseEnter}
      onNodeMouseLeave={onNodeMouseLeave}
      onPaneClick={onPaneClick}
      nodeTypes={{ smartNode: SmartNode }}
      edgeTypes={{ smartEdge: SmartEdge }}
      fitView
      fitViewOptions={{ padding: 0.06 }}
      ariaLabelConfig={{
        "controls.ariaLabel": "流程图控制",
        "controls.zoomIn.ariaLabel": "放大",
        "controls.zoomOut.ariaLabel": "缩小",
        "controls.fitView.ariaLabel": "适配视图",
        "controls.interactive.ariaLabel": "切换交互",
      }}
      minZoom={0.18}
      maxZoom={2.4}
      defaultEdgeOptions={{
        type: "smartEdge",
        markerEnd: { type: MarkerType.ArrowClosed, width: 10, height: 7, color: "var(--fg-5)" },
      }}
      proOptions={{ hideAttribution: true }}
      style={{ background: "transparent" }}
    >
      <svg width="0" height="0" className="absolute">
        <defs>
          <filter id="dag-edge-glow" x="-50%" y="-50%" width="200%" height="200%">
            <feGaussianBlur stdDeviation="3" result="blur" />
            <feMerge>
              <feMergeNode in="blur" />
              <feMergeNode in="SourceGraphic" />
            </feMerge>
          </filter>
        </defs>
      </svg>
      <Background color="var(--border-faint)" gap={20} size={1} />
      <Controls
        className="!rounded-md !border !border-[var(--border)] !bg-[var(--bg-card)] !shadow-sm"
        style={{ display: "flex", flexDirection: "column", gap: 2 }}
      />
      <MiniMap
        nodeColor={nodeColor}
        maskColor="var(--bg-panel)"
        style={{ width: 148, height: 92, background: "var(--bg-surface)", border: "1px solid var(--border)", borderRadius: 6 }}
        className="!rounded-md !shadow-sm"
        pannable
        zoomable
      />
    </ReactFlow>
  );
}

// ═══════════════════════════════════════════════════════════════
//  MAIN PAGE
// ═══════════════════════════════════════════════════════════════

export function PipelineDagPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const focusNodeId = searchParams.get("focus");
  const job: SchedulerJob = searchParams.get("job") === "gold_perp_ingestion_job" ? "gold_perp_ingestion_job" : "premarket_job";
  const premarket = job === "premarket_job";
  const client = useQueryClient();
  const [runChoice, setRunChoice] = useState("");
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [hoveredNodeId, setHoveredNodeId] = useState<string | null>(null);
  const [tradeDateFilter, setTradeDateFilter] = useState("");
  const [running, setRunning] = useState(false);
  const [runMessage, setRunMessage] = useState<string | null>(null);
  const [unconfirmedTaskId, setUnconfirmedTaskId] = useState<string | null>(null);
  const activeRequest = useRef<AbortController | null>(null);
  useEffect(() => () => activeRequest.current?.abort(), []);
  const [runLogs, setRunLogs] = useState<RunLogEntry[]>([]);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [hasSavedLayout, setHasSavedLayout] = useState(false);
  const [layoutMessage, setLayoutMessage] = useState<string | null>(null);

  const indexQuery = useQuery({
    queryKey: ["pipeline-dag", job, "index"],
    queryFn: ({ signal }) => fetchJobDagIndex(job, signal),
    retry: false,
  });
  const overviewQuery = useQuery({
    queryKey: ["pipeline-dag", job, "scheduler-overview", 30],
    queryFn: premarket ? ({ signal }) => fetchSchedulerOverview(30, signal) : skipToken,
    retry: false,
  });
  const agentsQuery = useQuery({
    queryKey: ["pipeline-dag", job, "agent-analysis", tradeDateFilter || "latest"],
    queryFn: premarket ? ({ signal }) => fetchAgentAnalysis(tradeDateFilter || "latest", signal) : skipToken,
    retry: false,
  });
  const preflightQuery = useQuery({
    queryKey: ["pipeline-dag", job, "preflight"],
    queryFn: premarket ? ({ signal }) => fetchJson<PremarketLaunchPreflight>("/api/tasks/premarket/preflight", { signal }) : skipToken,
    retry: false,
  });
  const preflight = !preflightQuery.isError && premarket ? preflightQuery.data ?? null : null;
  const preflightError = preflightQuery.error?.message ?? null;
  const currentIndex = !indexQuery.isError && indexQuery.data?.topology.jobName === job ? indexQuery.data : null;
  const schedulerOverview = premarket && !overviewQuery.isError ? overviewQuery.data ?? null : null;
  const needsDay = Boolean(tradeDateFilter && schedulerOverview?.has_more && schedulerOverview.trade_dates);
  const dayQuery = useQuery({
    queryKey: ["pipeline-dag", job, "trade-day", 30, tradeDateFilter],
    queryFn: needsDay ? ({ signal }) => fetchSchedulerTradeDay(30, tradeDateFilter, signal) : skipToken,
    retry: false,
  });
  const agentOutputs = (premarket && !agentsQuery.isError ? agentsQuery.data : undefined) ?? EMPTY_AGENT_OUTPUTS;
  const loading = indexQuery.isLoading || (premarket && overviewQuery.isLoading) || dayQuery.isLoading;
  const dagsterNotice = [indexQuery.error, overviewQuery.error, agentsQuery.error, dayQuery.error]
    .filter(Boolean).map(String).join(" · ");
  const error = indexQuery.isError && (!premarket || overviewQuery.isError) ? dagsterNotice : null;
  const load = useCallback(() => {
    setSelectedNodeId(null);
    return client.invalidateQueries({ queryKey: ["pipeline-dag", job] });
  }, [client, job]);

  const activeRun = runChoice
    ? currentIndex?.runs.find(run => run.runId === runChoice)
    : currentIndex?.runs.find(run => !premarket || !tradeDateFilter || run.tradeDate === tradeDateFilter);
  const runQuery = useQuery({
    queryKey: ["pipeline-dag", job, "dagster-run", activeRun?.runId],
    queryFn: activeRun ? async ({ signal }) => {
      const detail = await fetchDagsterRunDetail(activeRun.runId, signal);
      if (detail?.runId !== activeRun.runId || detail.jobName !== job) throw new Error("运行详情不可用");
      return detail;
    } : skipToken,
    retry: false,
  });
  const activeRunDetail = runQuery.isError ? null : runQuery.data ?? null;
  const taskRuns = needsDay ? dayQuery.data : schedulerOverview?.task_runs;
  const legacyRuns = useMemo(() => (taskRuns ?? []).filter(run =>
    !run.task_type.startsWith("gold_perp") && run.category !== "gold_perp"), [taskRuns]);
  const dagData = useMemo(() => {
    if (currentIndex && (runChoice || activeRun || !premarket || !tradeDateFilter || !legacyRuns.length)) {
      return buildDagsterDagGraph(currentIndex.topology, activeRun ? [activeRun] : [], activeRunDetail);
    }
    return premarket && schedulerOverview ? buildDagGraph({
      taskRuns: legacyRuns, agentOutputs, tradeDateFilter,
    }) : null;
  }, [currentIndex, runChoice, activeRun, activeRunDetail, premarket, schedulerOverview, legacyRuns, agentOutputs, tradeDateFilter]);
  const dagOrdering = useMemo(
    () => computeDagOrdering(dagData?.nodes ?? [], dagData?.edges ?? []),
    [dagData],
  );

  // Build React Flow nodes & edges from DAG data
  const { rfNodesRaw, rfEdgesRaw } = useMemo(() => {
    if (!dagData || dagData.nodes.length === 0) return { rfNodesRaw: [], rfEdgesRaw: [] };
    return {
      rfNodesRaw: buildRFNodes(dagData.nodes).map((node) => ({
        ...node,
        data: {
          ...(node.data as any),
          sequence_index: dagOrdering.orderIndex.get(node.id) ?? null,
          dag_rank: dagOrdering.depth.get(node.id) ?? 0,
        },
      })),
      rfEdgesRaw: buildRFEdges(dagData.edges),
    };
  }, [dagData, dagOrdering]);

  // Apply dagre layout
  const { nodes: layoutedNodes } = useMemo(() => {
    if (rfNodesRaw.length === 0) return { nodes: [] as Node[] };
    return dagreLayout(rfNodesRaw, rfEdgesRaw, "LR");
  }, [rfNodesRaw, rfEdgesRaw]);

  // React Flow state (applied after layout)
  const [rfNodes, setNodes, onNodesChange] = useNodesState<Node>([]);
  const [rfEdges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);
  useEffect(() => {
    const storedLayout = readStoredDagLayout(job);
    setNodes(applyStoredDagLayout(layoutedNodes, storedLayout));
    setEdges(rfEdgesRaw);
    setHasSavedLayout(Boolean(storedLayout));
    if (!layoutedNodes.length) return;
    const timer = setTimeout(() => {
      (window as any).__reactFlowInstance?.fitView?.({ padding: 0.12, duration: 300 });
    }, 100);
    return () => clearTimeout(timer);
  }, [job, layoutedNodes, rfEdgesRaw, setNodes, setEdges]);

  useEffect(() => {
    if (!layoutMessage) return;
    const timer = window.setTimeout(() => setLayoutMessage(null), 2200);
    return () => window.clearTimeout(timer);
  }, [layoutMessage]);

  const activeLineageNodeId = hoveredNodeId || selectedNodeId;

  useEffect(() => {
    if (!dagData) return;
    const { upstream, downstream } = collectLineage(activeLineageNodeId, dagData.edges);

    setNodes((nodes) => nodes.map((node) => {
      let highlighted: LineageState | undefined;
      if (activeLineageNodeId) {
        highlighted = node.id === activeLineageNodeId
          ? "selected"
          : upstream.has(node.id)
          ? "upstream"
          : downstream.has(node.id)
          ? "downstream"
          : "dim";
      }
      return {
        ...node,
        data: {
          ...(node.data as any),
          highlighted,
        },
      };
    }));

    setEdges((edges) => edges.map((edge) => {
      const lineageState = edgeLineageState(edge, activeLineageNodeId, upstream, downstream);
      return {
        ...edge,
        data: {
          ...(edge.data as any),
          lineage_state: lineageState,
        },
        selected: lineageState === "upstream" || lineageState === "downstream",
      };
    }));
  }, [activeLineageNodeId, dagData, setNodes, setEdges]);

  const handleNodeClick = useCallback((_: any, node: Node) => {
    setSelectedNodeId(node.id);
  }, []);

  const handleNodeMouseEnter = useCallback((_: any, node: Node) => {
    setHoveredNodeId(node.id);
  }, []);

  const handleNodeMouseLeave = useCallback(() => {
    setHoveredNodeId(null);
  }, []);

  const handlePaneClick = useCallback(() => {
    setSelectedNodeId(null);
    if (!focusNodeId) return;
    setSearchParams((params) => {
      const next = new URLSearchParams(params);
      next.delete("focus");
      return next;
    }, { replace: true });
  }, [focusNodeId, setSearchParams]);

  const handleSaveLayout = useCallback(() => {
    const ok = persistDagLayout(rfNodes, job);
    setHasSavedLayout(ok);
    setLayoutMessage(ok ? "已保存布局" : "保存失败");
  }, [rfNodes, job]);

  const handleRestoreLayout = useCallback(() => {
    const storedLayout = readStoredDagLayout(job);
    if (!storedLayout) {
      setHasSavedLayout(false);
      setLayoutMessage("暂无已保存布局");
      return;
    }
    setNodes((nodes) => applyStoredDagLayout(nodes, storedLayout));
    setHasSavedLayout(true);
    setLayoutMessage("已恢复布局");
    setTimeout(() => {
      (window as any).__reactFlowInstance?.fitView?.({ padding: 0.16, duration: 260 });
    }, 80);
  }, [setNodes, job]);

  // Fit to selected node
  const fitSelectedNode = useCallback(() => {
    if (!selectedNodeId) return;
    const el = findFlowNodeElement(selectedNodeId);
    if (el) el.scrollIntoView({ behavior: "smooth", block: "center", inline: "center" });
  }, [selectedNodeId]);

  useEffect(() => {
    if (!focusNodeId || !dagData) return;
    const matchedNode = dagData.nodes.find((node) => node.node_id === focusNodeId);
    if (!matchedNode) return;
    setSelectedNodeId((current) => current === focusNodeId ? current : focusNodeId);
    const timer = window.setTimeout(() => {
      const el = findFlowNodeElement(focusNodeId);
      if (el) el.scrollIntoView({ behavior: "smooth", block: "center", inline: "center" });
    }, 320);
    return () => window.clearTimeout(timer);
  }, [focusNodeId, dagData]);

  const refreshPreflight = preflightQuery.refetch;
  const runPipeline = useCallback(async () => {
    activeRequest.current?.abort();
    const controller = new AbortController();
    activeRequest.current = controller;
    const { signal } = controller;
    setRunning(true);

    function trackTask(taskId: string) {
      setUnconfirmedTaskId(null);
      setRunMessage(`正在查询盘前任务 ${taskId}`);
      pollPremarketTask(taskId, signal, (status, terminal) => {
        const label = `${formatStatus(status)}（${status}）`;
        setRunMessage(`盘前任务 ${taskId} · ${label}`);
        setRunLogs(prev => [{
          time: schedulerEventTime(new Date().toISOString()),
          type: "管线执行", content: `盘前任务 ${taskId} · ${label}`, status, duration: "—",
        }, ...prev]);
        if (terminal) {
          setRunning(false);
          void load();
        }
      }, reason => {
        setRunning(false);
        setUnconfirmedTaskId(taskId);
        setRunMessage(`状态待确认 · 盘前任务 ${taskId} · ${reason}`);
      });
    }

    if (unconfirmedTaskId) {
      trackTask(unconfirmedTaskId);
      return;
    }

    setRunMessage("启动中...");
    const startLog: RunLogEntry = {
      time: new Date().toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", second: "2-digit" }),
      type: "管线", content: "主流程启动", status: "running", duration: "—",
    };
    setRunLogs(prev => [startLog, ...prev]);

    try {
      await client.cancelQueries({ queryKey: PREFLIGHT_KEY, exact: true });
      if (signal.aborted) return;
      const checked = await refreshPreflight({ throwOnError: true });
      if (signal.aborted) return;
      const latestPreflight = checked.data;
      if (!latestPreflight) throw new Error("预检失败");

      if (!latestPreflight.can_launch) {
        const blockedMessage = `预检阻塞: ${formatPreflightBlockingReasons(latestPreflight.blocking_reasons)}`;
        setRunning(false);
        setRunMessage(blockedMessage);
        setRunLogs(prev => [{
          time: new Date().toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", second: "2-digit" }),
          type: "预检",
          content: blockedMessage,
          status: "failed",
          duration: "—",
        }, ...prev]);
        return;
      }

      const data = await fetchJson<PremarketLaunchResponse>("/api/tasks/premarket", { method: "POST", signal });
      if (signal.aborted) return;
      const runId = data.task_id;
      if (data.source_readiness_summary) {
        client.setQueryData<PremarketLaunchPreflight>(PREFLIGHT_KEY, {
          ...latestPreflight,
          source_readiness_summary: data.source_readiness_summary,
        });
      }

      if (!runId) throw new Error("无法启动管线");
      trackTask(runId);
    } catch (e) {
      if (signal.aborted) return;
      setRunning(false);
      const launchErrorDetail = parsePremarketLaunchErrorDetail(e);
      if (launchErrorDetail?.source_readiness_summary) {
        client.setQueryData<PremarketLaunchPreflight>(PREFLIGHT_KEY, (current) => ({
          force: false,
          can_launch: false,
          blocking_reasons: launchErrorDetail.blocking_reasons ?? current?.blocking_reasons ?? [],
          stale_legacy_task_ids: current?.stale_legacy_task_ids ?? [],
          active_legacy_task: launchErrorDetail.active_legacy_task ?? current?.active_legacy_task ?? null,
          active_dagster_run: launchErrorDetail.active_dagster_run ?? current?.active_dagster_run ?? null,
          dagster_check_error: launchErrorDetail.dagster_check_error ?? current?.dagster_check_error ?? null,
          source_readiness_summary: launchErrorDetail.source_readiness_summary,
        }));
      }
      setRunMessage("启动失败：具体原因已登记，请查看启动前检查结果");
    }
  }, [client, load, refreshPreflight, unconfirmedTaskId]);

  const preflightHint = useMemo(
    () => summarizePreflight(preflight, preflightError),
    [preflight, preflightError],
  );

  const canRunPipeline = useMemo(
    () => Boolean(unconfirmedTaskId) || preflight == null || preflight.can_launch,
    [preflight, unconfirmedTaskId],
  );

  const runButtonTitle = useMemo(() => {
    if (running) return "运行中";
    if (unconfirmedTaskId) return `重新查询盘前任务 ${unconfirmedTaskId}`;
    if (!preflight || preflight.can_launch) return "执行主流程运行";
    return `预检阻塞: ${formatPreflightBlockingReasons(preflight.blocking_reasons)}`;
  }, [preflight, running, unconfirmedTaskId]);

  const tradeDates = useMemo(() => {
    const dates = new Set(schedulerOverview?.trade_dates ?? []);
    for (const run of currentIndex?.runs ?? []) { if (run.tradeDate) dates.add(run.tradeDate); }
    for (const n of dagData?.nodes ?? []) { if (n.trade_date) dates.add(n.trade_date); }
    for (const run of legacyRuns) { if (run.trade_date) dates.add(run.trade_date); }
    if (dates.size === 0) return [];
    return [...dates].sort().reverse();
  }, [dagData, legacyRuns, currentIndex, schedulerOverview]);

  useEffect(() => {
    if (premarket && !runChoice && !tradeDateFilter && tradeDates.length > 0) {
      setTradeDateFilter(tradeDates[0]);
    }
  }, [premarket, runChoice, tradeDateFilter, tradeDates]);

  const dailyRuns = useMemo(() => {
    const selectedDate = tradeDateFilter || tradeDates[0] || "";
    if (!selectedDate || !schedulerOverview) return [];
    return [...legacyRuns]
      .filter((run) => run.trade_date === selectedDate)
      .sort((a, b) => {
        const ta = a.started_at ?? "";
        const tb = b.started_at ?? "";
        return tb.localeCompare(ta);
      });
  }, [schedulerOverview, legacyRuns, tradeDateFilter, tradeDates]);

  const chosenTask = dailyRuns.find(run => run.run_id === selectedRunId);
  const selectedTask = chosenTask ?? (
    selectedNodeId ? dailyRuns.find(run => matchTaskToNodeId(run, dagData?.nodes ?? []) === selectedNodeId) : null
  ) ?? dailyRuns[0] ?? null;

  const taskQuery = useQuery({
    queryKey: ["pipeline-dag", job, "task-run", selectedTask?.trade_date, selectedTask?.run_id],
    queryFn: selectedTask ? ({ signal }) => fetchRunDetail(selectedTask.run_id, signal) : skipToken,
    retry: false,
  });
  const selectedRunDetail = taskQuery.isError ? null : taskQuery.data ?? null;

  // A selected task and the job used to construct the graph can be different
  // runs. Keep the topology and positions, but use only the selected run's evidence.
  const taskNodes = useMemo(() => {
    if (!chosenTask || !dagData) return null;
    const run = selectedRunDetail?.run_id === chosenTask.run_id ? selectedRunDetail : null;
    return new Map(dagData.nodes.map(node => {
      const { events, status } = legacyNodeHistory(run, nodeStepMatcher(node));
      const spec: DagNodeSpec = {
        ...node, status, trade_date: chosenTask.trade_date,
        execution: { started_at: null, ended_at: null, duration_ms: null, retries: 0 },
        output: {
          ...node.output, fields: { task_count: events.length },
          summary: events.length ? "当前所选运行的步骤记录" : "所选运行没有该节点的执行记录",
        },
      };
      return [node.node_id, { spec, events }] as const;
    }));
  }, [chosenTask, selectedRunDetail, dagData]);
  const canvasNodes = useMemo(() => taskNodes ? rfNodes.map(node => {
    const current = taskNodes.get(node.id);
    return current ? { ...node, data: { ...node.data, node_spec: current.spec } } : node;
  }) : rfNodes, [taskNodes, rfNodes]);
  const canvasEdges = useMemo(() => taskNodes ? rfEdges.map(edge => ({
    ...edge, data: { ...edge.data, edge_status: undefined, data_contract: undefined },
  })) : rfEdges, [taskNodes, rfEdges]);

  const handleSelectRun = useCallback((runId: string) => {
    setSelectedRunId(runId);
    const task = dailyRuns.find((run) => run.run_id === runId) ?? null;
    // A premarket run spans the graph. A fuzzy stage match would open an
    // unrelated collector instead of the selected run's qualification.
    const matchedNodeId = task?.task_type === "premarket" ? null : matchTaskToNodeId(task, dagData?.nodes ?? []);
    setSelectedNodeId(matchedNodeId);
  }, [dailyRuns, dagData]);

  const stageCounts = useMemo(() => {
    const c: Record<string, number> = {};
    if (!dagData) return c;
    for (const n of dagData.nodes) c[n.type] = (c[n.type] || 0) + 1;
    return c;
  }, [dagData]);

  const summary = useMemo(() => {
    if (!dagData) return { total: 0, success: 0, failed: 0, running: 0 };
    const nodes = taskNodes ? Array.from(taskNodes.values(), entry => entry.spec) : dagData.nodes;
    return {
      total: nodes.length,
      success: nodes.filter(n => n.status === "success").length,
      failed: nodes.filter(n => n.status === "failed").length,
      running: nodes.filter(n => n.status === "running").length,
    };
  }, [dagData, taskNodes]);

  const activeTradeDate = tradeDateFilter || tradeDates[0] || "";

  const historicalRun = Boolean(
    chosenTask ||
    (runChoice && runChoice !== currentIndex?.runs[0]?.runId) ||
    (activeRun && activeRun.runId !== currentIndex?.runs[0]?.runId) ||
    (tradeDateFilter && tradeDateFilter !== tradeDates[0])
  );
  const graphNode = dagData?.nodes.find(node => node.node_id === selectedNodeId) ?? null;
  const { detail: filledNode, isLoading: detailLoading } = useNodeDetail(
    premarket && !historicalRun ? selectedNodeId : null, agentOutputs,
  );
  const matchesStep = nodeStepMatcher(graphNode);
  const selectedHistory = selectedNodeId ? taskNodes?.get(selectedNodeId) : undefined;
  const historyEvents = historicalRun
    ? selectedHistory?.events ?? (activeRunDetail?.stepEvents ?? []).filter(event => matchesStep(event.stepKey))
      .map(event => ({ ...event, message: null }))
    : undefined;
  const inspectorNode = selectedHistory?.spec ?? filledNode ?? graphNode;

  const dailyRunLogs = useMemo(() => {
    if (selectedRunDetail?.events?.length) return [];
    return runLogs;
  }, [selectedRunDetail, runLogs]);

  return (
    <ReactFlowProvider>
      <div className="finance-page-shell pipeline-dag-page-shell flex h-full min-h-0 flex-col gap-0 overflow-hidden">
        <DagAtmosphereStyles />
        <TopBar
          job={job}
          onJobChange={nextJob => {
            setSearchParams(params => { const next = new URLSearchParams(params); next.set("job", nextJob); next.delete("focus"); return next; });
            setRunChoice(""); setTradeDateFilter(""); setSelectedRunId(null);
            setSelectedNodeId(null); setHoveredNodeId(null);
          }}
          runs={currentIndex?.runs ?? []}
          activeRunId={activeRun?.runId ?? ""}
          onRunChange={id => {
            setSelectedRunId(null);
            setRunChoice(id);
            const run = currentIndex?.runs.find(item => item.runId === id);
            if (premarket) setTradeDateFilter(run?.tradeDate ?? "");
          }}
          summary={summary}
          running={running}
          recheckingAvailable={Boolean(unconfirmedTaskId)}
          preflightHint={premarket ? preflightHint : null}
          canRunPipeline={canRunPipeline}
          runButtonTitle={runButtonTitle}
          onRun={runPipeline}
          onRefresh={load}
          tradeDateFilter={tradeDateFilter}
          setTradeDateFilter={value => { setSelectedRunId(null); setRunChoice(""); setTradeDateFilter(value); }}
          tradeDates={tradeDates}
          onSaveLayout={handleSaveLayout}
          onRestoreLayout={handleRestoreLayout}
          hasSavedLayout={hasSavedLayout}
          layoutMessage={layoutMessage}
        />
        {!loading && !error && Boolean(dagsterNotice) && <p role="alert" className="px-4 py-2 text-sm text-[var(--warn)]">{dagsterNotice}</p>}
        {runQuery.error && <p role="alert" className="px-4 py-2">{runQuery.error.message}</p>}
        {taskQuery.error && <p role="alert" className="px-4 py-2">{taskQuery.error.message}</p>}
        {premarket && runMessage && (
          <div role="status" className="shrink-0 border-b border-[var(--border-faint)] px-4 py-2 text-xs text-[var(--fg-2)]">
            {runMessage}
          </div>
        )}

        <div className="flex min-h-0 flex-1 overflow-hidden">
          <div className="dag-canvas-atmosphere relative min-w-0 flex-1 overflow-hidden">
            {loading && (
              <div className="absolute inset-0 z-20 flex items-center justify-center bg-[var(--bg-panel)]/80">
                <div className="flex flex-col items-center gap-2">
                  <Loader2 size={24} className="animate-spin text-[var(--brand-gold)]" />
                  <span className="text-xs text-[var(--fg-4)]">加载流程图...</span>
                </div>
              </div>
            )}
            {error && (
              <div className="absolute inset-0 z-20 flex flex-col items-center justify-center bg-[var(--bg-panel)]/80">
                <XCircle size={28} className="mb-2 text-[var(--down)]" />
                <span className="text-sm text-[var(--fg-3)]">{error}</span>
                <button onClick={load} className="mt-3 rounded-md border border-[var(--border)] px-4 py-1.5 text-xs text-[var(--fg-3)] hover:bg-[var(--bg-hover)]">重试</button>
              </div>
            )}
            {!loading && !error && (
              <>
                <FlowCanvas
                  rfNodes={canvasNodes}
                  rfEdges={canvasEdges}
                  onNodesChange={onNodesChange}
                  onEdgesChange={onEdgesChange}
                  onNodeClick={handleNodeClick}
                  onNodeMouseEnter={handleNodeMouseEnter}
                  onNodeMouseLeave={handleNodeMouseLeave}
                  onPaneClick={handlePaneClick}
                />
                <Panel position="top-right" className="pipeline-dag-stage-panel !m-3">
                  <div className="flex items-center gap-2 text-xs uppercase tracking-[0.16em] text-[var(--fg-5)]">
                    {STAGE_ORDER.map((stage) => (
                      <div key={stage} className="flex items-center gap-1 rounded-full border border-[var(--border-faint)] bg-[var(--bg-card-inner)] px-2 py-1">
                        <span className="h-1.5 w-1.5 rounded-full" style={{ background: STAGE_COLORS[stage] }} />
                        <span>{STAGE_LABELS[stage]}</span>
                        <span className="font-mono text-[var(--fg-3)]">{stageCounts[stage] ?? 0}</span>
                      </div>
                    ))}
                  </div>
                </Panel>
              </>
            )}
          </div>

          {premarket ? <SchedulerWorkbenchPanel
            node={inspectorNode}
            nodeLoading={chosenTask ? taskQuery.isLoading : historicalRun ? runQuery.isLoading : detailLoading}
            historyEvents={historyEvents}
            onCloseNode={() => setSelectedNodeId(null)}
            onFitNode={fitSelectedNode}
            tradeDate={activeTradeDate || "最新日期"}
            tasks={dailyRuns}
            selectedRunId={selectedTask?.run_id ?? null}
            onSelectRun={handleSelectRun}
            selectedTask={selectedTask}
            detail={selectedRunDetail}
            detailLoading={taskQuery.isLoading}
            localRunLogs={dailyRunLogs}
          /> : currentIndex && <aside className="w-80 shrink-0 space-y-3 overflow-auto border-l border-[var(--border)] p-4">
            <h2 className="font-semibold">黄金永续运行记录</h2>
            {activeRun ? <>
              <p className="break-all font-mono text-xs">{activeRun.runId}</p>
              <p>{operationStatusLabel(activeRun.status)} · {formatDateTime(activeRun.createdAt)}</p>
              {activeRun.tags["dagster/schedule_name"] && <p>{activeRun.tags["dagster/schedule_name"]}</p>}
              {activeRunDetail ? <ul className="space-y-2 text-sm">{activeRunDetail.stepEvents.map((event, index) =>
                <li key={index}>{operationEventLabel(event.eventType)} · {event.stepKey}<br />{formatDateTime(event.timestamp)}</li>
              )}{!activeRunDetail.stepEvents.length && <li>暂无步骤事件</li>}</ul> : runQuery.isLoading && <p>正在读取运行详情…</p>}
            </> : <p>该作业暂无运行记录</p>}
          </aside>}
        </div>
      </div>
    </ReactFlowProvider>
  );
}

export default PipelineDagPage;
