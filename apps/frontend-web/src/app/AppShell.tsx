import { type ReactNode, useEffect, useLayoutEffect, useMemo, useState } from "react";
import { Outlet, useLocation, useMatch } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { fetchDataStatusSummary } from "@/hooks/useDataStatus";
import { reportsIndexQuery } from "@/hooks/useReports";
import { AppHeader } from "./AppHeader";
import { ContextRail } from "./ContextRail";
import { CommandPalette } from "./CommandPalette";
import { ProvenanceDialog } from "./ProvenanceDialog";

export interface AppShellOutletContext {
  setHeaderContent: (content: ReactNode | null) => void;
}

/** Root v3.3.8 layout shell wrapping sticky header, collapsible context rail, and main stage. */
export function AppShell() {
  const location = useLocation();
  const [headerContent, setHeaderContent] = useState<ReactNode | null>(null);
  const [cmdOpen, setCmdOpen] = useState(false);
  const [provenanceOpen, setProvenanceOpen] = useState(false);

  const outletContext = useMemo<AppShellOutletContext>(() => ({ setHeaderContent }), []);

  const onReportList = Boolean(useMatch("/reports"));
  const onReportDetail = useMatch("/reports/:reportId");
  const onReportDraft = useMatch("/reports/drafts/:taskId");
  const params = new URLSearchParams(location.search);
  const readingArchive = Boolean(onReportDetail || onReportDraft)
    || params.has("report_id") || params.has("policy_at") || params.has("result_id") || params.has("snapshot_id")
    || params.get("mode") === "frozen_research" || Boolean(location.state?.frozenGoldReport || location.state?.goldWorkspaceResult);

  const listIndex = useQuery({ ...reportsIndexQuery(onReportList), enabled: onReportList, subscribed: onReportList });
  const dataStatusQuery = useQuery({
    queryKey: ["data-status-summary"],
    queryFn: fetchDataStatusSummary,
    enabled: !onReportList || listIndex.isFetched || provenanceOpen,
    refetchInterval: 30_000,
  });

  useEffect(() => {
    setHeaderContent(null);
  }, [location.pathname]);

  useEffect(() => {
    if ("scrollRestoration" in window.history) window.history.scrollRestoration = "manual";
  }, []);

  useLayoutEffect(() => {
    const reveal = () => {
      const id = location.hash.startsWith("#") ? decodeURIComponent(location.hash.slice(1)) : "";
      const target = id ? document.getElementById(id) : null;
      if (target) {
        target.scrollIntoView({ block: "start", behavior: "auto" });
        return;
      }
      window.scrollTo({ top: 0, left: 0, behavior: "auto" });
      document.documentElement.scrollTop = 0;
      document.body.scrollTop = 0;
    };
    reveal();
    const timer = window.setTimeout(reveal, 0);
    return () => window.clearTimeout(timer);
  }, [location.pathname, location.hash, location.key]);

  return (
    <div className="v338-root min-h-screen flex flex-col">
      <a className="v338-skip-link" href="#workbench-main">
        跳转到主要内容
      </a>

      <AppHeader
        dataStatus={dataStatusQuery.data}
        isStatusLoading={dataStatusQuery.isPending}
        isStatusError={dataStatusQuery.isError}
        onOpenCmd={() => setCmdOpen(true)}
        onOpenProvenance={() => setProvenanceOpen(true)}
      />

      <ContextRail
        readingArchive={readingArchive}
        data={dataStatusQuery.data}
        isLoading={dataStatusQuery.isPending}
        isError={dataStatusQuery.isError}
        onRetry={() => {
          void dataStatusQuery.refetch();
        }}
      />

      {headerContent ? <div className="v338-context-slot">{headerContent}</div> : null}

      <main id="workbench-main" className="v338-main-stage w-full flex-1" tabIndex={-1}>
        <Outlet context={outletContext} />
      </main>

      <CommandPalette open={cmdOpen} onOpenChange={setCmdOpen} />
      <ProvenanceDialog
        open={provenanceOpen}
        onOpenChange={setProvenanceOpen}
        dataStatus={dataStatusQuery.data}
        isError={dataStatusQuery.isError}
      />
    </div>
  );
}
