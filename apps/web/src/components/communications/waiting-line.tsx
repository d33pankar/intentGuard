import { cn } from "@/lib/utils";
import {
  utcText,
  WAITING_NOTE,
  type WaitingWindow,
  windowText,
} from "@/lib/windows";

/**
 * A window that waits for more channels (slice 4.8, ADR-0035): "Waiting for
 * another channel until <cutoff>", in UTC as windows are cut, which window,
 * and what happens at the cutoff. The communication page shows its own
 * window's; the campaign status card each waiting window of a pair, soonest
 * cutoff first, as the API lists them, with the note shortened (`compact`)
 * and in full on hover.
 */
export function WaitingLine({
  window,
  compact = false,
  className,
}: {
  window: WaitingWindow;
  compact?: boolean;
  className?: string;
}) {
  const name = windowText(window);
  return (
    <div
      className={cn("text-sm", className)}
      data-testid="waiting-line"
      data-window={window.window_id}
      title={compact ? `${name}. ${WAITING_NOTE}` : undefined}
    >
      <p data-testid="waiting-until">
        Waiting for another channel until{" "}
        <time dateTime={window.cutoff_at}>
          {utcText(window.cutoff_at) ?? "its cutoff"}
        </time>
      </p>
      <p className="text-xs text-muted-foreground" data-testid="waiting-note">
        {compact
          ? `${name}; at the cutoff it decides with what it has`
          : `${name}. ${WAITING_NOTE}`}
      </p>
    </div>
  );
}
