import { useQuery } from "@tanstack/react-query";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { fetchSavedFedWatch } from "@/adapters/macroDetail";
import { ErrorState } from "@/components/shared/ErrorState";
import { FAEmptyState } from "@/components/shared/FAEmptyState";
import { MarketSectionNav } from "./MarketSectionNav";
import { FedWatchDistributionPanel, FedWatchRatePathChart } from "./FedWatchVisuals";
import { formatFedWatchBjt } from "./fedwatchFormat";

export function SavedFedWatchPanel({ snapshotId, resultAsOf, meeting }: {
  snapshotId: string | null; resultAsOf: string | null; meeting: string | null;
}) {
  const location = useLocation();
  const navigate = useNavigate();
  function setMeeting(date: string) {
    const params = new URLSearchParams(location.search);
    params.set("meeting", date);
    navigate({ pathname: location.pathname, search: params.toString(), hash: location.hash },
      { replace: true, state: location.state });
  }
  const read = useQuery({
    queryKey: ["fedwatch", "archive", snapshotId, resultAsOf],
    queryFn: ({ signal }) => fetchSavedFedWatch(snapshotId!, resultAsOf!, signal),
    enabled: Boolean(snapshotId && resultAsOf),
    retry: false,
  });
  const snapshot = read.data;
  const selected = meeting ?? snapshot?.meetings[0]?.meeting_date;
  const rates = new URLSearchParams({ section: "policy" });
  if (snapshotId) rates.set("policy_at", snapshotId);
  if (selected) rates.set("meeting", selected);
  return <section aria-label="历史政策快照" className="finance-page-shell market-monitor-page-shell">
    <header className="v338-page-head">
      <div><h1 className="fa-page-title">FedWatch 历史会议分布</h1>
        {snapshot && <p>结果归档 {formatFedWatchBjt(snapshot.result_as_of)} · 来源时点 {formatFedWatchBjt(snapshot.source_as_of)}</p>}
      </div>
      <Link className="v338-btn v338-btn-sm" to={`/rates-dollar?${rates}`}>返回利率传导</Link>
    </header>
    <MarketSectionNav active="market-policy" />
    {read.isError ? <ErrorState title="政策快照读取失败" message={read.error.message} onRetry={() => void read.refetch()} /> : snapshot ? (
      selected && snapshot.meetings.some(row => row.meeting_date === selected) ?
        <section aria-label="所选快照的会议定价" className="fedwatch-viz-grid">
          <FedWatchRatePathChart meetings={snapshot.meetings} officialPolicy={snapshot.current_target_range}
            selectedMeetingDate={selected} onSelectMeeting={setMeeting} />
          <FedWatchDistributionPanel meetings={snapshot.meetings} officialPolicy={snapshot.current_target_range}
            selectedMeetingDate={selected} onSelectMeeting={setMeeting} />
        </section> : <FAEmptyState title="所选会议未归档" description="该快照未提供可核对的会议分布。" />
    ) : snapshotId && resultAsOf && read.isPending ? <p role="status">正在读取所选政策快照…</p> :
      <FAEmptyState title="所选政策快照不可用" description="未找到与快照标识和归档时点相符的记录。" />}
    <div className="market-sub-footer-links"><Link className="market-rail-link" to="/market-monitor#market-policy">查看最新政策预期</Link></div>
  </section>;
}
