import type { ReactNode } from "react";
import type { UseQueryResult } from "@tanstack/react-query";
import { ApiError } from "@/adapters/apiClient";
import { useSystemHealth } from "@/adapters/systemHealth";
import { DailyOperationsPanel } from "@/components/operations/DailyOperationsPanel";
import { Button, StateNotice, StatusPill, type PillTone } from "@/components/ui/primitives";
import { formatDateTime } from "@/lib/date";

const statusLabels: Record<string, [string, PillTone]> = {
  ok: ["正常", "good"], fresh: ["新鲜", "good"], not_due: ["未到期", "neutral"],
  warn: ["警告", "warn"], attention: ["需关注", "warn"], late: ["延迟", "warn"],
  critical: ["严重", "bad"], failed: ["失败", "bad"], unavailable: ["不可用", "bad"],
  unknown: ["缺核验数据", "warn"],
};

function HealthStatus({ value }: { value: string }) {
  const [label, tone] = statusLabels[value.toLowerCase()] ?? ["状态待核实", "neutral"];
  return <StatusPill tone={tone}>{label}</StatusPill>;
}

function SnapshotTime({ value }: { value: string }) {
  return <time dateTime={value} title={value} className="text-xs text-[var(--ink-muted)]">{formatDateTime(value)}</time>;
}

function ReadSection<T>({ title, query, snapshot, children }: {
  title: string; query: UseQueryResult<T>; snapshot?: boolean; children: (data: T) => ReactNode;
}) {
  const code = query.error instanceof ApiError ? query.error.status : null;
  const missing = snapshot && code === 404;
  return (
    <section className="v338-panel min-w-0 space-y-3">
      <h2 className="text-base font-semibold">{title}</h2>
      {query.isError ? <StateNotice kind={missing ? "empty" : "error"}
        title={missing ? "还没有这次巡检记录" : snapshot && code === 503 ? "监控记录暂时读不到" : "读取失败"}
        message={query.error.message} onRetry={() => void query.refetch()} />
        : query.isPending ? <StateNotice kind="loading" title="正在读取…" /> : children(query.data)}
    </section>
  );
}

const layers = { infrastructure: "基础设施", scheduler: "调度运行", data: "数据健康" } as const;

function warehouseTitle(source: string): string {
  const named: Record<string, string> = {
    cme_daily_bulletin: "CME 黄金期权日公告",
    "twelvedata_xauusd:5m": "黄金现货 5 分钟",
    "twelvedata_xauusd:15m": "黄金现货 15 分钟",
    "twelvedata_xauusd:1h": "黄金现货 1 小时",
    "twelvedata_xauusd:4h": "黄金现货 4 小时",
    "treasury_rates:DGS10": "美国国债 10 年名义收益率",
    "treasury_rates:DFII10": "美国国债 10 年实际利率",
    "fred:CPIAUCSL": "美国 CPI",
    "fred:PCEPI": "美国 PCE 物价",
    "fred:DGS10": "美国国债 10 年名义收益率（FRED）",
    "fred:DFII10": "美国国债 10 年实际利率（FRED）",
  };
  return named[source] ?? source;
}

export default function SystemHealthPage() {
  const { health, warehouse, alerts, translations } = useSystemHealth();
  return (
    <div className="finance-page-shell space-y-4">
      <header className="flex items-center justify-between">
        <h1 className="text-xl font-semibold">系统健康与数据时效</h1>
        <Button size="sm" onClick={() => { for (const query of [health, warehouse, alerts, translations]) void query.refetch(); }}>刷新</Button>
      </header>
      <DailyOperationsPanel />
      <div className="grid items-start gap-4 xl:grid-cols-2">
        <ReadSection title="系统健康快照" query={health} snapshot>{data => <>
          <div className="flex items-center gap-3"><HealthStatus value={data.status} /><SnapshotTime value={data.checked_at} /></div>
          {(Object.keys(layers) as (keyof typeof layers)[]).map(key => {
            const group = data.layers?.[key];
            return <details key={key} className="border-t border-[var(--border)] py-2">
              <summary className="cursor-pointer"><strong>{layers[key]}</strong> · {group ? <HealthStatus value={group.status} /> : "缺少分组快照"}</summary>
              <ul className="divide-y divide-[var(--border)]">{group?.checks.map((check, i) => <li key={i} className="flex items-start justify-between gap-3 py-2 text-sm">
                <div className="min-w-0 break-words"><strong>{check.source ?? check.job ?? check.unit ?? check.name}</strong>
                  <div className="text-xs text-[var(--ink-muted)]">{[check.reason, check.freshness, check.percent != null ? `${check.percent}%` : null].filter(Boolean).join(" · ")}</div>
                  {(check.checked_at || check.last_trigger) && <SnapshotTime value={(check.checked_at || check.last_trigger)!} />}
                </div><HealthStatus value={check.status} />
              </li>)}</ul>
              {group?.checks.length === 0 && <p>暂无检查项</p>}
            </details>;
          })}
        </>}</ReadSection>
        <ReadSection title="数据时效" query={warehouse} snapshot>{data => <>
          <div className="flex items-center gap-3"><HealthStatus value={data.status} /><SnapshotTime value={data.checked_at} /></div>
          {data.items?.length ? <ul className="max-h-80 divide-y divide-[var(--border)] overflow-y-auto">{data.items.map(row =>
            <li key={row.source} className="py-2 text-sm">
              <div className="flex justify-between gap-2"><span>{warehouseTitle(row.source)}</span><HealthStatus value={row.status} /></div>
              {row.reason ? <details className="mt-1 text-xs text-[var(--ink-muted)]"><summary className="cursor-pointer">核对依据</summary><p>{row.reason}</p></details> : null}
            </li>
          )}</ul> : <StateNotice kind="empty" title="这次巡检没有来源记录" />}
        </>}</ReadSection>
        <ReadSection title="Grok 最近告警" query={alerts}>{({ alerts: rows }) => rows.length
          ? <ul className="divide-y divide-[var(--border)]">{rows.map(row => <li key={row.id} className="space-y-1 py-3">
            <div className="flex flex-wrap items-center gap-2"><StatusPill tone={row.content_kind === "institutional_view" ? "info" : "neutral"}>
              {row.content_kind === "institutional_view" ? "机构观点" : "候选事件"}</StatusPill><SnapshotTime value={row.published_at} /></div>
            <a href={row.url} target="_blank" rel="noreferrer" className="font-semibold hover:underline">{row.title}</a>
            {row.publisher && <div className="text-xs text-[var(--ink-muted)]">{row.publisher}</div>}
            {row.summary && <p className="text-sm">{row.summary}</p>}
          </li>)}</ul> : <StateNotice kind="empty" title="暂无 Grok 告警" />}</ReadSection>
        <ReadSection title="待补译回执" query={translations}>{({ pending }) => pending.length
          ? <ul className="divide-y divide-[var(--border)]">{pending.map(row => <li key={row.id} className="space-y-1 py-3">
            <div><StatusPill tone="warn">待补译</StatusPill> <SnapshotTime value={row.published_at} /></div>
            <a className="block text-sm underline" href={row.url} target="_blank" rel="noreferrer">打开原文</a>
          </li>)}</ul> : <StateNotice kind="empty" title="暂无待补译回执" />}</ReadSection>
      </div>
    </div>
  );
}
