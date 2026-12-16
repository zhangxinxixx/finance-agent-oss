/** Keep the chosen report when moving between research and its specialist evidence. */
export function reportEditionLink(path: string, reportId?: string | null): string {
  if (!reportId) return path;
  const [base, hash] = path.split("#");
  const [pathname, query] = base.split("?");
  const params = new URLSearchParams(query);
  params.set("report_id", reportId);
  return pathname + "?" + params.toString() + (hash ? "#" + hash : "");
}
