"use client";

import {
  type AnnotationTaskOut,
  annotationTasksCloseMutation,
  annotationTasksGetQueryKey,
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
import { counted } from "@/lib/batches";
import { closeRefusal } from "@/lib/datasets/tasks";

/**
 * Close an annotation task (ADR-0029): nobody annotates it any more, and it
 * can be cut into a dataset version. The API refuses while a disputed item
 * waits for an adjudication (409 `task_has_disputes`): the dialog says how
 * many wait and where to settle them, and the page reads the task again.
 *
 * The dialog's focus and dismissal follow `useActionDialog`: after a close,
 * focus goes to `returnFocus`, since the button goes with the open task.
 */
export function CloseTaskDialog({
  task,
  returnFocus,
}: {
  task: Pick<AnnotationTaskOut, "id" | "status" | "progress">;
  returnFocus?: RefObject<HTMLElement | null>;
}) {
  const queryClient = useQueryClient();
  const detailKey = annotationTasksGetQueryKey({ path: { task_id: task.id } });
  const close = useMutation({
    ...annotationTasksCloseMutation(),
    onSuccess: (data) => {
      if (data.data) {
        // The page shows the closed task at once.
        queryClient.setQueryData(detailKey, data);
      }
      invalidateAfter(queryClient, "annotationTaskClosed");
    },
    onError: (error) => {
      const code = problemCode(error);
      if (code === "task_has_disputes" || code === "task_closed") {
        // Read it again: its disputes, or that someone closed it meanwhile.
        queryClient.invalidateQueries({ queryKey: detailKey });
      }
    },
  });
  const dialog = useActionDialog({
    pending: close.isPending,
    returnFocus,
    onOpen: () => close.reset(),
  });
  const confirm = () =>
    close.mutate(
      { path: { task_id: task.id } },
      {
        onSuccess: dialog.succeeded,
        onError: (error) =>
          dialog.setNotice(closeRefusal(error, task.progress.disputed)),
      },
    );
  const { open, disputed } = task.progress;

  return (
    <>
      {task.status === "open" ? (
        <Button
          ref={dialog.trigger}
          variant="outline"
          onClick={() => dialog.onOpenChange(true)}
        >
          Close task
        </Button>
      ) : null}
      <Dialog
        open={dialog.open}
        onOpenChange={dialog.onOpenChange}
        onOpenChangeComplete={dialog.onOpenChangeComplete}
      >
        <DialogContent
          className="sm:max-w-md"
          data-testid="close-task-dialog"
          initialFocus={dialog.dismiss}
          finalFocus={dialog.finalFocus}
        >
          <DialogHeader>
            <DialogTitle>Close this task?</DialogTitle>
            <DialogDescription>
              {counted(open, "item is", "items are")} still open, and{" "}
              {counted(disputed, "disputed item waits", "disputed items wait")}{" "}
              for an adjudication.
            </DialogDescription>
          </DialogHeader>
          <ul className="list-disc space-y-1 pl-5">
            <li>Nobody can annotate its items any more.</li>
            <li>
              A task closes only once every disputed item is settled; open items
              stay out of any dataset version.
            </li>
            <li>A closed task can be cut into a dataset version.</li>
          </ul>
          <output
            className="min-h-4 text-sm text-destructive"
            data-testid="close-task-notice"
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
                  disabled={close.isPending}
                />
              }
            >
              Keep it open
            </DialogClose>
            <Button type="button" onClick={confirm} disabled={close.isPending}>
              {close.isPending ? "Closing…" : "Close the task"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
