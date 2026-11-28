import type { TaskProgressOut } from "@intentguard/api-client";
import { ProgressBar } from "@/components/shared/progress-bar";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { readTwice, readTwicePercent } from "@/lib/datasets/figures";
import { ITEM_STATES, itemStateLabel } from "@/lib/datasets/vocabulary";
import { cn } from "@/lib/utils";

/** What each state means, beside its count. */
const STATE_HINTS: Readonly<Record<(typeof ITEM_STATES)[number], string>> = {
  open: "waiting for a first or second reading",
  agreed: "two equal labels",
  disputed: "two different labels, waiting for an adjudication",
  adjudicated: "a dispute settled",
  unavailable: "text removed by retention before it was settled",
};

/** How many of a task's items have been read twice, as a progress bar. */
export function ReadProgressBar({
  progress,
  label = "Items read twice",
  className,
}: {
  progress: TaskProgressOut;
  label?: string;
  className?: string;
}) {
  return (
    <ProgressBar
      percent={readTwicePercent(progress)}
      label={label}
      testId="read-progress"
      className={className}
    />
  );
}

/** "3 of 40 read twice". */
export function readTwiceText(progress: TaskProgressOut): string {
  return `${readTwice(progress).toLocaleString("en")} of ${progress.total.toLocaleString("en")} read twice`;
}

/** A task's items by state (ADR-0029): each item takes two readings from two people. */
export function TaskProgressCard({ progress }: { progress: TaskProgressOut }) {
  return (
    <Card data-testid="task-progress">
      <CardHeader>
        <CardTitle>Progress</CardTitle>
        <CardDescription>
          Each item takes two readings, from two people.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="space-y-1">
          <ReadProgressBar progress={progress} />
          <p
            className="text-xs text-muted-foreground tabular-nums"
            data-testid="read-progress-text"
          >
            {readTwiceText(progress)}
          </p>
        </div>
        <dl className="grid grid-cols-[7rem_3rem_minmax(0,1fr)] gap-x-3 gap-y-1 text-sm">
          {ITEM_STATES.map((state) => (
            <div key={state} className="contents">
              <dt className="text-muted-foreground">{itemStateLabel(state)}</dt>
              <dd
                className={cn(
                  "text-right font-medium tabular-nums",
                  progress[state] === 0 && "font-normal text-muted-foreground",
                )}
                data-testid={`progress-${state}`}
              >
                {progress[state].toLocaleString("en")}
              </dd>
              <dd className="text-xs leading-5 text-muted-foreground">
                {STATE_HINTS[state]}
              </dd>
            </div>
          ))}
        </dl>
      </CardContent>
    </Card>
  );
}
