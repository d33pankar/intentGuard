/** The datasets page and the pages under it (ADR-0029). */
export const DATASETS_HREF = "/datasets";

export function taskHref(taskId: string): string {
  return `${DATASETS_HREF}/tasks/${encodeURIComponent(taskId)}`;
}

export function annotateHref(taskId: string): string {
  return `${taskHref(taskId)}/annotate`;
}

export function itemHref(taskId: string, itemId: string): string {
  return `${taskHref(taskId)}/items/${encodeURIComponent(itemId)}`;
}

export function versionHref(versionId: string): string {
  return `${DATASETS_HREF}/versions/${encodeURIComponent(versionId)}`;
}
