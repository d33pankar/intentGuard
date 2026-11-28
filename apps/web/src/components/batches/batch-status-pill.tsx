import { batchStatusLabel } from "@/lib/batches";
import { cn } from "@/lib/utils";

/**
 * How each status is drawn, in neutral Palette 2 tones: the decision colours
 * (emerald, red, amber) belong to decision pills. A batch at work is
 * outlined in sky, one that finished rests in mist and navy, one stopped or
 * left to lapse recedes in grey, and one whose file could not be read, which
 * needs a look, stands out in navy.
 */
const TONE_CLASSES: Readonly<Record<string, string>> = {
  open: "bg-background text-brand-blue ring-brand-sky/50",
  processing: "bg-brand-sky/10 text-brand-blue ring-brand-sky/40",
  completed: "bg-brand-mist text-brand-navy ring-brand-sky/30",
  cancelled: "bg-background text-muted-foreground ring-border",
  expired: "bg-background text-muted-foreground ring-border",
  failed: "bg-brand-navy text-white ring-brand-navy",
};

/** A status the API added first: neutral until it is given a tone. */
const OTHER_TONE = "bg-background text-muted-foreground ring-border";

/** A batch's status (ADR-0025); a batch being ingested carries a pulsing dot. */
export function BatchStatusPill({
  status,
  className,
}: {
  status: string;
  className?: string;
}) {
  return (
    <span
      data-testid="batch-status"
      data-status={status}
      className={cn(
        "inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset",
        Object.hasOwn(TONE_CLASSES, status) ? TONE_CLASSES[status] : OTHER_TONE,
        className,
      )}
    >
      {status === "processing" ? (
        <span
          aria-hidden="true"
          className="size-1.5 animate-pulse rounded-full bg-brand-sky motion-reduce:animate-none"
        />
      ) : null}
      {batchStatusLabel(status)}
    </span>
  );
}
