import type { GoldWorkspace } from "@/types/gold-workspace";

export const RESEARCH_READ_TIMEOUT_MESSAGE = "研究读取超时，尚未确认是否已有研究结果。请重新读取；无需因此重新生成分析。";

export function WorkspaceReadNotice({ data, retry, loading = false }: {
  data: GoldWorkspace; retry?: () => void; loading?: boolean;
}) {
  const labels = { quotes: "行情", macro: "宏观证据", research: "研究", options: "CME参考结构" };
  const timedOut = (Object.keys(labels) as Array<keyof typeof labels>).filter(key => data.read_status?.[key] === "timeout");
  if (!timedOut.length) return null;
  return <div className="gold-notice fa-card" role="status" aria-live="polite" aria-label="工作台读取超时">
    <strong className="fa-card-title">{timedOut.map(key => labels[key]).join("、")}读取超时</strong>
    <p className="fa-body-text">{loading ? "正在重新读取。" : "本次未核验这些来源，已返回的其他证据仍可查看。"}</p>
    {timedOut.includes("research") ? <p className="fa-body-text">{RESEARCH_READ_TIMEOUT_MESSAGE}</p> : null}
    {timedOut.includes("options") ? <p className="fa-body-text">CME参考结构暂未读取完成，不能据此判断不存在期权快照。可重试，或进入期权页选择已有交易日。</p> : null}
    {retry ? <button type="button" className="gold-secondary-button" disabled={loading} onClick={retry}>重新读取超时来源</button> : null}
  </div>;
}
