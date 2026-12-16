import { ModalDialog, StatusPill } from "@/components/ui/primitives";
import type { DataStatusSummary } from "@/types/dashboard";

/** Displays live backend provenance metadata and research/execution safety boundaries. */
export function ProvenanceDialog({
  open,
  onOpenChange,
  dataStatus,
  isError,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  dataStatus?: DataStatusSummary;
  isError: boolean;
}) {
  return (
    <ModalDialog
      open={open}
      onOpenChange={onOpenChange}
      title="数据状态"
      description="行情、研究和期权结构都来自已经保存的结果。"
    >
      <div className="flex flex-wrap items-center gap-2">
        <StatusPill tone={isError ? "bad" : dataStatus?.overall_status === "LIVE" ? "good" : "warn"}>
          {isError ? "连接异常" : dataStatus?.overall_status === "LIVE" ? "数据已连接" : dataStatus?.overall_status === "PARTIAL" ? "部分数据可用" : dataStatus?.overall_status === "MOCK" ? "模拟样本" : dataStatus?.overall_status === "UNAVAILABLE" ? "暂时读不到" : "正在读取"}
        </StatusPill>
        {dataStatus?.data_date ? (
          <StatusPill>数据日 {dataStatus.data_date}</StatusPill>
        ) : null}
      </div>

      <div className="rounded-[var(--radius-md)] bg-[var(--bg-subtle)] p-3 text-[12.5px] space-y-1.5">
        <p>缺了或过期的数据会标明，不会用 0 填上。</p>
        <p>历史回放和情景试算不会变成下单。</p>
      </div>

      {dataStatus?.sources.length ? (
        <div>
          <h3 className="text-[12.5px] font-semibold text-[var(--ink-1)] mb-1.5">各来源现在的状态</h3>
          <div className="v338-table-wrap">
            <table className="v338-table">
              <thead>
                <tr>
                  <th>数据源</th>
                  <th>状态</th>
                  <th>来源类型</th>
                  <th>说明</th>
                </tr>
              </thead>
              <tbody>
                {dataStatus.sources.map((src) => (
                  <tr key={src.name}>
                    <td className="font-mono">{src.name}</td>
                    <td>{src.status}</td>
                    <td>{src.source}</td>
                    <td>{src.label}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : null}
    </ModalDialog>
  );
}
