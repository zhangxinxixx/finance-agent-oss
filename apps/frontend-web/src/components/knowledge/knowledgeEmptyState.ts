export type KnowledgeCatalogEmpty = "archive-missing" | "archive-unavailable" | "archive-empty" | "filter-empty";

export function knowledgeCatalogEmpty(input: {
  status?: string | null;
  hasData: boolean;
  visibleCount: number;
  filtersActive: boolean;
  archiveFilePresent?: boolean | null;
}): KnowledgeCatalogEmpty | null {
  if (input.visibleCount > 0) return null;
  if (input.archiveFilePresent === false) return "archive-missing";
  if (input.status === "error" || input.status === "unavailable") return "archive-unavailable";
  if (input.hasData && input.filtersActive) return "filter-empty";
  return "archive-empty";
}
