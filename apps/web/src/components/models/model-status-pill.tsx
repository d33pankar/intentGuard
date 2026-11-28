import { modelStatusLabel } from "@/lib/models";
import { cn } from "@/lib/utils";

/*
 * A model version's status in neutral Palette 2 tones (ADR-0030): the
 * decision colours (emerald, red, amber) belong to decision pills. An
 * active version rests in mist and navy, a candidate, which waits for a
 * promotion, is outlined in sky, and a disabled one recedes in grey.
 */

const PILL =
  "inline-flex items-center whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset";

const RECEDED = "bg-background text-muted-foreground ring-border";

const TONES: Readonly<Record<string, string>> = {
  active: "bg-brand-mist text-brand-navy ring-brand-sky/30",
  candidate: "bg-background text-brand-blue ring-brand-sky/50",
  disabled: RECEDED,
};

export function ModelStatusPill({
  status,
  testId = "model-status",
}: {
  status: string;
  testId?: string;
}) {
  return (
    <span
      data-testid={testId}
      data-status={status}
      className={cn(
        PILL,
        Object.hasOwn(TONES, status) ? TONES[status] : RECEDED,
      )}
    >
      {modelStatusLabel(status)}
    </span>
  );
}
