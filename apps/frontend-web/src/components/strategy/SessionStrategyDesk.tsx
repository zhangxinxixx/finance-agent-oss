import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { ApiError } from "@/adapters/apiClient";
import { fetchSessionStrategy } from "@/adapters/sessionStrategy";
import { SessionPaChart } from "./SessionPaChart";

export function SessionStrategyDesk({ reportId }: { reportId: string | null }) {
  const { data, isPending, error, isFetching, refetch } = useQuery({
    queryKey: ["session-pa", "XAUUSD", reportId],
    queryFn: ({ signal }) => fetchSessionStrategy(reportId, signal),
    refetchInterval: query => reportId !== null && query.state.data?.historical ? false : 60_000,
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: "always",
    retry: false,
  });
  const missing = error instanceof ApiError && error.status === 404;
  return <section className="spa-desk" aria-label="黄金日内短线">
    <header>
      <h2>多周期 PA 与短线策略</h2>
      {data && !error && <span>交易日 {data.trade_date}</span>}
      <div className="spa-actions">
        {reportId !== null && <Link to="/strategy">返回最新短线</Link>}
        {data && !error && <Link to={"/reports/" + encodeURIComponent(data.report_id)}
          title={data.report_title}>查看本期综合研判 →</Link>}
        <button type="button" onClick={() => void refetch()} disabled={isFetching}>刷新</button>
      </div>
    </header>
    {isPending ? <p role="status">正在读取已收盘行情和短线预案…</p>
      : error ? <p role="alert">{missing ? "本期没有可核验的短线策略。" : "短线策略读取失败，请刷新重试。"}</p>
      : !data ? <p role="status">等待当日早报和期权公报齐备后生成短线预案。</p>
      : <SessionPaChart key={data.report_id} data={data} />}
    {data && !error && <footer>
      <span>图表每 5 分钟更新，策略每 15 分钟复核，整点复核方向。仅供研究。</span>
      <span>研判截止 {data.report_cutoff.slice(5, 16).replace("T", " ")} · 策略快照 {data.revision.slice(0, 10)}</span>
    </footer>}
  </section>;
}
