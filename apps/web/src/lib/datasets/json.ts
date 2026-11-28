/*
 * Readers for the parts of the API's payloads that are open JSON
 * (`dict[str, Any]`: a task's selection, a version's counts, provenance and
 * leakage report). The schemas cannot type them, so each value is checked
 * before it is used, and a value of another shape reads as missing.
 */

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** A non-empty string, or null. */
export function text(value: unknown): string | null {
  return typeof value === "string" && value !== "" ? value : null;
}

/** A finite number, or null. */
export function count(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

/** The strings of a list, others left out; empty for anything but a list. */
export function keysOf(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((key): key is string => typeof key === "string")
    : [];
}

/** The pairs of strings of a list, others left out. */
export function pairsOf(value: unknown): [string, string][] {
  if (!Array.isArray(value)) {
    return [];
  }
  return value.flatMap((pair): [string, string][] =>
    Array.isArray(pair) &&
    pair.length === 2 &&
    typeof pair[0] === "string" &&
    typeof pair[1] === "string"
      ? [[pair[0], pair[1]]]
      : [],
  );
}
