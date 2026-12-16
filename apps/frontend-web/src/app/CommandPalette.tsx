import { useEffect } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { Command } from "cmdk";
import { Search } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { ALL_COMMAND_ITEMS, type PrimaryNavGroup } from "./navigation";

const GROUP_TITLES: Record<PrimaryNavGroup, string> = {
  dashboard: "总览",
  market: "行情",
  research: "研究",
  cme: "CME 期权",
  "quant-strategy": "策略",
  reports: "报告",
  system: "系统治理",
};

/** Global ⌘K / Ctrl+K workspace command palette built with cmdk + Radix Dialog. */
export function CommandPalette({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const navigate = useNavigate();

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        onOpenChange(!open);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onOpenChange]);

  const grouped = ALL_COMMAND_ITEMS.reduce<Record<string, typeof ALL_COMMAND_ITEMS[number][]>>((acc, item) => {
    const label = GROUP_TITLES[item.group];
    acc[label] ??= [];
    acc[label].push(item);
    return acc;
  }, {});

  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="v338-dialog-overlay" />
        <Dialog.Content className="v338-cmdk-dialog" aria-describedby={undefined}>
          <Dialog.Title className="sr-only">快速跳转工作区</Dialog.Title>
          <Command label="工作区快速跳转">
            <div className="v338-cmdk-input-wrap">
              <Search size={15} className="text-[var(--ink-muted)] shrink-0" />
              <Command.Input
                className="v338-cmdk-input"
                placeholder="输入页面名称、模块或关键字（如 CME、报告、调度）…"
                autoFocus
              />
            </div>
            <Command.List className="v338-cmdk-list">
              <Command.Empty className="py-6 text-center text-[12.5px] text-[var(--ink-muted)]">
                未找到匹配的工作区入口
              </Command.Empty>
              {Object.entries(grouped).map(([groupLabel, items]) => (
                <Command.Group key={groupLabel} heading={groupLabel} className="v338-cmdk-group-heading">
                  {items.map((item) => (
                    <Command.Item
                      key={item.id}
                      value={`${item.label} ${item.description ?? ""} ${item.to}`}
                      className="v338-cmdk-item"
                      onSelect={() => {
                        onOpenChange(false);
                        navigate(item.to);
                      }}
                    >
                      <span>{item.label}</span>
                      {item.description ? (
                        <span className="v338-cmdk-item-desc">{item.description}</span>
                      ) : null}
                    </Command.Item>
                  ))}
                </Command.Group>
              ))}
            </Command.List>
          </Command>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
