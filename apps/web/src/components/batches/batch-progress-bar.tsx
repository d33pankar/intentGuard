import type { BatchProgressOut } from "@intentguard/api-client";
import { ProgressBar } from "@/components/shared/progress-bar";
import { settledPercent } from "@/lib/batches";

/** How many of a batch's records are settled, as a progress bar. */
export function BatchProgressBar({
  progress,
  label = "Records settled",
  className,
}: {
  progress: Pick<BatchProgressOut, "settled" | "total">;
  /** What the bar is read out as: in a list of batches, the batch's name too. */
  label?: string;
  className?: string;
}) {
  return (
    <ProgressBar
      percent={settledPercent(progress)}
      label={label}
      testId="batch-progress"
      className={className}
    />
  );
}
