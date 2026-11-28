/** The experiments page and the pages under it (ADR-0028). */
export const EXPERIMENTS_HREF = "/experiments";

export function runHref(runId: string): string {
  return `${EXPERIMENTS_HREF}/runs/${encodeURIComponent(runId)}`;
}
