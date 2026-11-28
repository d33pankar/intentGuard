import type { TaskProgressOut } from "@intentguard/api-client";
import { percentOf } from "@/lib/format";

/** Shown for an agreement figure the API leaves null: it has no value over these items. */
export const NOT_DEFINED = "not defined";

const PERCENT = new Intl.NumberFormat("en", {
  style: "percent",
  maximumFractionDigits: 1,
});

/** A share, such as raw agreement: "50%", or "not defined". */
export function formatShare(value: number | null): string {
  return value === null ? NOT_DEFINED : PERCENT.format(value);
}

/** A coefficient, such as kappa or alpha, to two places, or "not defined". */
export function formatCoefficient(value: number | null): string {
  if (value === null) {
    return NOT_DEFINED;
  }
  // -0.001 rounds to "-0.00": read it as no agreement beyond chance, "0.00".
  const fixed = value.toFixed(2);
  return fixed === "-0.00" ? "0.00" : fixed;
}

/** The items read twice: agreed, disputed or adjudicated. */
export function readTwice(progress: TaskProgressOut): number {
  return progress.agreed + progress.disputed + progress.adjudicated;
}

/** The share of a task's items read twice, as a whole percentage rounded down. */
export function readTwicePercent(progress: TaskProgressOut): number {
  return percentOf(readTwice(progress), progress.total);
}
