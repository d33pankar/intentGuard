import type { BackfillEstimateOut } from "@intentguard/api-client";
import {
  capText,
  charactersText,
  requestBytesText,
  startBlocker,
} from "@/lib/backfills";
import { counted } from "@/lib/batches";

function Figure({
  name,
  testId,
  children,
}: {
  name: string;
  testId: string;
  children: React.ReactNode;
}) {
  return (
    <div className="space-y-0.5">
      <dt className="text-xs text-muted-foreground">{name}</dt>
      <dd className="text-sm tabular-nums" data-testid={testId}>
        {children}
      </dd>
    </div>
  );
}

/**
 * What starting the backfill would do (`backfills_estimate`, which wrote
 * nothing): how many calls would be scored, how many provider requests that
 * is, the characters that would be sent (and whether they were measured or
 * sampled), a provider batch's size, what is left of the credential's daily
 * cap, and whether an owner's consent stands for its host. A model that
 * scores here sends nothing: its requests, characters and cap say so.
 */
export function BackfillEstimate({
  estimate,
  remote,
  mode,
}: {
  estimate: BackfillEstimateOut;
  /** Whether the model calls a provider: a local one sends nothing. */
  remote: boolean;
  /** How it would be scored: a provider batch's size is shown for a batch alone. */
  mode: string;
}) {
  const blocker = startBlocker(estimate);
  return (
    <div
      className="space-y-3 rounded-lg border px-4 py-3"
      data-testid="backfill-estimate"
    >
      <dl className="grid gap-x-6 gap-y-3 sm:grid-cols-2 lg:grid-cols-3">
        <Figure name="Calls to score" testId="backfill-estimate-count">
          {counted(estimate.count, "call", "calls")}
        </Figure>
        <Figure name="Provider requests" testId="backfill-estimate-requests">
          {remote
            ? `Up to ${counted(estimate.requests, "request", "requests")}; a call a guard decides (an opt-out, a bare reply) sends none`
            : "None: this model scores here"}
        </Figure>
        {remote ? (
          <>
            <Figure name="Text to send" testId="backfill-estimate-characters">
              {charactersText(estimate)}
            </Figure>
            {mode === "provider_batch" ? (
              <Figure name="Batch size" testId="backfill-estimate-bytes">
                {requestBytesText(estimate.request_bytes)}
              </Figure>
            ) : null}
            <Figure name="Daily cap" testId="backfill-estimate-cap">
              {capText(estimate)}
            </Figure>
            <Figure name="Owner's consent" testId="backfill-estimate-consent">
              {estimate.consent_granted
                ? "Granted for the credential's host."
                : "Not granted: nothing can be sent."}
            </Figure>
          </>
        ) : null}
      </dl>
      {blocker ? (
        <p
          className="text-sm text-destructive"
          data-testid="backfill-estimate-blocker"
        >
          {blocker}
        </p>
      ) : null}
    </div>
  );
}
