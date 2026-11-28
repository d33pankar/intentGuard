import type { IntervalFigure } from "@/lib/experiments/metrics";

/*
 * Shares drawn on [0, 1] with CSS alone, in the brand's neutral tones: a
 * muted track, the interval as a sky band, the estimate as a navy tick.
 * Decorative: the numbers stand beside every bar, so assistive technology
 * reads those instead.
 */

function percent(value: number): string {
  return `${Math.min(100, Math.max(0, value * 100))}%`;
}

/** A share and its interval on a track from 0 to 1. */
export function IntervalBar({
  value,
  interval,
}: {
  value: number;
  interval: Pick<IntervalFigure, "low" | "high"> | null;
}) {
  return (
    <span
      aria-hidden="true"
      className="relative block h-2 w-full min-w-20 rounded-full bg-muted"
      data-testid="interval-bar"
    >
      {interval ? (
        <span
          className="absolute inset-y-0 rounded-full bg-brand-sky/40"
          style={{
            left: percent(interval.low),
            width: percent(interval.high - interval.low),
          }}
        />
      ) : null}
      <span
        className="absolute -inset-y-0.5 w-0.5 -translate-x-1/2 rounded-full bg-brand-navy"
        style={{ left: percent(value) }}
      />
    </span>
  );
}

/** A share as a filled bar from 0, such as an accuracy. */
export function ShareBar({ value }: { value: number }) {
  return (
    <span
      aria-hidden="true"
      className="block h-2 w-full min-w-16 rounded-full bg-muted"
    >
      <span
        className="block h-2 rounded-full bg-brand-sky"
        style={{ width: percent(value) }}
      />
    </span>
  );
}
