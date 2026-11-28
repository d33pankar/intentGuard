/** Display helpers shared by the catalogue and customer screens. */

const NO_VALUE = "—";

function parseDate(value: string | null | undefined): Date | null {
  if (!value) {
    return null;
  }
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}

export function formatDate(value: string | null | undefined): string {
  return parseDate(value)?.toLocaleString() ?? NO_VALUE;
}

/** The fields of a communication that say when it happened. */
export interface CommunicationTime {
  event_time: string;
  event_date_only: boolean;
}

/**
 * When a communication happened. A source that gave only a date is stored as
 * midnight UTC of that day: show the calendar date alone, read in UTC so no
 * browser timezone moves it to another day.
 */
export function formatCommunicationTime({
  event_time,
  event_date_only,
}: CommunicationTime): string {
  if (!event_date_only) {
    return formatDate(event_time);
  }
  return (
    parseDate(event_time)?.toLocaleDateString(undefined, { timeZone: "UTC" }) ??
    NO_VALUE
  );
}

/** The fields of a campaign that name it. */
export interface CampaignNames {
  name: string;
  product_name: string;
}

/**
 * A campaign as people tell it apart: "<product> · <campaign>". Every product
 * starts with a campaign called "Default", so the campaign's own name is
 * ambiguous anywhere more than one product's campaigns can appear.
 */
export function campaignLabel({ name, product_name }: CampaignNames): string {
  return `${product_name} · ${name}`;
}

const MINUTE_MS = 60_000;
const MINUTES_PER_HOUR = 60;
const HOURS_PER_DAY = 24;
/** Up to two days a span reads in hours ("36 h"); beyond, in days ("3 d"). */
const HOURS_SHOWN = 2 * HOURS_PER_DAY;

/**
 * A span of time as a work queue reads it: minutes under an hour, hours under
 * two days, days beyond, rounded down and never under a minute. The sign is
 * ignored; the caller says whether the span is behind or ahead.
 */
export function formatDuration(ms: number): string {
  const minutes = Math.max(1, Math.floor(Math.abs(ms) / MINUTE_MS));
  if (minutes < MINUTES_PER_HOUR) {
    return `${minutes} min`;
  }
  const hours = Math.floor(minutes / MINUTES_PER_HOUR);
  if (hours < HOURS_SHOWN) {
    return `${hours} h`;
  }
  return `${Math.floor(hours / HOURS_PER_DAY)} d`;
}

export function titleCase(value: string): string {
  return value
    .split("_")
    .map((w) => w.charAt(0).toUpperCase() + w.slice(1))
    .join(" ");
}

/**
 * A value's label from a table of the values the screens know, else
 * `fallback`'s rendering of it (by default its words): the API may add a
 * value before the screens name it. Only the table's own keys count, never
 * an inherited `constructor` or `toString`.
 */
export function labelOf(
  labels: Readonly<Record<string, string>>,
  value: string,
  fallback: (value: string) => string = titleCase,
): string {
  return Object.hasOwn(labels, value) ? labels[value] : fallback(value);
}

/**
 * `part` of `total` as a whole percentage, rounded down so 100 means all of
 * it, and 0 when there is nothing to count.
 */
export function percentOf(part: number, total: number): number {
  if (total <= 0) {
    return 0;
  }
  return Math.min(100, Math.max(0, Math.floor((part * 100) / total)));
}
