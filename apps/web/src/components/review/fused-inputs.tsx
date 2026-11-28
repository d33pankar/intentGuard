"use client";

import {
  type CommunicationDetailOut,
  communicationsGetOptions,
  type DecisionInputOut,
  type DecisionOut,
} from "@intentguard/api-client";
import { type UseQueryResult, useQueries } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";
import { PurgedNotice } from "@/components/communications/communication-cards";
import {
  caseLabelNote,
  fusedScoreNote,
  windowFacts,
} from "@/components/communications/decision-inputs";
import { EvidenceView } from "@/components/communications/evidence-view";
import { ModelVerdict } from "@/components/review/queue-badges";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { problemMessage } from "@/lib/api/errors";
import { channelName } from "@/lib/communications";
import { formatCommunicationTime } from "@/lib/format";
import {
  availabilityText,
  fusedByLearned,
  inputReasonText,
  shareText,
} from "@/lib/windows";

/*
 * A fused decision under review (ADR-0035): every input it read in its
 * window, each with its communication's text and the evidence of its
 * assessment (`communications_get`), so the reviewer judges the case, not
 * the newest text alone. The first EAGER_INPUTS are read at once; a later
 * one when the reviewer asks for its text.
 */

type Read = UseQueryResult<
  { data?: CommunicationDetailOut | null } | undefined
>;

/** How many inputs a fused version read, in a sentence. */
function inputsSentence(count: number): string {
  if (count === 0) {
    return "It read no input: no channel in its window gave a usable score before the cutoff.";
  }
  return count === 1
    ? "It read one input in its window."
    : `It read ${count} inputs in its window, listed below with their texts.`;
}

/** The fused decision itself: its window, fusion and missing channels, and what a verdict labels. */
export function FusedDecisionCard({ decision }: { decision: DecisionOut }) {
  return (
    <Card data-testid="fused-decision">
      <CardHeader>
        <CardTitle>Fused decision</CardTitle>
        <CardDescription data-testid="fused-decision-window">
          {windowFacts(decision)}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-2 text-sm">
        <p>
          {inputsSentence(decision.inputs.length)} Its raw score is{" "}
          <span data-testid="fused-decision-score">
            {decision.aggregate_score.toFixed(2)}
          </span>
          : {fusedScoreNote(decision.inputs, decision.fusion)}.
        </p>
        <p className="text-muted-foreground" data-testid="review-case-note">
          {caseLabelNote(decision.inputs)}
        </p>
      </CardContent>
    </Card>
  );
}

/** How many inputs' texts the page reads at once; each later one waits for "Show text". */
export const EAGER_INPUTS = 6;

/**
 * One input's communication, under a key of its own: a verdict marks
 * `communicationsGet` stale on every screen, and the texts and evidence a
 * recorded decision read do not change with it, so the inputs are never
 * all read again after one.
 */
function inputRead(communicationId: string, enabled: boolean) {
  const options = communicationsGetOptions({
    path: { communication_id: communicationId },
  });
  const [key] = options.queryKey;
  return {
    ...options,
    queryKey: [{ ...key, _id: "fusedInputRead" }] as typeof options.queryKey,
    staleTime: Number.POSITIVE_INFINITY,
    enabled,
  };
}

/** Every input of the decision, each read from its communication: the first few at once. */
export function FusedInputs({ decision }: { decision: DecisionOut }) {
  const [shown, setShown] = useState<ReadonlySet<string>>(() => new Set());
  const wanted = decision.inputs.map(
    (input, index) => index < EAGER_INPUTS || shown.has(input.communication_id),
  );
  const reads = useQueries({
    queries: decision.inputs.map((input, index) =>
      inputRead(input.communication_id, wanted[index]),
    ),
  }) as Read[];
  const show = (communicationId: string) =>
    setShown((before) => new Set([...before, communicationId]));
  return (
    <Card data-testid="fused-inputs">
      <CardHeader>
        <CardTitle>Inputs</CardTitle>
        <CardDescription>
          Every communication the decision read in its window, by channel, each
          with its text and the evidence of its assessment. A channel not heard
          from is left out, never counted as zero.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {decision.inputs.length === 0 ? (
          // A window cut off with nothing scored in it (slice 4.8): every
          // communication failed or was skipped, so there is no text to read.
          <p
            className="text-sm text-muted-foreground"
            data-testid="fused-inputs-none"
          >
            No input to read: every communication in the window failed or was
            skipped before the cutoff, so the case has no scored text. A verdict
            still decides the window.
          </p>
        ) : null}
        {decision.inputs.map((input, index) => (
          <FusedInput
            key={input.assessment_id}
            input={input}
            read={wanted[index] ? reads[index] : undefined}
            learned={fusedByLearned(decision.fusion)}
            onShow={() => show(input.communication_id)}
          />
        ))}
      </CardContent>
    </Card>
  );
}

function FusedInput({
  input,
  read,
  learned,
  onShow,
}: {
  input: DecisionInputOut;
  /** Its communication's read, or none until the reviewer asks for it. */
  read: Read | undefined;
  /** Fused by learned numbers: its `weight_used` does not weigh the score. */
  learned: boolean;
  onShow: () => void;
}) {
  const detail = read?.data?.data ?? null;
  return (
    <section
      className="space-y-2 rounded-lg border p-3"
      data-testid="fused-input"
      data-channel={input.channel}
      data-availability={input.availability}
    >
      <header className="flex flex-wrap items-baseline justify-between gap-2">
        <h3 className="text-sm font-medium">
          <Link
            className="underline"
            href={`/communications/${input.communication_id}`}
          >
            {channelName(input.channel)}
          </Link>
          {detail ? (
            <span className="font-normal text-muted-foreground">
              {" "}
              · {formatCommunicationTime(detail.communication)}
            </span>
          ) : null}
        </h3>
        <p
          className="text-xs text-muted-foreground"
          data-testid="fused-input-reading"
        >
          {input.score_used.toFixed(2)} {input.score_kind} ·{" "}
          {learned ? null : <>share {shareText(input.weight_used)} · </>}
          {availabilityText(input.availability)}
          {inputReasonText(input.review_reason)
            ? ` · ${inputReasonText(input.review_reason)}`
            : ""}
        </p>
      </header>
      {read ? (
        <InputBody input={input} read={read} detail={detail} />
      ) : (
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={onShow}
          data-testid="fused-input-show"
        >
          Show text
        </Button>
      )}
    </section>
  );
}

function InputBody({
  input,
  read,
  detail,
}: {
  input: DecisionInputOut;
  read: Read;
  detail: CommunicationDetailOut | null;
}) {
  if (read.isPending) {
    return (
      <Skeleton className="h-16 w-full" data-testid="fused-input-loading" />
    );
  }
  if (read.isError || !detail) {
    return (
      <p className="text-sm text-destructive" data-testid="fused-input-error">
        {problemMessage(read.error, "Communication not found")}
      </p>
    );
  }
  const { communication, assessment } = detail;
  return (
    <div className="space-y-2 text-sm">
      {assessment ? (
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-muted-foreground">Model</span>
          <ModelVerdict assessment={assessment} />
          {assessment.id === input.assessment_id ? null : (
            <span
              className="text-xs text-muted-foreground"
              data-testid="fused-input-rescored"
            >
              Its latest assessment; the decision read an earlier one.
            </span>
          )}
        </div>
      ) : null}
      {assessment ? <EvidenceView evidence={assessment.evidence} /> : null}
      {communication.has_text && communication.text ? (
        <pre
          className="max-h-64 overflow-auto whitespace-pre-wrap rounded-md bg-muted/40 p-3 font-mono text-xs"
          data-testid="fused-input-text"
        >
          {communication.text}
        </pre>
      ) : (
        <PurgedNotice purgedAt={communication.text_purged_at} />
      )}
    </div>
  );
}
