import { formatDate } from "@/lib/format";

/*
 * Periods as the screens ask for them: whole days in UTC, where the API
 * stores a communication dated without a time, sent as `[from, to)` with an
 * offset (`Z`), the last day included.
 */

const DAY = /^\d{4}-\d{2}-\d{2}$/;
const DAY_MS = 86_400_000;

function dayMs(day: string): number | null {
  if (!DAY.test(day)) {
    return null;
  }
  const ms = Date.parse(`${day}T00:00:00Z`);
  return Number.isNaN(ms) ? null : ms;
}

/**
 * Where a period that starts on `day` (YYYY-MM-DD) begins: its midnight UTC.
 * Null for an empty or invalid day.
 */
export function dayStart(day: string): string | null {
  const ms = dayMs(day);
  return ms === null ? null : new Date(ms).toISOString();
}

/**
 * Where a period that ends on `day` stops: the next midnight UTC, since the
 * API reads a period as `[from, to)` and the day itself belongs to it.
 */
export function dayAfter(day: string): string | null {
  const ms = dayMs(day);
  return ms === null ? null : new Date(ms + DAY_MS).toISOString();
}

/** The day (YYYY-MM-DD) an instant at midnight UTC starts, or null for any other instant. */
function midnightDay(value: string, offsetMs = 0): string | null {
  const ms = Date.parse(value);
  if (Number.isNaN(ms) || ms % DAY_MS !== 0) {
    return null;
  }
  return new Date(ms + offsetMs).toISOString().slice(0, 10);
}

/** Whole days, the last one included ("2026-11-01 to 2026-11-21 (UTC)"). */
function daysLabel(first: string | null, last: string | null): string {
  if (first && last) {
    return first === last ? `${first} (UTC)` : `${first} to ${last} (UTC)`;
  }
  return first ? `From ${first} (UTC)` : `Up to ${last} (UTC)`;
}

/**
 * A period `[from, to)` as people read it: whole UTC days as days, any other
 * instants as local times. An open end says so.
 */
export function periodLabel(from: string | null, to: string | null): string {
  if (!from && !to) {
    return "Any time";
  }
  const first = from ? midnightDay(from) : null;
  const last = to ? midnightDay(to, -DAY_MS) : null;
  if ((!from || first) && (!to || last)) {
    return daysLabel(first, last);
  }
  if (from && to) {
    return `${formatDate(from)} to before ${formatDate(to)}`;
  }
  return from ? `From ${formatDate(from)}` : `Before ${formatDate(to)}`;
}
