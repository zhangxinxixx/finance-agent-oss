import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { knowledgeCatalogEmpty } from "@/components/knowledge/knowledgeEmptyState";
import { fetchKnowledgeView } from "./knowledge";

const request = vi.fn<typeof fetch>();
const item = {
  id: "test-item-1", title: "黄金观察", summary: "实际利率", topic: "黄金", type: "note",
  status: "长期有效", citations: 10, pinned: false, reviewQueued: false, tags: [], inputs: [],
};

describe("Knowledge archive", () => {
  beforeEach(() => {
    request.mockReset();
    vi.stubGlobal("fetch", request);
  });
  afterEach(() => vi.unstubAllGlobals());

  it("uses the API catalog and its first item without a redundant detail request", async () => {
    request.mockResolvedValueOnce(Response.json({ status: "available", items: [item] }));
    const result = await fetchKnowledgeView();
    expect(request).toHaveBeenCalledTimes(1);
    expect(request.mock.calls[0][0]).toMatch(/\/api\/knowledge\/items$/);
    expect(result).toMatchObject({
      status: "available", source: "api", items: [item], selectedId: item.id, has_data: true,
    });
  });

  it("filters on both search and topic while preserving the full archive count", async () => {
    request.mockResolvedValueOnce(Response.json({
      status: "available",
      items: [item, { ...item, id: "other-topic", topic: "美元" }, { ...item, id: "other-text", summary: "持仓" }],
    }));
    const result = await fetchKnowledgeView({ search: "利率", topic: "黄金" });
    expect(result.items).toEqual([item]);
    expect(result.stats.total).toBe(3);
  });

  it("orders pinned items before reviews, then sorts by citations", async () => {
    const pinned = { ...item, id: "pinned", pinned: true, citations: 0 };
    const review = { ...item, id: "review", reviewQueued: true, citations: 1 };
    const popular = { ...item, id: "popular", citations: 20 };
    request.mockResolvedValueOnce(Response.json({ items: [item, popular, review, pinned] }));
    expect((await fetchKnowledgeView()).items).toEqual([pinned, review, popular, item]);
  });

  it.each(["available", "unavailable"])("keeps an empty %s archive distinct", async (status) => {
    request.mockResolvedValueOnce(Response.json({ status, items: [] }));
    expect(await fetchKnowledgeView()).toMatchObject({ status, items: [], has_data: false, linkMissing: false });
  });

  it("never replaces a missing deep link with another item after a detail 404", async () => {
    request.mockResolvedValueOnce(Response.json({ status: "available", items: [item] }))
      .mockResolvedValueOnce(new Response(null, { status: 404 }));
    const result = await fetchKnowledgeView({ selectedId: "missing/link" });
    expect(request).toHaveBeenCalledTimes(2);
    expect(request.mock.calls[1][0]).toContain("/api/knowledge/items/missing%2Flink");
    expect(result).toMatchObject({ linkMissing: true, selectedId: null, selectedItem: null, items: [item] });
  });

  it("distinguishes a detail outage from a missing link", async () => {
    request.mockResolvedValueOnce(Response.json({ status: "available", items: [item] }))
      .mockResolvedValueOnce(new Response(null, { status: 500 }));
    await expect(fetchKnowledgeView({ selectedId: "missing" })).rejects.toThrow("知识条目详情暂时无法读取");
  });

  it("rejects a failed catalog request", async () => {
    request.mockResolvedValueOnce(new Response(null, { status: 503 }));
    await expect(fetchKnowledgeView()).rejects.toThrow("知识库接口暂时无法连接");
  });
});

describe("knowledge catalog empty states", () => {
  it("separates a missing archive, a true empty archive, and a filter miss", () => {
    expect(knowledgeCatalogEmpty({
      status: "unavailable",
      hasData: false,
      visibleCount: 0,
      filtersActive: true,
      archiveFilePresent: false,
    })).toBe("archive-missing");
    expect(knowledgeCatalogEmpty({
      status: "available",
      hasData: false,
      visibleCount: 0,
      filtersActive: false,
      archiveFilePresent: true,
    })).toBe("archive-empty");
    expect(knowledgeCatalogEmpty({
      status: "available",
      hasData: true,
      visibleCount: 0,
      filtersActive: true,
      archiveFilePresent: true,
    })).toBe("filter-empty");
  });
});
