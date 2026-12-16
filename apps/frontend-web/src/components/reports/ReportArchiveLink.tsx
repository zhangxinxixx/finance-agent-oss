import type { ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import { reportsReturnTarget } from "./reportsNavigation";

/** Keep the originating list when a specialist view returns to its frozen report. */
export function ReportArchiveLink({ reportId, className, children }: {
  reportId: string;
  className?: string;
  children: ReactNode;
}) {
  const { state } = useLocation();
  return <Link to={`/reports/${encodeURIComponent(reportId)}`} className={className}
    state={{ reportsReturnTo: reportsReturnTarget(state) }}>{children}</Link>;
}
