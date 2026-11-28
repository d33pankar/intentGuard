import { TONE_CLASSES as DECISION_TONE_CLASSES } from "@/components/communications/decision-pill";
import { type StatusTone, statusLabel, statusTone } from "@/lib/status";
import { cn } from "@/lib/utils";

/**
 * The decision pill's colours for the statuses a decision gives; neutral
 * Palette 2 tones for the rest: a decision owed is outlined in sky, a
 * customer reached is drawn in mist and navy (as a connected attempt is), a
 * customer only tried is outlined in grey (as a failed attempt is).
 */
const TONE_CLASSES: Readonly<Record<StatusTone, string>> = {
  continue: DECISION_TONE_CLASSES.continue,
  stop: DECISION_TONE_CLASSES.stop,
  review: DECISION_TONE_CLASSES.review,
  owed: "bg-background text-brand-blue ring-brand-sky/50",
  reached: "bg-brand-mist text-brand-navy ring-brand-sky/30",
  tried: "bg-background text-muted-foreground ring-border",
};

/**
 * A customer-campaign pair's status (ADR-0021). Interested, Not interested
 * and Needs review come from the pair's current decision and look like its
 * decision pill; Awaiting decision, Contacted and Not contacted are read from
 * the history alone and stay neutral.
 */
export function StatusPill({
  status,
  className,
}: {
  status: string;
  className?: string;
}) {
  const tone = statusTone(status);
  return (
    <span
      data-testid="status-pill"
      data-status={status}
      data-tone={tone}
      className={cn(
        "inline-flex items-center whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset",
        TONE_CLASSES[tone],
        className,
      )}
    >
      {statusLabel(status)}
    </span>
  );
}
