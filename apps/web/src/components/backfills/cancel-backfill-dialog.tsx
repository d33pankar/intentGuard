"use client";

import {
  type BackfillOut,
  backfillsCancelMutation,
  backfillsGetQueryKey,
} from "@intentguard/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import type { RefObject } from "react";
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
import { problemCode } from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";
import {
  backfillModeLabel,
  backfillRefusal,
  isCancellable,
  settledCount,
} from "@/lib/backfills";
import { counted } from "@/lib/batches";

/**
 * Stop a backfill that is running (slice 4.11): what has not been sent is
 * not sent. Jobs mode drops the jobs still waiting (one a worker holds
 * finishes); a provider batch is asked to cancel, and the answers to the
 * requests the provider had already processed are stored when it ends, since
 * they were sent and counted. The shadow rows already written stay. There is
 * no way back, so the dialog asks first.
 *
 * The dialog stays mounted whatever the backfill's status, so an answer (409
 * `backfill_not_running`: it ended meanwhile) stays on screen while the page
 * reads it again.
 */
export function CancelBackfillDialog({
  backfill,
  label,
  returnFocus,
}: {
  backfill: Pick<
    BackfillOut,
    "id" | "status" | "mode" | "total" | "done" | "failed"
  >;
  /** The backfill as the page names it, for the button's accessible name. */
  label: string;
  /**
   * Where focus goes once the backfill is cancelled and its button is gone:
   * the row's heading, so the keyboard does not fall to the page's start.
   */
  returnFocus?: RefObject<HTMLElement | null>;
}) {
  const queryClient = useQueryClient();
  const cancel = useMutation({
    ...backfillsCancelMutation(),
    onSuccess: (data) => {
      if (data.data) {
        // The page shows it cancelled at once.
        queryClient.setQueryData(
          backfillsGetQueryKey({ path: { backfill_id: backfill.id } }),
          data,
        );
      }
      void invalidateAfter(queryClient, "backfillCancelled");
    },
    onError: (error) => {
      if (problemCode(error) === "backfill_not_running") {
        void invalidateAfter(queryClient, "backfillRefused");
      }
    },
  });
  const dialog = useActionDialog({
    pending: cancel.isPending,
    returnFocus,
    onOpen: () => cancel.reset(),
  });
  const confirm = () =>
    dialog.once((settled) =>
      cancel.mutate(
        { path: { backfill_id: backfill.id } },
        {
          onSuccess: dialog.succeeded,
          onError: (error) => dialog.setNotice(backfillRefusal(error)),
          onSettled: settled,
        },
      ),
    );
  const waiting = Math.max(backfill.total - settledCount(backfill), 0);
  const batch = backfill.mode === "provider_batch";

  return (
    <>
      {isCancellable(backfill) ? (
        <Button
          ref={dialog.trigger}
          type="button"
          variant="outline"
          size="sm"
          aria-label={`Cancel ${label}`}
          onClick={() => dialog.onOpenChange(true)}
        >
          Cancel
        </Button>
      ) : null}
      <Dialog
        open={dialog.open}
        onOpenChange={dialog.onOpenChange}
        onOpenChangeComplete={dialog.onOpenChangeComplete}
      >
        <DialogContent
          className="sm:max-w-md"
          data-testid="cancel-backfill-dialog"
          initialFocus={dialog.dismiss}
          finalFocus={dialog.finalFocus}
        >
          <DialogHeader>
            <DialogTitle>Cancel this backfill?</DialogTitle>
            <DialogDescription>
              {backfillModeLabel(backfill.mode)}:{" "}
              {counted(waiting, "call has", "calls have")} not settled yet.
            </DialogDescription>
          </DialogHeader>
          <ul className="list-disc space-y-1 pl-5 text-sm">
            <li>What has not been sent is not sent.</li>
            {batch ? (
              <li>
                The provider is asked to stop its batch. The answers to the
                requests it had already processed are stored when the batch
                ends, since they were sent and count against the daily cap.
              </li>
            ) : (
              <li>
                A job a worker already holds finishes, and its request counts
                against the daily cap.
              </li>
            )}
            <li>
              The shadow rows already written stay, and the backfill cannot be
              resumed: start another to score the rest.
            </li>
          </ul>
          <output
            className="min-h-4 text-sm text-destructive"
            data-testid="cancel-backfill-notice"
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
                  disabled={cancel.isPending}
                />
              }
            >
              Keep it running
            </DialogClose>
            <Button
              type="button"
              variant="destructive"
              onClick={confirm}
              disabled={cancel.isPending}
            >
              {cancel.isPending ? "Cancelling…" : "Cancel the backfill"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
