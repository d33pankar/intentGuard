import { ANNOTATION_LABELS, type AnnotationLabel } from "./vocabulary";

/** The label a key picks: 1, 2 or 3, in the labels' order; null for any other key. */
export function labelForKey(key: string): AnnotationLabel | null {
  if (!/^[1-3]$/.test(key)) {
    return null;
  }
  return ANNOTATION_LABELS[Number(key) - 1];
}

const TYPED_INPUTS = new Set([
  "text",
  "search",
  "email",
  "number",
  "password",
  "tel",
  "url",
  "date",
  "datetime-local",
  "month",
  "time",
  "week",
]);

/**
 * Whether a key pressed on `target` is typing: in a text field, a text
 * area, a select or editable content. The label keys leave those alone, so
 * a note may hold the digits 1 to 3.
 */
export function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) {
    return false;
  }
  if (target.isContentEditable) {
    return true;
  }
  if (target instanceof HTMLInputElement) {
    return TYPED_INPUTS.has(target.type);
  }
  return (
    target instanceof HTMLTextAreaElement || target instanceof HTMLSelectElement
  );
}
