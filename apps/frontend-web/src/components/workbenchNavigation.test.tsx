import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { expect, it, vi } from "vitest";
import { DataIngestionPage } from "@/pages/DataIngestionPage";
import { savedSystemDestination } from "./workbenchNavigation";

vi.mock("@/hooks/useDataIngestion", () => ({
  useDataIngestion: () => ({
    data: { view_model: {
      sources: ["fred", "fred_extra"].map(id => ({
        id, label: id.toUpperCase(), status: "available", source_refs: [],
        pipeline_health: { downstreamStatus: "READY" },
      })),
    } },
  }),
}));

it.each([
  ["/scheduler", "?view=dag&job=gold_perp_ingestion_job&focus=task"],
  ["/processing-monitor", "?date=2026-12-10&mode=mainline&q=macro"],
])("keeps the selected view and anchor when redirecting to %s", (pathname, search) => {
  const target = savedSystemDestination({ search, hash: "#detail" }, pathname);
  expect(target).toEqual({ pathname, search: search.slice(1), hash: "#detail" });
});

it("selects only the source from the path until the user edits the search", () => {
  const target = savedSystemDestination(
    { search: "?source_id=other&tag=a&tag=b", hash: "#summary" }, "/data-ingestion", "fred",
  );
  expect(target).toEqual({ pathname: "/data-ingestion", search: "source_id=fred&tag=a&tag=b", hash: "#summary" });
  render(<MemoryRouter initialEntries={[target]}><DataIngestionPage /></MemoryRouter>);
  expect(screen.getByText("FRED")).toBeTruthy();
  expect(screen.queryByText("FRED_EXTRA")).toBeNull();
  fireEvent.change(screen.getByLabelText("筛选数据源"), { target: { value: "" } });
  expect(screen.getByText("FRED_EXTRA")).toBeTruthy();
});
