import type { Call, PipelineDay, ScheduledRun, Task } from "@/adapters/dailyPipeline";
import type { DailyOperation } from "@/adapters/systemHealth";
import { chains, type Chain } from "./catalog";

export const nodeIndex = new Map(chains.map(row => [row.id, row]));
export const connections = chains.flatMap(to => to.from.map(from => ({ source: from, target: to.id })));

export function relatedNodes(id: string) {
  const result = new Set([id]);
  // Traverse each direction independently. A sibling sharing one source is not a descendant.
  for (const upstream of [true, false]) {
    const frontier = [id];
    while (frontier.length) {
      const cursor = frontier.pop();
      for (const edge of connections) {
        const here = upstream ? edge.target : edge.source;
        const next = upstream ? edge.source : edge.target;
        if (here === cursor && !result.has(next)) { result.add(next); frontier.push(next); }
      }
    }
  }
  return result;
}

const labels: Record<string, string> = {
  ready: "已核验", partial: "部分可用", blocked: "受阻", failed: "失败", failure: "失败", running: "运行中",
  not_due: "未到期", missing: "到期未交付", no_output: "暂无产物", stale: "陈旧", idle: "无新增", disabled: "停用",
  success: "成功", partial_success: "部分成功", skipped: "跳过", cancelled: "已取消", canceled: "已取消",
  pending: "等待", queued: "排队", started: "运行中", degraded: "降级", unknown: "待核",
};
export function stateLabel(state: string) { return labels[state.toLowerCase()] ?? state; }
export function tone(state: string) {
  switch (state.toLowerCase()) {
    case "failed": case "failure": case "blocked": case "missing": return "bad";
    case "partial": case "partial_success": case "degraded": case "stale": return "warn";
    case "success": case "ready": return "good";
    default: return "normal";
  }
}

const prompts: Record<string, [string, string]> = {
  gold_macro_weekly: ["黄金宏观周报", "结合本周收盘、宏观背景和周末消息，提出周一开盘后需要检验的判断。"],
  market_risk_weekly: ["市场风险周报", "核对信用利差、政策与流动性证据，归档每周市场风险研究稿。"],
  "settings.report_model.nonstreaming_check": ["非流式连接测试", "检查能否以非流式请求返回指定的四个字符，不执行市场分析。"],
  "settings.report_model.connectivity_check": ["模型连通性测试", "检查模型是否能返回指定的成功标识，不生成金融结论。"],
  "adaptive_research.plan": ["研究规划", "依据本轮证据确定需要解释的市场矛盾、候选主线和待补数据，避免沿用旧结论。"],
  "adaptive_research.evidence_reviewer": ["证据复核", "逐条检查解释能否被独立观测支持，标出缺口与相反证据。"],
  "research_synthesis.enrich_research_coordinator": ["综合主笔", "解释市场在交易什么、变化原因、竞争解释和改判条件，用给定证据写成中文研究。"],
  macro_causal_reviewer: ["因果复核", "审查因果关系、证据时点和数字口径，区分观测、推断与未得到验证的解释。"],
  "news_refresh.gold_flash_editor": ["黄金快讯编辑", "从候选中挑选与黄金相关的新增事实，保留来源编号，解释传导、反向因素及可核验的后续变化。"],
  "options.invoke_options_llm": ["黄金期权分析", "以 CME / COMEX 黄金期权结构分析师身份，按给定材料输出 Markdown 研究正文。"],
  xauusd_structure_research: ["结构事件解读", "解释已检测的现货事件，不授予交易资格或改写策略、日结和期货坐标。"],
  "gold_macro_daily.macro_lead_revision": ["主线修订", "按复核意见调整报告开头的核心判断，保留原始时点和证据。"],
  "gold_macro_daily.structure_revision": ["结构修订", "核对价格结构、情景和改判条件的表达。"],
  "gold_macro_daily.context_revision": ["背景修订", "只调整指定研究背景的论据和措辞。"],
  "gold_macro_daily.reader_revision": ["读者版修订", "按研究原有事实、时间和判断改写读者正文，输出指定字段。"],
  "gold_macro_daily.reader_edit": ["精读版编辑", "将已完成的研究整理成网页精读版，区分观察、推论与条件。"],
  "gold_macro_daily.complete_remaining_sections": ["补写章节", "基于同版材料补齐缺失的报告章节，核查结论与反证。"],
  "gold_macro_daily.edit_disputed_channel": ["争议修订", "只修正已定位的研究表述，保留事实与数据截止时间。"],
};
export function roleFor(caller: string) { return prompts[caller]?.[0] ?? caller; }
export function instructionFor(caller: string) { return prompts[caller]?.[1]; }

export function callNode(c: Call) {
  if (c.kind === "gold_macro_daily_manual") return "manual";
  if (c.kind === "gold_macro_daily_noon" || c.kind === "gold_macro_weekly" || c.kind === "market_risk_weekly") return "report";
  if (c.kind === "premarket") return "premarket";
  if (c.caller === "news_refresh.gold_flash_editor") return "flash";
  if (c.caller === "options.invoke_options_llm") return "optionText";
  if (c.caller === "xauusd_structure_research") return "structure";
  return null;
}
export function clockNode(name: string) {
  return chains.find(node => node.clocks?.some(value => value.endsWith("@") ? name.startsWith(value) : value === name));
}
export function taskNode(task: Task) {
  return chains.find(node => node.kinds?.some(kind => kind === task.kind || kind === task.name));
}
export function scheduleNode(run: ScheduledRun) {
  if (run.schedule) return clockNode(run.schedule);
  const jobs: Record<string, string> = {
    premarket_job: "premarket", news_refresh_job: "collectNews", gold_macro_daily_job: "report", gold_macro_weekly_job: "report", market_risk_weekly_job: "report",
    daily_yields_refresh_job: "macro", fomc_brief_job: "events", intraday_plan_batch_job: "plan", data_quality_monitor_job: "health",
  };
  return nodeIndex.get(jobs[run.job]);
}
export function evidenceFor(node: Chain, day?: PipelineDay, calls?: Call[], results?: DailyOperation[]) {
  const priority = (status: string) => ({ bad: 0, warn: 1, normal: 2, good: 3 })[tone(status)];
  const items = (results?.filter(r => node.evidence?.includes(r.id)) ?? [])
    .sort((a,b) => priority(a.status) - priority(b.status));
  const tasks = day?.tasks.filter(r => taskNode(r) === node) ?? [];
  const runs = day?.dagster?.runs.filter(r => scheduleNode(r) === node) ?? [];
  const models = calls?.filter(c => callNode(c) === node.id) ?? [];
  const clocks = day?.dagster?.clocks.filter(c => clockNode(c.name) === node) ?? [];
  const timers = day?.timers?.filter(t => clockNode(t.name) === node) ?? [];
  return { items, tasks, runs, models, clocks, timers };
}
export type Evidence = ReturnType<typeof evidenceFor>;
export function flagFor(info: Evidence): { label: string; state: string } | undefined {
  const scheduled = info.runs.filter(run => run.schedule);
  const failed = scheduled.filter(run => tone(run.status) === "bad").length;
  if (failed) return { state: failed === scheduled.length ? "failed" : "partial", label: `调度 ${failed}/${scheduled.length} 失败` };
  const item = info.items.find(entry => entry.status !== "not_due") ?? info.items[0];
  if (item) return { label: stateLabel(item.status), state: item.status };
  if (info.models.length) return { label: `${info.models.length} 次调用`, state: "normal" };
  if (info.runs.length) return { label: `${info.runs.length} 次运行`, state: "normal" };
  if (info.tasks.length) return { label: `${info.tasks.length} 条记录`, state: "normal" };
}

export { beijingDay } from "@/lib/date";
export function stamp(value?: string | null) {
  if (!value) return "未记录";
  return new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", month:"2-digit", day:"2-digit",
    hour: "2-digit", minute:"2-digit", hourCycle:"h23" }).format(new Date(value));
}

const schedules: Record<string,string> = {
  data_quality_monitor_daily: "盘前数据质量", fomc_brief_watch: "FOMC 公告检查",
  gold_macro_daily_weekday_noon: "黄金宏观早报", gold_macro_weekly_sunday: "黄金宏观周报", intraday_asia_open_schedule: "亚洲开盘计划",
  market_risk_weekly_sunday: "市场风险周报",
  intraday_europe_pre_schedule: "欧洲盘前计划", intraday_ny_pre_schedule: "纽约盘前计划",
  intraday_ny_morning_review_schedule: "纽约晨间复核", news_refresh_4h: "新闻与快讯更新",
  premarket_daily: "盘前综合研判", daily_yields_refresh_schedule: "美债日频利率",
  "finance-agent-market-refresh.timer": "现货采集与收盘巡检",
  "finance-agent-market-history-recovery.timer":"历史行情补缺",
  "finance-agent-cme-refresh.timer":"CME 公报与后续任务",
  "source-health-snapshot.timer":"来源健康快照",
  "warehouse-freshness.timer":"仓库时效检查",
  "finance-agent-system-monitor.timer":"系统巡检",
};
export function scheduleName(name: string) {
  return schedules[name] ?? clockNode(name)?.title ?? name;
}
export function displaySlots(slots:string[]) {
  if (!slots.length) return "所选日无计划触发";
  if (slots.length <= 8) return slots.join("　");
  return `${slots[0]} 至 ${slots[slots.length-1]} · 共 ${slots.length} 个检查时点`;
}
