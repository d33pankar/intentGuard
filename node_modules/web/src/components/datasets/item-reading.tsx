import type { AnnotationItemDetailOut } from "@intentguard/api-client";
import { AnnotationCaseCard } from "@/components/datasets/annotation-case-card";
import { AnnotationTextCard } from "@/components/datasets/annotation-text-card";

/**
 * What a person reads of an item (ADR-0029): a communication's text, or a
 * case's texts in time order (slice 4.9). The API sets one of the two; an
 * item that carries neither says so rather than showing an empty card.
 */
export function ItemReading({
  item,
  total,
}: {
  item: Pick<
    AnnotationItemDetailOut,
    "case" | "communication" | "position" | "kind"
  >;
  /** The task's size, when known. */
  total?: number;
}) {
  if (item.case) {
    return <AnnotationCaseCard annotatedCase={item.case} total={total} />;
  }
  if (item.communication) {
    return (
      <AnnotationTextCard
        communication={item.communication}
        position={item.position}
        total={total}
      />
    );
  }
  return (
    <p
      className="rounded-lg border bg-muted/40 px-4 py-3 text-sm text-muted-foreground"
      data-testid="item-reading-missing"
    >
      This item carries nothing to read.
    </p>
  );
}
