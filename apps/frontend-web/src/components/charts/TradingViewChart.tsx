import { useEffect, useState } from "react";

const SYMBOL = "OANDA:XAUUSD";
const INTERVALS = { "5m": "5", "15m": "15", "1h": "60", "4h": "240" } as const;
const PERIODS = { "15m": "15", "1h": "60", "4h": "240" } as const;
export type ChartPeriod = keyof typeof INTERVALS;
type Theme = "light" | "dark";
const LOAD_TIMEOUT_MS = 20_000;
const readTheme = (): Theme => typeof document !== "undefined" && document.documentElement.dataset.theme === "light" ? "light" : "dark";

// The frame is an independent external view, never an input or a verified market feed.
function TradingViewFrame({ period, height, theme = "dark", fixedPeriod = false }: { period: ChartPeriod; height: number; theme?: Theme; fixedPeriod?: boolean }) {
  const [status, setStatus] = useState<"loading" | "loaded" | "slow" | "failed">("loading");
  useEffect(() => {
    const timer = window.setTimeout(() => setStatus(current => current === "loading" ? "slow" : current), LOAD_TIMEOUT_MS);
    return () => window.clearTimeout(timer);
  }, []);
  const params = new URLSearchParams({
    symbol: SYMBOL, interval: INTERVALS[period], theme, style: "1",
    locale: "zh_CN", timezone: "Asia/Shanghai", allow_symbol_change: "false",
    hide_side_toolbar: "true", save_image: "false", hidesidetoolbar: "1",
  });
  if (fixedPeriod) params.set("hide_top_toolbar", "true");
  return <div className="workbench-chart-frame" style={{ height }}>
    {status !== "loaded" && <p role="status" className="fa-muted-text workbench-chart-status">
      {status === "loading" ? "正在加载 TradingView…" : status === "failed"
        ? "TradingView 暂时无法加载，可重试或在新窗口查看。"
        : "TradingView 加载较慢，可重试或在新窗口查看。"}
    </p>}
    <iframe title={`TradingView 黄金现货 ${period}`} src={`https://www.tradingview.com/widgetembed/?${params}`}
      className="block w-full border-0 bg-[var(--bg-card)]" style={{ height: "100%" }}
      referrerPolicy="strict-origin-when-cross-origin"
      onLoad={() => setStatus(current => current === "failed" ? current : "loaded")}
      onError={() => setStatus("failed")} />
  </div>;
}

export function TradingViewChart({ height = 400, periods, period }: { height?: number; periods?: readonly ChartPeriod[]; period?: ChartPeriod }) {
  const available = periods?.length ? periods : (Object.keys(PERIODS) as ChartPeriod[]);
  const [localPeriod, setPeriod] = useState<ChartPeriod>("15m");
  const [theme, setTheme] = useState<Theme>(readTheme());
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    if (typeof document === "undefined" || typeof MutationObserver === "undefined") return;
    const sync = () => setTheme(readTheme());
    sync();
    const observer = new MutationObserver(sync);
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
    return () => observer.disconnect();
  }, []);
  const selected = period ?? (available.includes(localPeriod) ? localPeriod : available[0]);
  return <section aria-label="TradingView 黄金看盘" className="workbench-chart">
    <div className="workbench-chart-toolbar mb-2 flex flex-wrap items-center gap-x-3 gap-y-2 text-xs">
      {period === undefined && <div role="group" aria-label="看盘周期" className="v338-home-view-switch">
        {available.map(value => (
          <button key={value} type="button"
            className={selected === value ? "workbench-chart-period active" : "workbench-chart-period"}
            aria-pressed={selected === value} onClick={() => setPeriod(value)}>{value}</button>
        ))}
      </div>}
      <span className="fa-faint-text">TradingView · OANDA:XAUUSD · {selected} · 北京时间</span>
      <button type="button" className="workbench-chart-retry rounded border border-[var(--border)] px-2 py-1" onClick={() => setAttempt(value => value + 1)}>重试图表</button>
      <a href={`https://www.tradingview.com/chart/?symbol=${encodeURIComponent(SYMBOL)}&interval=${INTERVALS[selected]}`}
        target="_blank" rel="noopener noreferrer" className="fa-muted-text">在 TradingView 新窗口查看 ↗</a>
    </div>
    <TradingViewFrame key={`${selected}:${theme}:${attempt}`} period={selected} height={height} theme={theme} fixedPeriod={period !== undefined} />
    <p className="fa-faint-text workbench-chart-boundary">外部看盘独立于系统观测；图内价格和交易状态由 OANDA 提供，不代表已核验或同源实时行情，更新时间见图表。</p>
  </section>;
}
