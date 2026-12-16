import { createContext, useContext, useEffect, useRef, useState, type MutableRefObject, type ReactNode } from "react";
import { useLocation } from "react-router-dom";
import { useQueryClient } from "@tanstack/react-query";
import { goldDetailsKey, restoreGoldDetails, restoreGoldReadingScroll } from "@/components/gold-workspace/goldReadingNavigation";

type ViewChoices = Record<string, unknown>;
type ReturnPoint = {
  choices: ViewChoices;
  href: string;
  label: string | null;
  scrollTop: number;
  sections: string[];
};

const ReadingChoices = createContext<MutableRefObject<ViewChoices> | null>(null);

/** Persist presentation choices only. The existing queries remain the sole owners of report and quote data. */
export function useReadingChoice<T>(name: string, initial: T) {
  const choices = useContext(ReadingChoices);
  const [value, select] = useState<T>(() => (choices?.current[name] as T | undefined) ?? initial);
  return [value, (next: T) => {
    if (choices) choices.current[name] = next;
    select(next);
  }] as const;
}

export function ReadingSurface({ children, className }: { children: ReactNode; className?: string }) {
  const client = useQueryClient();
  const location = useLocation();
  const key = ["reading-surface", location.key];
  const [saved] = useState(() => client.getQueryData<ReturnPoint>(key));
  const choices = useRef<ViewChoices>({ ...saved?.choices });
  const root = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!saved || !root.current) return;
    const container = root.current;
    // AppShell resets the page on navigation. Restore only when the same destination is still offered.
    const timer = window.setTimeout(() => {
      const link = Array.from(container.querySelectorAll("a")).find(a => a.href === saved.href && a.textContent === saved.label);
      if (!link) return;
      restoreGoldDetails(container, saved.sections);
      restoreGoldReadingScroll(container, saved.scrollTop);
      link.focus({ preventScroll: true });
    }, 0);
    return () => window.clearTimeout(timer);
  }, [saved]);

  return <ReadingChoices.Provider value={choices}>
    <div ref={root} className={className} onClickCapture={event => {
      const link = event.target instanceof Element ? event.target.closest("a") : null;
      if (!link || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      client.setQueryData<ReturnPoint>(key, {
        choices: { ...choices.current }, href: link.href, label: link.textContent, scrollTop: window.scrollY,
        sections: Array.from(event.currentTarget.querySelectorAll<HTMLDetailsElement>("details[open]"), goldDetailsKey),
      });
    }}>
      {children}
    </div>
  </ReadingChoices.Provider>;
}
