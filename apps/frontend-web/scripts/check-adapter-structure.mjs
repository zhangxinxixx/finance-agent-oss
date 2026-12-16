import assert from "node:assert/strict";
import { loader } from "./strategy-test-harness.mjs";

// Load the public surface with network access disabled. Internal helpers may change.
const api = loader()("./adapters/apiClient");
const load = loader({ "@/adapters/apiClient": api, "./apiClient": api });
const adapters = {
  knowledge: ["fetchKnowledgeView"],
  eventFlow: [
    "fetchEventFlowView", "fetchEventFlowOverviewView", "fetchEventFlowEventImpact",
    "fetchEventFlowMarketReaction", "fetchEventFlowReportInputsView", "linkEventFlowBrief",
    "ignoreEventFlowBrief", "reviewEventFlowEvent", "includeEventFlowReportInput",
    "excludeEventFlowReportInput",
  ],
  settings: [
    "fetchSettingsData", "fetchSettingsHistory", "updateSettingsPreferences", "updateSettingsSource",
    "resetSettingsPreferences", "resetSettingsSource", "updateSettingsSecret", "resetSettingsSecret",
    "rollbackSettingsEvent", "sourceStatusTone",
  ],
};
for (const [module, names] of Object.entries(adapters)) {
  const adapter = load("@/adapters/" + module);
  for (const name of names) assert.equal(typeof adapter[name], "function", module + "." + name);
}
assert.equal(typeof api.fetchJson, "function");
assert.equal(new api.ApiError("unavailable", { status: 503 }).status, 503);
