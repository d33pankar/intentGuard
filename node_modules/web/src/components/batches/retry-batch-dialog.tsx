"use client";

import {
  type BatchesGetResponse,
  type BatchOut,
  type BatchRetryOut,
  batchesGetQueryKey,
  batchesRetryMutation,
} from "@intentguard/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { type RefObject, useState } from "react";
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
import { problemCode, problemMessage } from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";
import { canRetry, isLive, retryCounts, retrySummary } from "@/lib/batches";
import { CONFLICTS_TAB_HREF } from "@/lib/reviews";

/** Whether a retry took nothing up: the API counts what it queued again. */
function tookNothingUp(
  answer: Pick<BatchRetryOut, "records" | "scoring">,
): boolean {
  return answer.records + answer.scoring === 0;
}

/** Said when a retry took nothing up: the failures had no text left to try. */
export const NOTHING_RETRIED =
  "Nothing was retried: the records and communications that failed no longer hold their text.";

/**
 * Try a batch's failures again (slice 3.2, ADR-0026): its records that
 * failed, or were refused as identity conflicts, are ingested again from
 * their text, and its communications whose scoring failed are scored
 * again. The batch goes back to processing and its page follows it again.
 *
 * - The button shows for a processing or completed batch with a failure.
 * - An identity conflict is refused again while it stays open: the dialog
 *   points to the review queue's conflicts tab.
 * - 409 `batch_not_retryable` (the batch was cancelled or ended otherwise
 *   meanwhile) stays in the dialog while the page reads the batch again.
 * - The API counts what it queued again: none at all means nothing was left
 *   to try (retention removed the text), and the dialog says so. A batch
 *   that answers already settled (a fast worker finished what was queued)
 *   was retried all the same, and what its records changed is stale.
 */
export function RetryBatchDialog({
  batch,
  returnFocus,
}: {
  batch: Pick<BatchOut, "id" | "status" | "progress">;
  returnFocus?: RefObject<HTMLElement | null>;
}) {
  const queryClient = useQueryClient();
  const [emptyHanded, setEmptyHanded] = useState(false);
  const detailKey = batchesGetQueryKey({ path: { batch_id: batch.id } });
  const retry = useMutation({
    ...batchesRetryMutation(),
    onSuccess: (data) => {
      const answer = data.data;
      if (answer) {
        // The page shows the batch processing again, and follows it.
        queryClient.setQueryData<BatchesGetResponse>(detailKey, (cached) => ({
          ...cached,
          success: true,
          data: answer.batch,
        }));
      }
      invalidateAfter(queryClient, "batchRetried");
      if (answer && !tookNothingUp(answer) && !isLive(answer.batch)) {
        // Settled before the answer: the page sees no live phase to end.
        invalidateAfter(queryClient, "batchFinished");
      }
    },
    onError: (error) => {
      if (problemCode(error) === "batch_not_retryable") {
        // It changed meanwhile: the page reads it again and shows how.
        queryClient.invalidateQueries({ queryKey: detailKey });
      }
    },
  });
  const dialog = useActionDialog({
    pending: retry.isPending,
    returnFocus,
    onOpen: () => {
      setEmptyHanded(false);
      retry.reset();
    },
  });
  const confirm = () =>
    dialog.once((settled) =>
      retry.mutate(
        { path: { batch_id: batch.id } },
        {
          onSuccess: (data) => {
            if (data.data && tookNothingUp(data.data)) {
              setEmptyHanded(true);
              return;
            }
            dialog.succeeded();
          },
          onError: (error) => dialog.setNotice(problemMessage(error)),
          onSettled: settled,
        },
      ),
    );
  const counts = retryCounts(batch.progress);

  return (
    <>
      {canRetry(batch) ? (
        <Button
          ref={dialog.trigger}
          variant="outline"
          onClick={() => dialog.onOpenChange(true)}
        >
          Retry failed records
        </Button>
      ) : null}
      <Dialog
        open={dialog.open}
        onOpenChange={dialog.onOpenChange}
        onOpenChangeComplete={dialog.onOpenChangeComplete}
      >
        <DialogContent
          className="sm:max-w-md"
          data-testid="retry-batch-dialog"
          initialFocus={dialog.dismiss}
          finalFocus={dialog.finalFocus}
        >
          <DialogHeader>
            <DialogTitle>Retry this batch's failures?</DialogTitle>
            <DialogDescription>{retrySummary(counts)}</DialogDescription>
          </DialogHeader>
          <ul className="list-disc space-y-1 pl-5">
            <li>
              Failed records, and records refused as identity conflicts, are
              ingested again from their text; communications that were not
              scored are scored again. The batch processes until they settle.
            </li>
            {counts.conflicts > 0 ? (
              <li data-testid="retry-conflicts">
                Resolve the identity conflicts in the{" "}
                <Link
                  className="underline underline-offset-2"
                  href={CONFLICTS_TAB_HREF}
                >
                  review queue
                </Link>{" "}
                first: a conflict still open refuses its record again.
              </li>
            ) : null}
            <li>
              A record whose text the retention window removed cannot be tried
              again.
            </li>
          </ul>
          <output
            className="text-sm text-muted-foreground"
            data-testid="retry-nothing"
          >
            {emptyHanded ? NOTHING_RETRIED : null}
          </output>
          <output
            className="min-h-4 text-sm text-destructive"
            data-testid="retry-batch-notice"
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
                  disabled={retry.isPending}
                />
              }
            >
              Not now
            </DialogClose>
            <Button
              type="button"
              onClick={confirm}
              disabled={retry.isPending || emptyHanded}
            >
              {retry.isPending ? "Retrying…" : "Retry the failures"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
