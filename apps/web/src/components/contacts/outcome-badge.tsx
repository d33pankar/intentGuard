import { Badge } from "@/components/ui/badge";
import { isContact, outcomeLabel } from "@/lib/contacts";
import { cn } from "@/lib/utils";

/**
 * A contact attempt's outcome. Drawn in neutral tones, since the decision
 * colours belong to decision pills: a connected attempt, the only outcome
 * that counts as contact, stands out in the brand's mist and navy; every
 * other outcome is a failed attempt, outlined.
 */
export function OutcomeBadge({
  outcome,
  className,
}: {
  outcome: string;
  className?: string;
}) {
  const contact = isContact(outcome);
  return (
    <Badge
      variant="outline"
      className={cn(
        contact
          ? "border-transparent bg-brand-mist text-brand-navy"
          : "text-muted-foreground",
        className,
      )}
      data-testid="outcome-badge"
      data-outcome={outcome}
      data-contact={contact}
    >
      {outcomeLabel(outcome)}
    </Badge>
  );
}
