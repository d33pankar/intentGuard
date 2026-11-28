"use client";

import type { BackfillOut } from "@intentguard/api-client";
import { useRef } from "react";
import { CancelBackfillDialog } from "@/components/backfills/cancel-backfill-dialog";
import { useBackfill } from "@/components/backfills/use-backfill";
import { ProgressBar } from "@/components/shared/progress-bar";
import {
  backfillErrorText,
  backfillModeLabel,
  backfillStatusLabel,
  isUnsettled,
  phaseText,
  progressText,
  settledPercent,
} from "@/lib/backfills";
import { periodLabel } from "@/lib/datasets/periods";
import { formatDate } from "@/lib/format";
import { cn } from "@/lib/utils";

/**
 * How each status is drawn, in neutral Palette 2 tones (the decision colours
 * belong to decision pills): at work in sky, done in mist, stopped or
 * failed receding or standing out as a batch's do.
 */
const TONE: Readonly<Record<string, string>> = {
  running: "bg-brand-sky/10 text-brand-blue ring-brand-sky/40",
  completed: "bg-brand-mist text-brand-navy ring-brand-sky/30",
  cancelled: "bg-background text-muted-foreground ring-border",
  failed: "bg-brand-navy text-white ring-brand-navy",
};

const OTHER_TONE = "bg-background text-muted-foreground ring-border";

function StatusPill({ backfill }: { backfill: BackfillOut }) {
  return (
    <span
      data-testid="backfill-status"
      data-status={backfill.status}
      data-settled={isUnsettled(backfill) ? "false" : "true"}
      className={cn(
        "inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset",
        Object.hasOwn(TONE, backfill.status)
          ? TONE[backfill.status]
          : OTHER_TONE,
      )}
    >
      {isUnsettled(backfill) ? (
        <span
          aria-hidden="true"
          className="size-1.5 animate-pulse rounded-full bg-brand-sky motion-reduce:animate-none"
        />
      ) : null}
      {backfillStatusLabel(backfill)}
    </span>
  );
}

/**
 * One backfill of the model: its campaign and period, its mode and style,
 * who started it and when, its progress (`done`, `failed`, `total`), what it
 * is doing or how it ended, the first failure's code in words, and, while it
 * runs, a button to cancel it. A backfill that has not settled is read again
 * every few seconds (`useBackfill`) and shown as it moves.
 */
export function BackfillRow({
  backfill: listed,
  campaign,
}: {
  backfill: BackfillOut;
  /** The campaign as the page names it ("Gold Card · Default"). */
  campaign: string;
}) {
  const backfill = useBackfill(listed);
  // Focus lands here once the backfill is cancelled and its button is gone.
  const heading = useRef<HTMLParagraphElement>(null);
  const error = backfillErrorText(backfill.error_code);
  const who = backfill.created_by?.display_name || backfill.created_by?.email;
  const name = `${campaign}, ${periodLabel(backfill.range_from, backfill.range_to)}`;
  return (
    <li
      className="space-y-2 py-4"
      data-testid="backfill-row"
      data-id={backfill.id}
      data-status={backfill.status}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <StatusPill backfill={backfill} />
          <p
            ref={heading}
            tabIndex={-1}
            className="text-sm font-medium outline-none"
            data-testid="backfill-name"
          >
            {name}
          </p>
        </div>
        <CancelBackfillDialog
          backfill={backfill}
          label={name}
          returnFocus={heading}
        />
      </div>
      <p className="text-xs text-muted-foreground" data-testid="backfill-meta">
        {backfillModeLabel(backfill.mode)}
        {backfill.prompt_style ? ` · ${backfill.prompt_style} style` : ""} · up
        to {backfill.limit.toLocaleString("en")} calls
        {who ? ` · started by ${who}` : ""}, {formatDate(backfill.created_at)}
      </p>
      <ProgressBar
        percent={settledPercent(backfill)}
        label={`Calls settled in ${name}`}
        testId="backfill-progress"
      />
      <p className="text-sm tabular-nums" data-testid="backfill-progress-text">
        {progressText(backfill)}
      </p>
      <p className="text-xs text-muted-foreground" data-testid="backfill-phase">
        {phaseText(backfill)}
      </p>
      {error ? (
        <p className="text-sm" data-testid="backfill-error">
          {error}{" "}
          <span className="font-mono text-xs text-muted-foreground">
            {backfill.error_code}
          </span>
        </p>
      ) : null}
    </li>
  );
}
