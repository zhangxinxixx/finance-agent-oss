import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { MarketOddsSection } from "./MarketOddsSection";
import type { MarketOddsEvidenceViewModel } from "@/types/reports";

const apiMocks = vi.hoisted(() => ({
  fetchLatestExternalMarketOdds: vi.fn(),
  fetchExternalMarketOddsHistory: vi.fn(),
  fetchExternalMarketOddsSnapshot: vi.fn(),
}));

vi.mock("@/adapters/marketMonitor", () => apiMocks);

const polymarketSample: MarketOddsEvidenceViewModel = {
  article_id: "pm-20261214T080000Z-abc12345",
  report_id: "polymarket:pm-20261214T080000Z-abc12345",
  trade_date: "2026-12-14",
  as_of: new Date().toISOString().slice(0, 10) === "2026-12-14"
    ? "2026-12-14T08:00:00+00:00"
    : new Date(Date.now() - 3600_000).toISOString(),
  source_kind: "polymarket_primary_odds",
  platform_id: "polymarket",
  source_role: "supplemental_source",
  source_verification_status: "single_source",
  extraction_status: "accepted",
  panel_count: 3,
  headline: "原油极端高价预期退潮，美联储 1月议息：加息 25bp赔率走高至77.5%",
  overview: "原油极端高价预期退潮；美联储1月加息赔率走高；黄金反弹押注收窄。",
  groups: [
    {
      group_key: "policy_fed",
      label: "美联储与利率路径",
      items: [
        {
          item_id: "pm:m-fed-hike25",
          panel_id: "fed-decision-in-january",
          group_key: "policy_fed",
          event_title: "Fed Decision in January?",
          event_slug: "fed-decision-in-january",
          event_url: "https://polymarket.com/event/fed-decision-in-january",
          asset: "FED_POLICY_RATE",
          event_type: "policy_outcome",
          predicate: "hike_25bp",
          target_value: 25,
          target_unit: "bp",
          outcome_label: "美联储 1月议息：加息 25bp",
          probability: 0.775,
          probability_raw: "77.5%",
          probability_semantics: "event_occurs_before_horizon",
          change_24h: 3.0,
          change_1w: 23.0,
          best_bid: 0.77,
          best_ask: 0.78,
          spread_pp: 1.0,
          volume_24h_usd: 151313,
          liquidity_usd: 689622,
          contract_id: "3215013",
          settlement_rule_excerpt: "Resolves YES if the FOMC increases target rate by 25 bps.",
          quote_origin: "primary_quote",
          horizon_start: "2026-12-14",
          horizon_end: "2027-01-27",
          extraction_status: "accepted",
          extraction_confidence: 0.96,
          anchor_kind: "json",
          anchor_status: "anchored",
          source_sha256: "a".repeat(64),
          source_locator: "/events/0/markets/0",
          source_url: "https://polymarket.com/event/fed-decision-in-january",
          ocr_text: "Fed Decision in January? | 25 bps increase | YES=77.5%",
          observed_at: "2026-12-14T08:00:00+00:00",
          freshness_status: "fresh",
          analysis_eligible: true,
          analysis_block_reasons: [],
          source_refs: [{ url: "https://polymarket.com/event/fed-decision-in-january" }],
          evidence_refs: [],
        },
      ],
    },
  ],
  domain_cards: [
    {
      group_key: "policy_fed",
      title: "美联储利率路径",
      item_count: 1,
      accepted_count: 1,
      lead_signal: "美联储 1月议息：加息 25bp 赔率走高至 77.5%（24h +3.0pp）。",
      top_movers: [
        {
          item_id: "pm:m-fed-hike25",
          outcome_label: "美联储 1月议息：加息 25bp",
          asset: "FED_POLICY_RATE",
          probability: 0.775,
          probability_raw: "77.5%",
          change_24h: 3.0,
          change_1w: 23.0,
          horizon_end: "2027-01-27",
        },
      ],
      traditional_market_reference: "CME FedWatch (2027-01-27) 加息 80.4% / 维持 19.6%",
      gold_transmission: "加息赔率上升提高持金机会成本，压制黄金估值。",
      watch_conditions: ["对比 CME FedWatch 同次会议概率差"],
    },
  ],
  traditional_references: [
    {
      key: "FEDWATCH",
      label: "CME FedWatch (2027-01-27)",
      asset: "FEDWATCH",
      value: "加息 80.4% / 维持 19.6%",
      source: "cme_fedwatch",
      status: "available",
    },
  ],
  interpretation: {
    notice: "Polymarket 一手预测市场赔率仅作外部辅助证据，不独立决定策略方向。",
  },
  analysis_context: {
    source: "accepted_agent_analysis",
    quality_status: "accepted",
    structure_summary: "本期覆盖 Polymarket 活跃合约，美联储 1月加息赔率走高。",
    gold_implication: "利率端偏鹰压制无息黄金，需与实际利率及 CME 期权墙位联合验证。",
    confirmation_variables: ["Polymarket 与 CME FedWatch 概率差"],
  },
  internal_comparisons: [],
  evidence_items: [],
  parser_version: "polymarket_gamma_parser.v1",
  feature_schema_version: "polymarket_odds.v1",
};

describe("MarketOddsSection Polymarket primary view", () => {
  it("renders thematic headline, domain cards, traditional refs, 24h delta, and JSON contract drawer", async () => {
    const today = new Date().toISOString().slice(0, 10);
    const liveSample: MarketOddsEvidenceViewModel = {
      ...polymarketSample,
      trade_date: today,
      as_of: new Date(Date.now() - 1800_000).toISOString(),
    };
    apiMocks.fetchLatestExternalMarketOdds.mockResolvedValue(liveSample);
    apiMocks.fetchExternalMarketOddsHistory.mockResolvedValue({
      items: [{
        trade_date: today,
        article_id: liveSample.article_id!,
        report_id: liveSample.report_id!,
        as_of: liveSample.as_of,
        source_kind: "polymarket_primary_odds",
        source_verification_status: "single_source",
        extraction_status: "accepted",
        panel_count: 3,
        item_count: 1,
        accepted_item_count: 1,
        needs_review_item_count: 0,
        assets: ["FED_POLICY_RATE"],
        has_gold_silver: false,
        image_available_count: 0,
      }],
      count: 1,
    });

    render(
      <MemoryRouter>
        <MarketOddsSection />
      </MemoryRouter>,
    );

    expect(await screen.findByText(/原油极端高价预期退潮/)).toBeTruthy();
    expect(screen.getByText("分专题赔率解读与传统市场参照")).toBeTruthy();
    expect(screen.getAllByText(/CME FedWatch \(2027-01-27\)/).length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText(/24h \+3\.0pp/).length).toBeGreaterThan(0);

    // Clicking the matrix row opens the JSON-anchored contract drawer without missing-crop warning
    const rowButtons = screen.getAllByRole("button", { name: /美联储 1月议息：加息 25bp/ });
    fireEvent.click(rowButtons[0]);
    expect(screen.getByText("一手 JSON 合约字节级锚定")).toBeTruthy();
    expect(screen.getByText(/Resolves YES if the FOMC increases target rate/)).toBeTruthy();
    expect(screen.queryByText("裁剪图未在当前输出目录发布")).toBeNull();
  });
});
