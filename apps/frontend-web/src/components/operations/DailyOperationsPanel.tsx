import { useState } from "react";
import { Link } from "react-router-dom";
import { ApiError } from "@/adapters/apiClient";
import { useDailyOperations } from "@/adapters/systemHealth";
import { CmeBulletinInterest } from "@/components/cme-options/CmeBulletinInterest";
import { Button, StateNotice, StatusPill, type PillTone } from "@/components/ui/primitives";

const statusText: Record<string, [string, PillTone]> = {
  ready: ["已核验", "good"], partial: ["部分可用", "warn"], blocked: ["受阻", "bad"], failed: ["失败", "bad"],
  running: ["运行中", "info"], missing: ["到点未见产物", "warn"], disabled: ["已停用", "neutral"],
  not_due: ["未到期", "neutral"], idle: ["已检查 · 无新增", "neutral"], no_output: ["暂无当日产物", "neutral"],
  stale: ["已陈旧", "warn"], unknown: ["待核实", "warn"],
};
const schedules: Record<string, string> = { RUNNING: "调度开启", STOPPED: "调度停用", UNKNOWN: "调度待核" };
const runs: Record<string, string> = {
  success: "成功", partial_success: "部分成功", failed: "失败", blocked: "受阻", running: "执行中",
  pending: "排队", cancelled: "已取消", degraded: "降级", stale: "已陈旧",
};
const alerts = new Set(["partial", "failed", "blocked", "missing", "stale", "unknown", "disabled"]);
const today = () => new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Shanghai" }).format(new Date());
const time = (stamp: string) => new Intl.DateTimeFormat("zh-CN", {
  timeZone: "Asia/Shanghai", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
}).format(new Date(stamp));

export function DailyOperationsPanel() {
  const [pickedDay, setDay] = useState<string | null>(null);
  const [group, setGroup] = useState("全部");
  const [issuesOnly, setIssuesOnly] = useState(false);
  const day = pickedDay ?? today();
  const query = useDailyOperations(day);
  const data = query.data?.day === day ? query.data : undefined;
  const groups = [...new Set(data?.items.map(row => row.group))];
  const items = data?.items.filter(row => (group === "全部" || row.group === group) && (!issuesOnly || alerts.has(row.status))) ?? [];
  const missing = query.error instanceof ApiError && query.error.status === 404;
  return <section className="v338-panel min-w-0 space-y-3" aria-label="每日功能运行">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div>
        <h2 className="text-lg font-semibold">每日功能运行</h2>
        {data && <p className="mt-1 text-xs text-[var(--ink-muted)]">
          {data.observation === "archived" ? "当日最后一次巡检" : "最近巡检"} {time(data.checked_at)} 北京时间
          {" · "}{data.items.length} 项
        </p>}
      </div>
      <div className="flex items-center gap-2">
        <label className="flex items-center gap-2 text-sm">业务日期
          <input aria-label="业务日期" type="date" value={day} max={today()}
            className="rounded border border-[var(--border)] bg-transparent px-2 py-1"
            onChange={e => { if (e.target.value) setDay(e.target.value); }} />
        </label>
        {pickedDay && <Button size="sm" onClick={() => setDay(null)}>今日</Button>}
        <Button size="sm" disabled={query.isFetching} onClick={() => void query.refetch()}>刷新巡检记录</Button>
      </div>
    </div>
    {query.isPending && <StateNotice kind="loading" title="正在读取当日巡检" />}
    {query.isError && <StateNotice kind={missing ? "empty" : "error"}
      title={missing ? "这一天还没有巡检记录" : "每日巡检读取失败"} />}
    {data && <>
      {data.observation === "stale" && <div role="status"><StatusPill tone="warn">巡检已超过两小时，以下为上次观测</StatusPill></div>}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap gap-1" role="group" aria-label="功能分类">
          {["全部", ...groups].map(item => <button type="button" key={item} aria-pressed={item === group}
            className="rounded px-2.5 py-1 text-sm text-[var(--ink-muted)] aria-pressed:bg-[var(--surface-raised)] aria-pressed:font-semibold aria-pressed:text-[var(--ink-1)]"
            onClick={() => setGroup(item)}>{item}</button>)}
        </div>
        <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={issuesOnly}
          onChange={e => setIssuesOnly(e.target.checked)} />仅看需关注</label>
      </div>
      {group === "期权" && !issuesOnly && data.cme_open_interest && <CmeBulletinInterest data={data.cme_open_interest} />}
      <div className="overflow-x-auto"><table className="w-full border-collapse text-left text-sm">
        <thead className="border-y border-[var(--border)] text-xs text-[var(--ink-muted)]">
          <tr>{["功能", "执行安排（北京时间，另注除外）", "交付状态", "本期结果", "证据时间"].map(h =>
            <th key={h} scope="col" className="px-2 py-2 font-medium">{h}</th>)}</tr>
        </thead>
        <tbody>{items.map(row => {
          const [label, tone] = statusText[row.status] ?? statusText.unknown;
          return <tr key={row.id} className="border-b border-[var(--border)] align-top">
            <th scope="row" className="whitespace-nowrap px-2 py-2 font-semibold"><Link className="hover:underline" to={row.href}>{row.label}</Link></th>
            <td className="px-2 py-2"><div>{row.cadence}</div>{row.schedule && <small className="text-[var(--ink-muted)]">{schedules[row.schedule] ?? row.schedule}</small>}</td>
            <td className="whitespace-nowrap px-2 py-2"><StatusPill tone={tone}>{label}</StatusPill></td>
            <td className="max-w-xl px-2 py-2"><div>{row.detail}</div>
              {row.run_state && !row.diagnostic ? <div className="mt-0.5 text-xs text-[var(--ink-muted)]">关联任务 · {runs[row.run_state] ?? "状态待核"}</div> : null}
              {row.diagnostic ? <details className="mt-0.5 text-xs text-[var(--ink-muted)]">
                <summary className="cursor-pointer">排障详情</summary>
                <p>{row.diagnostic}</p>
                {row.run_state ? <p>关联任务 · {runs[row.run_state] ?? "状态待核"}</p> : null}
              </details> : null}
            </td>
            <td className="whitespace-nowrap px-2 py-2 tabular-nums">{row.observed_at ? <time dateTime={row.observed_at}>{time(row.observed_at)}</time> : "—"}</td>
          </tr>;
        })}</tbody>
      </table></div>
      {!items.length && <StateNotice kind="empty" title="当前筛选下没有记录" />}
    </>}
  </section>;
}
