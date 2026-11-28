"use client";

import {
  type BackfillEstimateOut,
  type BackfillOut,
  type BackfillRangeIn,
  backfillsCreateMutation,
} from "@intentguard/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useActionDialog } from "@/components/batches/use-action-dialog";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { invalidateAfter } from "@/lib/api/invalidate";
import {
  backfillModePhrase,
  backfillRefusal,
  estimateOutdated,
} from "@/lib/backfills";
import { counted } from "@/lib/batches";
import { periodLabel } from "@/lib/datasets/periods";
import { providerLabel } from "@/lib/llm";

/** Where a remote model's text goes: its provider and the host the owner consented to. */
export interface Destination {
  provider: string;
  host: string;
}

interface StartBackfillDialogProps {
  modelId: string;
  /** The model as the dialog names it ("demo-tfidf wts-train-1"). */
  modelName: string;
  /** The campaign as the page names it. */
  campaign: string;
  /** The request the estimate was made for: starting sends exactly it. */
  request: BackfillRangeIn;
  estimate: BackfillEstimateOut;
  /** Where the text goes; null for a model that scores here. */
  destination: Destination | null;
  /** Whether the estimate leaves nothing in the way (`startBlocker`). */
  startable: boolean;
  /** The backfill was created. */
  onStarted: (backfill: BackfillOut) => void;
  /** What the estimate showed no longer holds: why, so a new estimate is asked for. */
  onOutdated: (message: string) => void;
}

/**
 * The confirmation before a backfill starts (slice 4.11): it repeats the
 * count the member saw and says plainly what starting does: only shadow rows
 * are written and nothing decides; every request counts against the
 * credential's daily cap; in provider-batch mode the provider holds the
 * texts until its batch ends and keeps its results for its own retention
 * period.
 *
 * Starting sends the estimate's `count_token`, so the API refuses a start
 * the member did not see: 422 `backfill_changed` (or any other refusal that
 * makes the estimate worthless, such as a consent revoked meanwhile) closes
 * the dialog and asks for a new estimate. A refusal that does not (another
 * backfill is running) stays in the dialog.
 */
export function StartBackfillDialog({
  modelId,
  modelName,
  campaign,
  request,
  estimate,
  destination,
  startable,
  onStarted,
  onOutdated,
}: StartBackfillDialogProps) {
  const queryClient = useQueryClient();
  const create = useMutation({
    ...backfillsCreateMutation(),
    onSuccess: () => {
      void invalidateAfter(queryClient, "backfillStarted");
    },
    onError: () => {
      void invalidateAfter(queryClient, "backfillRefused");
    },
  });
  const dialog = useActionDialog({
    pending: create.isPending,
    onOpen: () => create.reset(),
  });
  const batch = request.mode === "provider_batch";
  const confirm = () =>
    dialog.once((settled) =>
      create.mutate(
        {
          path: { model_id: modelId },
          body: { ...request, count_token: estimate.count_token },
        },
        {
          onSuccess: (data) => {
            dialog.succeeded();
            if (data.data) {
              onStarted(data.data);
            }
          },
          onError: (error) => {
            if (estimateOutdated(error)) {
              dialog.succeeded();
              onOutdated(backfillRefusal(error));
            } else {
              dialog.setNotice(backfillRefusal(error));
            }
          },
          onSettled: settled,
        },
      ),
    );
  const remaining =
    estimate.cap_remaining === null
      ? ""
      : ` of the ${estimate.cap_remaining.toLocaleString("en")} left today (UTC)`;

  return (
    <>
      <Button
        ref={dialog.trigger}
        type="button"
        disabled={!startable}
        onClick={() => dialog.onOpenChange(true)}
        data-testid="backfill-review"
      >
        Review and start
      </Button>
      <Dialog
        open={dialog.open}
        onOpenChange={dialog.onOpenChange}
        onOpenChangeComplete={dialog.onOpenChangeComplete}
      >
        <DialogContent
          className="sm:max-w-lg"
          data-testid="start-backfill-dialog"
          initialFocus={dialog.dismiss}
          finalFocus={dialog.finalFocus}
        >
          <DialogHeader>
            <DialogTitle>
              Score {counted(estimate.count, "past call", "past calls")} with{" "}
              {modelName}?
            </DialogTitle>
            <DialogDescription data-testid="start-backfill-count">
              {counted(estimate.count, "call", "calls")} of {campaign},{" "}
              {periodLabel(request.range_from, request.range_to)}, will be
              scored {backfillModePhrase(request.mode ?? "jobs")}.
            </DialogDescription>
          </DialogHeader>
          <ul className="list-disc space-y-2 pl-5 text-sm">
            <li data-testid="start-shadow-only">
              Only shadow rows are written. Nothing this scoring says decides
              anything: no decision, review or stop changes.
            </li>
            {destination ? (
              <>
                <li data-testid="start-cap">
                  Every request counts against the credential&apos;s daily cap:
                  up to {counted(estimate.requests, "request", "requests")}
                  {remaining}
                  {batch
                    ? ", all of them on the day the batch is submitted."
                    : ", each on the day it is sent."}
                </li>
                <li data-testid="start-destination">
                  The customer&apos;s turns of each call are sent to{" "}
                  <span className="font-mono">{destination.host}</span> (
                  {providerLabel(destination.provider)}), masked as far as
                  masking reaches, under the consent an owner gave for that
                  host.
                </li>
              </>
            ) : (
              <li data-testid="start-local">
                This model scores here: no request leaves IntentGuard and no
                daily cap applies.
              </li>
            )}
            {batch ? (
              <li data-testid="start-batch">
                In batch mode the provider holds the texts until its batch ends,
                and keeps the batch&apos;s results for its own retention period.
                The consent statement says how long, where it is known.
              </li>
            ) : null}
            <li>
              You can cancel it while it runs: what has not been sent is not
              sent.
            </li>
          </ul>
          <output
            className="min-h-4 text-sm text-destructive"
            data-testid="start-backfill-notice"
          >
            {dialog.notice}
          </output>
          <DialogFooter>
            <DialogClose
              ref={dialog.dismiss}
              render={
                <Button
                  type="button"
                  variant="outline"
                  disabled={create.isPending}
                />
              }
            >
              Keep editing
            </DialogClose>
            <Button
              type="button"
              onClick={confirm}
              disabled={create.isPending}
              data-testid="backfill-start"
            >
              {create.isPending
                ? "Starting…"
                : `Score ${counted(estimate.count, "call", "calls")}`}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
