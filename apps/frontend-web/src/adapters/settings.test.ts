import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  fetchSettingsData,
  fetchSettingsHistory,
  updateSettingsPreferences,
  updateReportModel,
  updateSettingsSource,
} from "./settings";

const request = vi.fn<typeof fetch>();

describe("Settings adapter", () => {
  beforeEach(() => {
    request.mockReset();
    vi.stubGlobal("fetch", request);
  });
  afterEach(() => vi.unstubAllGlobals());

  it("reads preferences, connection status and the API-provided masked value", async () => {
    request.mockResolvedValueOnce(Response.json({
      status: "available", source: "api",
      preferences: [{ key: "language", label: "语言", value: "zh-CN", options: ["zh-CN", "en-US"] }],
      sources: [
        { id: "fred", status: "CONNECTED", api_key_masked: "************1234", secret_configured: true },
        { id: "jin10_mcp", status: "UNKNOWN", secret_configured: false },
      ],
      global_config: [{ label: "语言", value: "zh-CN" }],
      system_info: [{ label: "时区", value: "Asia/Shanghai" }],
    }));
    const result = await fetchSettingsData();
    expect(request.mock.calls[0][0]).toMatch(/\/api\/settings\/status$/);
    expect(result).toMatchObject({
      status: "available", source: "api", preferences: [{ key: "language", value: "zh-CN" }],
      sources: [
        { id: "fred", status: "CONNECTED", apiKeyMasked: "************1234", secretConfigured: true },
        { id: "jin10_mcp", status: "UNKNOWN", apiKeyMasked: null, secretConfigured: false },
      ],
      globalConfig: [{ value: "zh-CN" }], systemInfo: [{ value: "Asia/Shanghai" }],
    });
  });

  it("keeps missing data unavailable", async () => {
    request.mockResolvedValueOnce(Response.json({ status: "unavailable" }));
    expect(await fetchSettingsData()).toMatchObject({ status: "unavailable", preferences: [], sources: [] });
  });

  it("round-trips the report model and effort together and checks the write receipt", async () => {
    const selection = { model: "gpt-6.3-astra", reasoning_effort: "xhigh" };
    request.mockResolvedValueOnce(Response.json({ report_model: { selection } }))
      .mockResolvedValueOnce(Response.json({ status: "accepted", updated_keys: ["global.report_model"] }))
      .mockResolvedValueOnce(Response.json({ status: "accepted", updated_keys: [] }));
    expect((await fetchSettingsData()).reportModel?.selection).toEqual(selection);
    await updateReportModel(selection);
    const [path, init] = request.mock.calls[1];
    expect(path).toMatch(/\/api\/settings\/report-model$/);
    expect(JSON.parse(String(init?.body))).toMatchObject({ selection, actor: "workbench_operator" });
    await expect(updateReportModel(selection)).rejects.toThrow(/未确认保存/);
  });

  it("passes history filters and reads the audit identity", async () => {
    request.mockResolvedValueOnce(Response.json({
      events: [{ setting_key: "language", action: "update", audit_id: "audit-123", actor: "test-user" }],
    }));
    const result = await fetchSettingsHistory({ limit: 10, settingKey: "language" });
    expect(request.mock.calls[0][0]).toContain("/api/settings/history?limit=10&setting_key=language");
    expect(result).toMatchObject([{ settingKey: "language", action: "update", auditId: "audit-123" }]);
  });

  it("distinguishes an empty ledger from a failed request", async () => {
    request.mockResolvedValueOnce(Response.json({ events: [] }))
      .mockResolvedValueOnce(new Response(null, { status: 503 }));
    expect(await fetchSettingsHistory()).toEqual([]);
    await expect(fetchSettingsHistory()).rejects.toMatchObject({ status: 503 });
  });

  it("posts only the supplied preferences, preserving the request ID", async () => {
    const payload = { language: "en-US", reason: "user request", actor: "test-user", request_id: "req-123" };
    request.mockResolvedValueOnce(Response.json({ status: "success", updated_keys: ["language"] }));
    expect(await updateSettingsPreferences(payload)).toMatchObject({ status: "success", updated_keys: ["language"] });
    expect(request).toHaveBeenCalledWith(expect.stringMatching(/\/api\/settings\/preferences$/),
      expect.objectContaining({ method: "POST", body: JSON.stringify(payload) }));
  });

  it("posts a disabled source without dropping the false value", async () => {
    const payload = { enabled: false, reason: "maintenance", actor: "test-user" };
    request.mockResolvedValueOnce(Response.json({ status: "success", enabled: false }));
    expect((await updateSettingsSource("fred", payload)).enabled).toBe(false);
    expect(request).toHaveBeenCalledWith(expect.stringMatching(/\/api\/settings\/sources\/fred$/),
      expect.objectContaining({ method: "POST", body: JSON.stringify(payload) }));
  });

  it("propagates a transport failure", async () => {
    request.mockRejectedValueOnce(new TypeError("offline"));
    await expect(fetchSettingsData()).rejects.toThrow("/api/settings/status");
  });
});
