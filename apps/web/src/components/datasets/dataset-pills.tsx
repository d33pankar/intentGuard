import { itemStateLabel, taskStatusLabel } from "@/lib/datasets/vocabulary";
import { cn } from "@/lib/utils";

/*
 * How a task's status and an item's state are drawn, in neutral Palette 2
 * tones: the decision colours (emerald, red, amber) belong to decision pills.
 * Work under way is outlined in sky, what is settled rests in mist and navy,
 * what can no longer be read recedes in grey, and a dispute, which waits for
 * a person, stands out in navy.
 */

const PILL =
  "inline-flex items-center whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset";

const UNDER_WAY = "bg-background text-brand-blue ring-brand-sky/50";
const SETTLED = "bg-brand-mist text-brand-navy ring-brand-sky/30";
const RECEDED = "bg-background text-muted-foreground ring-border";

const TASK_TONES: Readonly<Record<string, string>> = {
  open: UNDER_WAY,
  closed: SETTLED,
};

const ITEM_TONES: Readonly<Record<string, string>> = {
  open: UNDER_WAY,
  agreed: SETTLED,
  disputed: "bg-brand-navy text-white ring-brand-navy",
  adjudicated: SETTLED,
  unavailable: RECEDED,
};

function tone(tones: Readonly<Record<string, string>>, value: string): string {
  return Object.hasOwn(tones, value) ? tones[value] : RECEDED;
}

/** An annotation task's status: open while people annotate, closed once cut-ready. */
export function TaskStatusPill({ status }: { status: string }) {
  return (
    <span
      data-testid="task-status"
      data-status={status}
      className={cn(PILL, tone(TASK_TONES, status))}
    >
      {taskStatusLabel(status)}
    </span>
  );
}

/** Where an item of a task stands (ADR-0029). */
export function ItemStatePill({ state }: { state: string }) {
  return (
    <span
      data-testid="item-state"
      data-state={state}
      className={cn(PILL, tone(ITEM_TONES, state))}
    >
      {itemStateLabel(state)}
    </span>
  );
}
