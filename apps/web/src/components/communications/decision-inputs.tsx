import type { DecisionInputOut, DecisionOut } from "@intentguard/api-client";
import Link from "next/link";
import { channelName } from "@/lib/communications";
import { cn } from "@/lib/utils";
import {
  anyCounted,
  availabilityText,
  fusedByLearned,
  fusionLabel,
  inputReasonText,
  isWindowed,
  missingChannelsText,
  shareText,
  windowText,
} from "@/lib/windows";

/*
 * What a decision version read (ADR-0035): its inputs by channel, each with
 * the score the band read, its kind, its share of the fused score (its
 * renormalized weight) and what it was to the fused score; a windowed version's window, fusion and missing
 * channels. A per-communication version has one input, weighing 1. Under a
 * learned fusion (slice 4.9) the score is the learned fusion of the inputs,
 * not a weighted sum, so no input shows a share.
 */

/** One input in words, its channel first. */
function InputLine({
  input,
  ownId,
  linked,
  learned,
}: {
  input: DecisionInputOut;
  ownId?: string;
  linked: boolean;
  /** Fused by learned numbers: its `weight_used` does not weigh the score. */
  learned: boolean;
}) {
  const own = input.communication_id === ownId;
  const channel = channelName(input.channel);
  return (
    <li
      data-testid="decision-input"
      data-channel={input.channel}
      data-availability={input.availability}
      className="flex flex-wrap items-baseline gap-x-2"
    >
      <span className="font-medium">
        {linked && !own ? (
          <Link
            className="underline"
            href={`/communications/${input.communication_id}`}
          >
            {channel}
          </Link>
        ) : (
          channel
        )}
      </span>
      <span>
        {input.score_used.toFixed(2)} {input.score_kind}
      </span>
      <span className="text-muted-foreground">
        {learned ? null : <>share {shareText(input.weight_used)} · </>}
        {availabilityText(input.availability)}
        {inputReasonText(input.review_reason)
          ? ` · ${inputReasonText(input.review_reason)}`
          : ""}
        {own ? " · this communication" : ""}
      </span>
    </li>
  );
}

/** A version's inputs, one line each; links open each input's communication. */
export function DecisionInputs({
  inputs,
  ownId,
  linked = false,
  fusion,
  className,
}: {
  inputs: readonly DecisionInputOut[];
  /** The communication the page shows: its input is named, not linked. */
  ownId?: string;
  linked?: boolean;
  /** The version's fusion: under `learned`, no input shows a share. */
  fusion?: string | null;
  className?: string;
}) {
  if (inputs.length === 0) {
    return null;
  }
  return (
    <ul className={cn("space-y-0.5", className)} data-testid="decision-inputs">
      {inputs.map((input) => (
        <InputLine
          key={input.assessment_id}
          input={input}
          ownId={ownId}
          linked={linked}
          learned={fusedByLearned(fusion)}
        />
      ))}
    </ul>
  );
}

/** A windowed version's window, fusion and missing channels in one line, or null. */
export function windowFacts(
  decision: Pick<
    DecisionOut,
    "window_id" | "window_start" | "window_end" | "fusion" | "missing_channels"
  >,
): string | null {
  if (!isWindowed(decision)) {
    return null;
  }
  const missing = missingChannelsText(decision.missing_channels);
  return [
    windowText(decision),
    decision.fusion
      ? `fused by ${fusionLabel(decision.fusion).toLowerCase()}`
      : null,
    missing ? `missing ${missing}` : null,
  ]
    .filter(Boolean)
    .join(" · ");
}

/**
 * What a fused version's stored score is: the counted inputs' raw scores
 * weighted by their shares, or under a learned fusion (slice 4.9) the
 * learned fusion of the inputs, never a weighted sum; when no input
 * counted, the no-signal 0.5.
 */
export function fusedScoreNote(
  inputs: readonly Pick<DecisionInputOut, "availability">[],
  fusion?: string | null,
): string {
  if (!anyCounted(inputs)) {
    return "no input counted; 0.50 is the no-signal score";
  }
  return fusedByLearned(fusion)
    ? "the learned fusion of the counted inputs' raw scores, not a weighted sum"
    : "the counted inputs' raw scores, weighted by their shares";
}

/**
 * A verdict on a version with no input (a window cut off with nothing scored,
 * slice 4.8, and the verdicts after it) keeps no labelled example.
 */
export const NO_EXAMPLE_NOTE =
  "No labelled example is kept: there is no scored text to attach it to; the verdict is recorded on the review.";

/** What a verdict on a fused version keeps: the case's label, or nothing without an input. */
export function caseLabelNote(inputs: readonly unknown[]): string {
  return inputs.length === 0 ? NO_EXAMPLE_NOTE : CASE_LABEL_NOTE;
}

/** The verdict on a fused version labels the case, not one of its texts (ADR-0035). */
export const CASE_LABEL_NOTE =
  "A verdict on this decision labels the case (this customer, campaign and window, over every input), not one text: its labelled example is kept as the case's, never as a label of a single communication.";
