"use client";

import type {
  CommunicationFullOut,
  DecisionOut,
  WaitingWindowOut,
} from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import {
  historyAnchor,
  historyOptions,
  replacedBy,
} from "@/components/communications/decision-history";
import {
  caseLabelNote,
  DecisionInputs,
  fusedScoreNote,
} from "@/components/communications/decision-inputs";
import { WaitingLine } from "@/components/communications/waiting-line";
import { AddCaseDialog } from "@/components/datasets/add-case-dialog";
import { OverrideDialog } from "@/components/review/override-dialog";
import {
  Card,
  CardAction,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { caseOfDecision } from "@/lib/datasets/cases";
import {
  type DecisionInputRead,
  readCalibrated,
  reviewReasons,
  scoreReadText,
} from "@/lib/experiments/calibration";
import {
  fusionLabel,
  isWindowed,
  missingChannelsText,
  NO_VALID_INPUT,
  sameWindow,
  windowBoundsText,
  windowText,
} from "@/lib/windows";

/*
 * The communication page's decision: the version this communication
 * produced, or, when its scoring changed nothing in its window (ADR-0035),
 * that window's current version. The page reads the pair's history (the
 * history card's own query) to tell whether a newer version, or a newer
 * window, has replaced it since. A window that waits for more channels
 * (slice 4.8) has no version yet: the card says until when.
 */

/**
 * The scores behind a decision (ADR-0031): the score the band read for each
 * input, raw or calibrated; the aggregate, always on the model's raw scale;
 * and why an input sent the decision to review when the band could not
 * read it. A decision without inputs (a person's verdict) shows its
 * aggregate alone.
 */
function DecisionScores({
  aggregate,
  inputs,
}: {
  aggregate: number;
  inputs: readonly DecisionInputRead[];
}) {
  const reasons = reviewReasons(inputs);
  const calibrated = readCalibrated(inputs);
  return (
    <>
      {inputs.length > 0 ? (
        <>
          <dt className="text-muted-foreground">Score read</dt>
          <dd data-testid="decision-score-read">
            {inputs.map(scoreReadText).join(", ")}
            <span className="block text-xs text-muted-foreground">
              What the band and the threshold read
            </span>
          </dd>
        </>
      ) : null}
      {inputs.length === 0 || calibrated ? (
        <>
          <dt className="text-muted-foreground">
            {inputs.length === 0 ? "Score" : "Raw score"}
          </dt>
          <dd data-testid="decision-score">
            {aggregate.toFixed(2)}
            <span className="text-muted-foreground">
              {" "}
              · the model&apos;s raw scale
            </span>
          </dd>
        </>
      ) : null}
      {reasons.length > 0 ? (
        <>
          <dt className="text-muted-foreground">Review reason</dt>
          <dd data-testid="decision-review-reason">{reasons.join(" ")}</dd>
        </>
      ) : null}
    </>
  );
}

/**
 * A fused decision (ADR-0035): its window and fusion, every input it read
 * by channel (each linked to its communication, this one named), the
 * expected channels it heard nothing from, and the fused score on the raw
 * scale. The score the band read is in the reason.
 */
function FusedDecisionRows({
  decision,
  communicationId,
}: {
  decision: DecisionOut;
  communicationId: string;
}) {
  const missing = missingChannelsText(decision.missing_channels);
  // The version's own code (a window cut off with no input) and its inputs'.
  const reasons = reviewReasons([decision, ...decision.inputs]);
  return (
    <>
      <dt className="text-muted-foreground">Window</dt>
      <dd data-testid="decision-window">
        {windowText(decision)}
        {decision.fusion
          ? ` · fused by ${fusionLabel(decision.fusion).toLowerCase()}`
          : ""}
      </dd>
      <dt className="text-muted-foreground">Inputs</dt>
      <dd>
        <DecisionInputs
          inputs={decision.inputs}
          ownId={communicationId}
          linked
          fusion={decision.fusion}
        />
        {decision.review_reason === NO_VALID_INPUT ? (
          <span
            className="text-muted-foreground"
            data-testid="decision-no-inputs"
          >
            None: no channel gave a usable score before the cutoff
          </span>
        ) : null}
      </dd>
      {missing ? (
        <>
          <dt className="text-muted-foreground">Missing</dt>
          <dd data-testid="decision-missing">
            {missing}
            <span className="block text-xs text-muted-foreground">
              Expected by the policy, not heard from in the window
            </span>
          </dd>
        </>
      ) : null}
      <dt className="text-muted-foreground">Raw score</dt>
      <dd data-testid="decision-score">
        {decision.aggregate_score.toFixed(2)}
        <span className="text-muted-foreground">
          {" "}
          · {fusedScoreNote(decision.inputs, decision.fusion)}
        </span>
      </dd>
      {reasons.length > 0 ? (
        <>
          <dt className="text-muted-foreground">Review reason</dt>
          <dd data-testid="decision-review-reason">{reasons.join(" ")}</dd>
        </>
      ) : null}
    </>
  );
}

/** Whether this communication is one of a fused version's inputs; else it changed nothing there. */
function changedNothing(
  decision: DecisionOut,
  communicationId: string,
): boolean {
  return (
    isWindowed(decision) &&
    decision.inputs.length > 0 &&
    !decision.inputs.some((i) => i.communication_id === communicationId)
  );
}

export function DecisionCard({
  communication,
  decision,
  waiting = null,
  canReview,
  canResearch = false,
}: {
  communication: Pick<CommunicationFullOut, "id" | "customer" | "campaign">;
  decision: DecisionOut | null;
  /** The communication's window when it waits for more channels (slice 4.8). */
  waiting?: WaitingWindowOut | null;
  /** Whether the member may record verdicts (`reviews.decide`): offers the override. */
  canReview: boolean;
  /** Whether the member runs research (`research.manage`): offers "Add to a case task" (slice 4.9). */
  canResearch?: boolean;
}) {
  const history = useQuery({
    ...historyOptions(communication.customer.mid, communication.campaign.id),
    enabled: decision !== null,
  });
  const listed = history.data?.data?.items ?? [];
  const current = decision ? replacedBy(decision, listed) : null;
  // A rolling series that restarted after a gap waits in a new window while
  // its older window's version stays current: the card shows that version
  // as the previous window's, never as this communication's window's.
  const previous =
    decision !== null && waiting !== null && !sameWindow(decision, waiting);
  const caseOf = decision ? caseOfDecision(decision) : null;
  return (
    <Card
      data-testid="decision-card"
      data-superseded={current ? "true" : undefined}
    >
      <CardHeader>
        <CardTitle>Decision</CardTitle>
        <CardDescription>
          {decision && isWindowed(decision)
            ? "The policy's verdict for this customer in this campaign over the window, fused from every channel heard from there."
            : "The policy's verdict for this customer in this campaign."}
        </CardDescription>
        {(canReview && decision && !current) || (canResearch && caseOf) ? (
          <CardAction className="flex flex-wrap justify-end gap-2">
            {canReview && decision && !current ? (
              // The version on the card while the pair's history shows nothing
              // newer: once a version supersedes it, or the pair decides in a
              // newer window, an override would answer 409 `decision_superseded`.
              <OverrideDialog
                decision={decision}
                caseScoped={isWindowed(decision)}
                noExample={isWindowed(decision) && decision.inputs.length === 0}
              />
            ) : null}
            {canResearch && decision && caseOf ? (
              // A windowed version's case: its customer, campaign and window,
              // whichever version of the window is shown.
              <AddCaseDialog
                request={caseOf}
                windowLabel={windowText(decision)}
              />
            ) : null}
          </CardAction>
        ) : null}
      </CardHeader>
      <CardContent className="space-y-2 text-sm">
        {waiting ? (
          <WaitingLine
            window={waiting}
            className="rounded-md border border-dashed px-3 py-2"
          />
        ) : null}
        {decision && current ? (
          <p
            className="rounded-md border border-dashed bg-muted/40 px-3 py-2"
            data-testid="decision-superseded"
          >
            Superseded: the pair&apos;s current decision is{" "}
            <a className="underline" href={`#${historyAnchor(current.id)}`}>
              version {current.version}, {windowText(current)}
            </a>
            , in the history below.
          </p>
        ) : null}
        {decision && previous ? (
          <p
            className="text-muted-foreground"
            data-testid="decision-previous-window"
          >
            This communication&apos;s window has no decision yet. Shown here is
            the previous window&apos;s, version {decision.version}:{" "}
            {windowText(decision)}
            {windowBoundsText(decision)
              ? ` (${windowBoundsText(decision)})`
              : ""}
            .
          </p>
        ) : null}
        {decision && !previous && changedNothing(decision, communication.id) ? (
          <p className="text-muted-foreground" data-testid="decision-not-input">
            This communication changed nothing in its window; the window&apos;s
            decision is version {decision.version}, shown here.
          </p>
        ) : null}
        {decision ? (
          <dl className="grid grid-cols-[8rem_1fr] gap-y-1">
            <dt className="text-muted-foreground">Resolution</dt>
            <dd data-testid="decision-resolution">
              {decision.engine_resolution ?? "Needs review"}
            </dd>
            <dt className="text-muted-foreground">Stop outreach</dt>
            <dd>
              {decision.to_stop === null
                ? "undecided"
                : decision.to_stop
                  ? "yes"
                  : "no"}
            </dd>
            {isWindowed(decision) ? (
              <FusedDecisionRows
                decision={decision}
                communicationId={communication.id}
              />
            ) : (
              <DecisionScores
                aggregate={decision.aggregate_score}
                inputs={decision.inputs}
              />
            )}
            <dt className="text-muted-foreground">Version</dt>
            <dd data-testid="decision-version">
              v{decision.version} · {previous ? "previous window: " : ""}
              {windowText(decision)}
            </dd>
            <dt className="text-muted-foreground">Reason</dt>
            <dd>{decision.reason}</dd>
          </dl>
        ) : (
          <p className="text-muted-foreground" data-testid="no-decision">
            {waiting
              ? "No decision yet: its window waits."
              : "No decision yet."}
          </p>
        )}
        {decision && isWindowed(decision) ? (
          <p
            className="text-xs text-muted-foreground"
            data-testid="decision-case-note"
          >
            {caseLabelNote(decision.inputs)}
          </p>
        ) : null}
      </CardContent>
    </Card>
  );
}
