import { collectReaderToc } from "@/components/reports/MarkdownViewerBlocks";
import type { ReactNode } from "react";

/** Editorial reading container for the v3.3.9 report desk. */
export function ReportReader({
  children,
}: {
  children: ReactNode;
}) {
  return (
    <div className="v338-reader-shell min-w-0">
      {children}
    </div>
  );
}

function scrollToReaderHeading(id: string) {
  const target = document.getElementById(id);
  if (!target) return;
  const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  target.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "start" });
}

export function ReaderToc({ content }: { content: string }) {
  const items = collectReaderToc(content).map((item) => ({
    ...item,
    label: item.text.length > 72 ? `${item.text.slice(0, 72)}…` : item.text,
  }));
  if (items.length === 0) return null;
  return (
    <nav className="v338-reader-toc" aria-label="文章目录">
      <h2>目录</h2>
      <ol>
        {items.map((item) => (
          <li key={item.id} data-level={item.level}>
            <a
              href={`#${item.id}`}
              title={item.text}
              onClick={(event) => {
                event.preventDefault();
                scrollToReaderHeading(item.id);
              }}
            >
              {item.label}
            </a>
          </li>
        ))}
      </ol>
    </nav>
  );
}
