import { MarkdownBlockList, parseFullMarkdown } from "@/components/reports/MarkdownViewerBlocks";

/** Keep the author's conditions, windows, observations and qualifications together. */
export function ArchivedForecastReview({ markdown }: { markdown: string }) {
  let reviewDepth: number | null = null;
  const blocks = parseFullMarkdown(markdown).filter(block => {
    if (block.type === "heading" && (reviewDepth === null || block.level <= reviewDepth)) {
      reviewDepth = /上期.*(?:复盘|核验)|(?:前次|上次|前期|前序).*复盘|预测复盘|复盘.*(?:上期|前次)/.test(block.content)
        ? block.level : null;
    }
    return reviewDepth !== null;
  });
  return blocks.length
    ? <section className="analysis-panel report-reading-full" aria-label="本版报告的上期复盘原文">
      <MarkdownBlockList blocks={blocks} full className="v338-prose" />
    </section>
    : <p className="analysis-caption">本版正文未单列上期复盘。</p>;
}
