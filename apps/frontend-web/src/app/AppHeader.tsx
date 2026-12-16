import { Link, useLocation } from "react-router-dom";
import { Activity, Moon, Search, Settings, Sun } from "lucide-react";
import { useTheme } from "./theme";
import {
  getSubNavSections,
  isSubNavActive,
  PRIMARY_NAV_ITEMS,
  resolveNavGroup,
  type PrimaryNavGroup,
} from "./navigation";
import { Button } from "@/components/ui/primitives";
import { ReportUpdateNotifications } from "@/components/ReportUpdateNotifications";
import { describeResearchContext } from "@/components/research/ResearchContext";
import type { DataStatusSummary } from "@/types/dashboard";

function SubNavigation({ group }: { group: PrimaryNavGroup }) {
  const location = useLocation();
  const sections = getSubNavSections(group);
  if (sections.length === 0) return null;

  return (
    <nav className="v338-sub-bar" aria-label="二级工作区导航">
      <div className="v338-sub-bar-inner">
        {sections.map((section) => (
          <div
            key={section.label || "default"}
            className="v338-sub-nav-group"
            role={section.label ? "group" : undefined}
            aria-label={section.label || undefined}
          >
            {section.label ? (
              <span className="v338-sub-nav-label" aria-hidden="true">
                {section.label}
              </span>
            ) : null}
            {section.items.map((item) => {
              const active = isSubNavActive(item, location);
              return (
                <Link
                  key={item.id}
                  to={item.to}
                  aria-current={active ? "page" : undefined}
                  className={active ? "active" : ""}
                >
                  {item.label}
                </Link>
              );
            })}
          </div>
        ))}
      </div>
    </nav>
  );
}

/** Primary navigation, search, data status, system tools and theme. */
export function AppHeader({
  dataStatus,
  isStatusLoading,
  isStatusError,
  onOpenCmd,
  onOpenProvenance,
}: {
  dataStatus?: DataStatusSummary;
  isStatusLoading: boolean;
  isStatusError: boolean;
  onOpenCmd: () => void;
  onOpenProvenance: () => void;
}) {
  const location = useLocation();
  const { theme, toggleTheme } = useTheme();
  const activeGroup = resolveNavGroup(location.pathname, location.search, location.hash);

  const statusMeta = describeResearchContext(dataStatus, isStatusLoading, isStatusError);

  return (
    <header className="v338-header-wrap">
      <div className="v338-top-bar">
        <Link className="v338-brand" to="/dashboard" aria-label="Finance Agent 首页">
          <span className="v338-brand-mark">
            <Activity size={15} aria-hidden="true" />
          </span>
          <span>Finance Agent</span>
        </Link>

        <nav className="v338-primary-nav" aria-label="主导航">
          {PRIMARY_NAV_ITEMS.map((item) => {
            const active = activeGroup === item.group;
            return (
              <Link
                key={item.id}
                to={item.to}
                className={active ? "active" : ""}
                aria-current={active ? "page" : undefined}
              >
                {item.label}
              </Link>
            );
          })}
        </nav>

        <div className="v338-header-tools">
          <button
            type="button"
            className="v338-cmd-trigger"
            onClick={onOpenCmd}
            aria-label="快速跳转"
            title="Ctrl+K / ⌘K 快速跳转"
          >
            <Search size={13.5} aria-hidden="true" />
            <span>快速跳转</span>
            <kbd className="v338-cmd-kbd">⌘K</kbd>
          </button>

          <Button
            variant="ghost"
            size="sm"
            onClick={onOpenProvenance}
            title={statusMeta.asOf ? `${statusMeta.badge} · ${statusMeta.asOf}（点击查看口径与数据源状态）` : "点击查看口径与数据源状态"}
          >
            <i className={`v338-context-dot ${statusMeta.dotClass}`} aria-hidden="true" />
            <span>{statusMeta.badge}</span>
          </Button>

          <Link
            to="/scheduler"
            className={`v338-btn v338-btn-sm ${activeGroup === "system" ? "v338-btn-primary" : ""}`}
          >
            <Settings size={13.5} aria-hidden="true" />
            系统
          </Link>

          <Button
            size="icon"
            onClick={toggleTheme}
            aria-label={theme === "light" ? "切换深色主题" : "切换浅色主题"}
            title={theme === "light" ? "切换深色主题" : "切换浅色主题"}
          >
            {theme === "light" ? <Moon size={15} /> : <Sun size={15} />}
          </Button>

          <ReportUpdateNotifications />
        </div>
      </div>

      <SubNavigation group={activeGroup} />
    </header>
  );
}
