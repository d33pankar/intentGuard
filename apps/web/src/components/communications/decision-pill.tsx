import { cn } from "@/lib/utils";

export type DecisionLike = {
  status: string;
  engine_resolution: string | null;
  to_stop: boolean | null;
};

export type PillTone = "continue" | "stop" | "review" | "pending";

export function decisionTone(
  decision: DecisionLike | null | undefined,
): PillTone {
  if (!decision) {
    return "pending";
  }
  if (decision.status !== "DECIDED" || decision.engine_resolution === null) {
    return "review";
  }
  return decision.to_stop ? "stop" : "continue";
}

export function decisionLabel(
  decision: DecisionLike | null | undefined,
): string {
  switch (decisionTone(decision)) {
    case "continue":
      return "Interested — continue";
    case "stop":
      return "Not interested — stop";
    case "review":
      return "Needs review";
    default:
      return "Scoring…";
  }
}

/**
 * Why a communication has no decision yet, for its heading's neutral pill:
 * its scoring is queued; it is scored (or failed) but its window waits for
 * another channel (slice 4.8); or nothing decided it (a failed or skipped
 * communication whose window has no version).
 */
export function undecidedLabel(status: string, waiting: boolean): string {
  if (status === "pending") {
    return "Scoring…";
  }
  return waiting ? "Waiting for another channel" : "No decision";
}

/**
 * The decision colours. Emerald, red and amber appear only here and on the
 * status pills of the three statuses a decision gives, which share them.
 */
export const TONE_CLASSES: Readonly<Record<PillTone, string>> = {
  continue: "bg-emerald-100 text-emerald-900 ring-emerald-300",
  stop: "bg-red-100 text-red-900 ring-red-300",
  review: "bg-amber-100 text-amber-900 ring-amber-300",
  pending: "bg-muted text-muted-foreground ring-border",
};

export function DecisionPill({
  decision,
  emptyLabel,
  className,
  testId = "decision-pill",
}: {
  decision: DecisionLike | null | undefined;
  /**
   * What the neutral pill says while there is no decision, when the page
   * knows why (a communication's state, `undecidedLabel`); else "Scoring…".
   */
  emptyLabel?: string;
  className?: string;
  /** A page shows one pill as "the" decision; others (history rows) take another id. */
  testId?: string;
}) {
  const tone = decisionTone(decision);
  return (
    <span
      data-testid={testId}
      data-tone={tone}
      className={cn(
        "inline-flex items-center rounded-full px-3 py-1 text-sm font-medium ring-1 ring-inset",
        TONE_CLASSES[tone],
        className,
      )}
    >
      {decision ? decisionLabel(decision) : (emptyLabel ?? decisionLabel(null))}
    </span>
  );
}
