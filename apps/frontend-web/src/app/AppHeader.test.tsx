import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, expect, it, vi } from "vitest";
import shell from "/index.html?raw";
import { AppHeader } from "./AppHeader";
import { ContextRail } from "./ContextRail";
import { ThemeProvider } from "./theme";

vi.mock("@/components/ReportUpdateNotifications", () => ({ ReportUpdateNotifications: () => null }));

afterEach(() => {
  cleanup();
  localStorage.clear();
  delete document.documentElement.dataset.theme;
  delete document.body.dataset.layout;
  delete document.body.dataset.density;
});

it("首屏和归档页固定紧凑布局，旧偏好不覆盖，保留研究导航、主题和状态重试", () => {
  const initial = new DOMParser().parseFromString(shell, "text/html").body.dataset;
  Object.assign(document.body.dataset, initial);
  localStorage.setItem("finance-agent-density", "comfortable");
  localStorage.setItem("finance-agent-layout", "standard");
  localStorage.setItem("finance-agent-theme", "dark");
  const retry = vi.fn();
  render(<MemoryRouter initialEntries={["/reports/example"]}>
    <ThemeProvider>
      <AppHeader isStatusLoading={false} isStatusError onOpenCmd={vi.fn()} onOpenProvenance={vi.fn()} />
      <ContextRail isLoading={false} isError onRetry={retry} readingArchive />
    </ThemeProvider>
  </MemoryRouter>);
  const nav = within(screen.getByRole("navigation", { name: "主导航" }));
  expect(nav.getByRole("link", { name: "研究" }).getAttribute("href")).toBe("/dashboard/analysis");
  fireEvent.click(screen.getByText("数据状态详情"));
  expect(screen.queryByRole("button", { name: /密度|宽屏|标准|极密|舒展|研究/ })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "重试连接" }));
  expect(retry).toHaveBeenCalledOnce();
  fireEvent.click(screen.getByRole("button", { name: "切换浅色主题" }));
  expect(localStorage.getItem("finance-agent-theme")).toBe("light");
  expect(document.body.dataset.density).toBe("compact");
  expect(document.body.dataset.layout).toBe("wide");
});
