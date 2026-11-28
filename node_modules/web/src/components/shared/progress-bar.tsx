import { cn } from "@/lib/utils";

/**
 * How much of some work is done, as a bar in the brand's sky: a native
 * progress element, which assistive technology reads as a percentage under
 * its label. The caller writes the numbers beside it.
 */
export function ProgressBar({
  percent,
  label,
  testId,
  className,
}: {
  /** 0 to 100. */
  percent: number;
  /** What the bar is read out as. */
  label: string;
  testId?: string;
  className?: string;
}) {
  return (
    <progress
      aria-label={label}
      data-testid={testId}
      max={100}
      value={percent}
      className={cn(
        "block h-2 w-full appearance-none overflow-hidden rounded-full bg-muted",
        "[&::-webkit-progress-bar]:bg-muted [&::-webkit-progress-value]:rounded-full [&::-webkit-progress-value]:bg-brand-sky [&::-moz-progress-bar]:rounded-full [&::-moz-progress-bar]:bg-brand-sky",
        className,
      )}
    />
  );
}
