import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = dirname(fileURLToPath(import.meta.url));

function source(relativePath) {
  return readFileSync(join(__dirname, "..", relativePath), "utf8");
}

const meta = source("src/components/reports/reportListMeta.ts");
const model = source("src/components/reports/reportsPageModel.ts");
const reportsPage = source("src/pages/ReportsPage.tsx");
const centerView = source("src/features/reports/ReportsCenterView.tsx");
const detail = source("src/components/reports/ReportDetailSections.tsx");
const types = source("src/types/reports.ts");
const adapter = source("src/adapters/reports.ts");

for (const reportType of ["observation_report", "observation_strategy_card"]) {
  assert.match(meta, new RegExp(`"${reportType}"`), `${reportType} must be supported by the report center`);
}

assert.match(meta, /function isObservationReport/, "observation reports need an explicit observation classifier");
assert.match(meta, /待复核 · 不可发布/, "observation reports must remain visibly non-publishable");
assert.match(model, /getReportListStatus\(item\)\.key/, "status filtering must distinguish observation from published reports");
assert.match(reportsPage, /<ReportsCenterView/, "reports page must render the v3.3.8 ReportsCenterView");
assert.match(centerView, /getReportListStatus\(item\)/, "reports center view must render the report lifecycle status");
assert.match(centerView, /statusMeta\.label/, "each archive row shows the short reading status");
assert.doesNotMatch(centerView, /statusMeta\.description/, "the long qualification chain stays off the report list");
assert.match(detail, /authority === "observation_only"/, "detail view must preserve observation-only authority");
assert.match(detail, /getReportDetailStatus\(data\)/, "detail view must project publication permission with the shared report semantics");
assert.match(detail, /qualification\.label/, "detail view shows the short reading status");
assert.doesNotMatch(detail, /qualification\.description/, "the long qualification chain stays off the report header");
assert.match(types, /publish_allowed\?: boolean \| null/, "report index type must retain publication authority");
assert.match(types, /report_identity\?: ReportIdentityView/, "report detail type must retain observation identity");
assert.match(adapter, /report_identity: detail\.report_identity/, "report detail adapter must retain observation identity");

console.log("Reports page observation/version contract OK");
