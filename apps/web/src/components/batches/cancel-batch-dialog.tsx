"use client";

import {
  type BatchOut,
  batchesCancelMutation,
  batchesGetQueryKey,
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
import { problemCode, problemMessage } from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";
import { counted, isCancellable } from "@/lib/batches";

/**
 * Stop a batch that was a mistake (slice 3.1): its records not yet ingested
 * are cancelled and give up their text; the communications it created stay
 * and are scored. There is no way back, so the dialog asks first.
 *
 * The button shows while the batch is open or processing. The dialog stays
 * mounted, so a batch that ends while it is open keeps the API's answer on
 * screen (409 `batch_finished`) while the page reads it again; the rest is
 * `useActionDialog`'s, focus moving to `returnFocus` after a cancel.
 */
export function CancelBatchDialog({
  batch,
  returnFocus,
}: {
  batch: Pick<BatchOut, "id" | "status" | "progress">;
  returnFocus?: RefObject<HTMLElement | null>;
}) {
  const queryClient = useQueryClient();
  const detailKey = batchesGetQueryKey({ path: { batch_id: batch.id } });
  const cancel = useMutation({
    ...batchesCancelMutation(),
    onSuccess: (data) => {
      if (data.data) {
        // The page shows the cancelled batch at once.
        queryClient.setQueryData(detailKey, data);
      }
      invalidateAfter(queryClient, "batchCancelled");
    },
    onError: (error) => {
      if (problemCode(error) === "batch_finished") {
        // It ended meanwhile: the page reads it again and shows how.
        queryClient.invalidateQueries({ queryKey: detailKey });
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
        { path: { batch_id: batch.id } },
        {
          onSuccess: dialog.succeeded,
          onError: (error) => dialog.setNotice(problemMessage(error)),
          onSettled: settled,
        },
      ),
    );
  const waiting = batch.progress.records.pending;

  return (
    <>
      {isCancellable(batch.status) ? (
        <Button
          ref={dialog.trigger}
          variant="outline"
          onClick={() => dialog.onOpenChange(true)}
        >
          Cancel batch
        </Button>
      ) : null}
      <Dialog
        open={dialog.open}
        onOpenChange={dialog.onOpenChange}
        onOpenChangeComplete={dialog.onOpenChangeComplete}
      >
        <DialogContent
          className="sm:max-w-md"
          data-testid="cancel-batch-dialog"
          initialFocus={dialog.dismiss}
          finalFocus={dialog.finalFocus}
        >
          <DialogHeader>
            <DialogTitle>Cancel this batch?</DialogTitle>
            <DialogDescription>
              {counted(waiting, "record is", "records are")} still waiting to be
              ingested.
            </DialogDescription>
          </DialogHeader>
          <ul className="list-disc space-y-1 pl-5">
            <li>
              Records not yet ingested are cancelled, and their text is
              discarded.
            </li>
            <li>
              Communications the batch already created stay, and are scored.
            </li>
            <li>
              A cancelled batch cannot be resumed; upload the file again to
              start over.
            </li>
          </ul>
          <output
            className="min-h-4 text-sm text-destructive"
            data-testid="cancel-batch-notice"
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
              {cancel.isPending ? "Cancelling…" : "Cancel the batch"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
