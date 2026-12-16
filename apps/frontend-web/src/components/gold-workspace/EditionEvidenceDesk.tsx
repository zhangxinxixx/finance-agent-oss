import { lazy, Suspense } from "react";
import type { GoldWorkspace } from "@/types/gold-workspace";
import { EditionFlowEvidence } from "./EditionFlowEvidence";
import { EditionEvidenceRead } from "./EditionEvidenceRead";
import { ResearchDetails } from "@/components/shared/ResearchDetails";
import "@/styles/edition-evidence.css";

const RateEvidence = lazy(() => import("./EditionRateEvidence").then(module => ({ default: module.EditionRateEvidence })));

const rateKeys = new Set(["US03M", "US02Y", "US05Y", "US10Y", "US30Y", "REAL5Y", "REAL10Y", "REAL30Y", "BREAKEVEN_10Y", "DXY", "XAUUSD_DAILY"]);

/** Quantitative evidence belongs to the selected factor dossier. */
export function EditionEvidenceDesk({ report, funds }: { report: GoldWorkspace["research"]; funds: boolean }) {
  if (funds) return <section aria-label="资金与持仓"><EditionEvidenceRead report={report}>{e =>
    <EditionFlowEvidence evidence={e} />}</EditionEvidenceRead></section>;
  return <ResearchDetails label="查看美债收益率曲线与黄金同窗核对" className="analysis-panel">
    <EditionEvidenceRead report={report}>{e =>
      <Suspense fallback={<p role="status">正在载入利率图…</p>}>
        <RateEvidence metrics={e.metrics.filter(m => rateKeys.has(m.key))} asOf={report.as_of!} />
      </Suspense>}</EditionEvidenceRead>
  </ResearchDetails>;
}
