"use client";

import {
  type DecisionOut,
  decisionsRecomputeMutation,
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
import { invalidateAfter } from "@/lib/api/invalidate";
import { isNoChange, RECOMPUTE_NOTES, recomputeRefusal } from "@/lib/recompute";
import { cn } from "@/lib/utils";
import { windowText } from "@/lib/windows";

/**
 * Recompute a version's window (slice 4.8, ADR-0035), after asking: the
 * campaign's current policy over the stored scores, scoring nothing. The
 * API writes a new engine version only when the result differs; every 409
 * is said in words in the dialog, which stays open on it. `no_change` is
 * news, not a failure: it reads neutral and leaves nothing stale; any other
 * refusal says the page was out of date, which is read again.
 *
 * The button shows while the history offers it (`offered`); the dialog
 * stays mounted whatever the history reads meanwhile, so an answer that
 * lands as the row's button goes keeps its words, and focus goes to
 * `returnFocus` (the card's heading) once a recompute went through.
 */
export function RecomputeDialog({
  decision,
  offered,
  returnFocus,
  onRecomputed,
}: {
  decision: Pick<
    DecisionOut,
    "id" | "version" | "window_id" | "window_start" | "window_end"
  >;
  offered: boolean;
  returnFocus?: RefObject<HTMLElement | null>;
  /** The new version, once written. */
  onRecomputed: (written: DecisionOut) => void;
}) {
  const queryClient = useQueryClient();
  const recompute = useMutation({
    ...decisionsRecomputeMutation(),
    onSuccess: () => {
      void invalidateAfter(queryClient, "decisionRecomputed");
    },
    onError: (error) => {
      if (!isNoChange(error)) {
        void invalidateAfter(queryClient, "decisionRecomputeRefused");
      }
    },
  });
  const dialog = useActionDialog({
    pending: recompute.isPending,
    returnFocus,
    onOpen: () => recompute.reset(),
  });
  const confirm = () =>
    dialog.once((settled) =>
      recompute.mutate(
        { path: { decision_id: decision.id } },
        {
          onSuccess: (answer) => {
            if (answer.data) {
              onRecomputed(answer.data);
            }
            dialog.succeeded();
          },
          onError: (error) => dialog.setNotice(recomputeRefusal(error)),
          onSettled: settled,
        },
      ),
    );
  const windowName = windowText(decision);
  const neutral = isNoChange(recompute.error);

  return (
    <>
      {offered ? (
        <Button
          ref={dialog.trigger}
          type="button"
          variant="outline"
          size="sm"
          aria-label={`Recompute version ${decision.version}, ${windowName}`}
          data-testid="recompute-button"
          onClick={() => dialog.onOpenChange(true)}
        >
          Recompute
        </Button>
      ) : null}
      <Dialog
        open={dialog.open}
        onOpenChange={dialog.onOpenChange}
        onOpenChangeComplete={dialog.onOpenChangeComplete}
      >
        <DialogContent
          className="sm:max-w-md"
          data-testid="recompute-dialog"
          initialFocus={dialog.dismiss}
          finalFocus={dialog.finalFocus}
        >
          <DialogHeader>
            <DialogTitle>Recompute version {decision.version}?</DialogTitle>
            <DialogDescription>{windowName}</DialogDescription>
          </DialogHeader>
          <ul className="list-disc space-y-1 pl-5 text-sm">
            {RECOMPUTE_NOTES.map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ul>
          <output
            className={cn(
              "min-h-4 text-sm",
              neutral ? "text-foreground" : "text-destructive",
            )}
            data-testid="recompute-notice"
            data-tone={neutral ? "info" : "refusal"}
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
                  disabled={recompute.isPending}
                />
              }
            >
              Cancel
            </DialogClose>
            <Button
              type="button"
              onClick={confirm}
              disabled={recompute.isPending}
            >
              {recompute.isPending ? "Recomputing…" : "Recompute"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
