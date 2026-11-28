import { Badge } from "@/components/ui/badge";
import { runPurposeLabel } from "@/lib/experiments/vocabulary";
import { cn } from "@/lib/utils";

/*
 * How a run's purpose and standing are drawn, in neutral Palette 2 tones:
 * the decision colours (emerald, red, amber) belong to decision pills. A
 * selection run is outlined in sky, a final run (a first look at the test
 * split) stands out in navy, a reproduction rests in mist; a run that never
 * ran recedes in grey, and a provisional dataset version is outlined as on
 * its own page.
 */

const PILL =
  "inline-flex items-center whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset";

const RECEDED = "bg-background text-muted-foreground ring-border";

const PURPOSE_TONES: Readonly<Record<string, string>> = {
  selection: "bg-background text-brand-blue ring-brand-sky/50",
  final: "bg-brand-navy text-white ring-brand-navy",
  reproduction: "bg-brand-mist text-brand-navy ring-brand-sky/30",
};

/** Why the run read its split: selection, a final run, or a reproduction. */
export function PurposeBadge({ purpose }: { purpose: string }) {
  return (
    <span
      data-testid="run-purpose"
      data-purpose={purpose}
      className={cn(
        PILL,
        Object.hasOwn(PURPOSE_TONES, purpose)
          ? PURPOSE_TONES[purpose]
          : RECEDED,
      )}
    >
      {runPurposeLabel(purpose)}
    </span>
  );
}

/** The run read a provisional dataset version: a model wrote or labelled some of its items. */
export function ProvisionalBadge() {
  return (
    <Badge
      variant="outline"
      data-testid="run-provisional"
      title="A model wrote or labelled at least one item of this dataset version, so no citable number stands on it alone"
    >
      Provisional
    </Badge>
  );
}

/** A train run the probe refused: nothing was trained or scored. */
export function NotRunBadge() {
  return (
    <span data-testid="run-not-run" className={cn(PILL, RECEDED)}>
      Not run
    </span>
  );
}
