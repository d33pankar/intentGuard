import { sourceLabel } from "@/components/communications/decision-history";
import { Badge } from "@/components/ui/badge";

/** The fields of a decision version that say who wrote it. */
export interface DecisionAuthorship {
  source: string;
  author_display: string;
}

/**
 * Who decided a version a person wrote: "Reviewed by …" for a review's
 * verdict, "Overridden by …" for an override. The engine's versions need no
 * badge; the pill beside it says what was decided.
 */
export function DecisionAuthorBadge({
  decision,
}: {
  decision: DecisionAuthorship | null | undefined;
}) {
  if (!decision || decision.source === "engine") {
    return null;
  }
  const label = sourceLabel(decision.source);
  return (
    <Badge
      className="bg-brand-mist text-brand-navy"
      data-testid="decision-author"
    >
      {decision.author_display
        ? `${label} by ${decision.author_display}`
        : label}
    </Badge>
  );
}
