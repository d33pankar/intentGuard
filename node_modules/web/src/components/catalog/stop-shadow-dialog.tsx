"use client";

import {
  type ShadowRuleOut,
  shadowRulesStopMutation,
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
import { problemMessage } from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";
import { modelName } from "@/lib/models";
import { promptStyleText, shadowRuleName } from "@/lib/shadow";

/**
 * Stop a model shadowing the campaign (ADR-0032), after asking: it scores
 * none of the campaign's calls from then on, its jobs already queued
 * included. The rule and the shadow assessments it wrote are kept, so the
 * comparison still reads them, and the model may shadow the campaign again.
 *
 * The button shows while the rule is enabled (`offered`); the dialog stays
 * mounted whatever its state, so a stop whose rules list lands during the
 * dialog's exit keeps it until it has closed and handed focus to
 * `returnFocus` (the card's heading). A stop and a refusal alike mark the
 * campaign's rules stale (`shadowStopped`, `shadowStopRefused`), which the
 * card reads again; the rest is `useActionDialog`'s.
 */
export function StopShadowDialog({
  rule,
  offered,
  returnFocus,
}: {
  rule: Pick<
    ShadowRuleOut,
    "id" | "campaign_id" | "model_version" | "prompt_style"
  >;
  /** Whether the rule is enabled: only then is the button shown. */
  offered: boolean;
  returnFocus?: RefObject<HTMLElement | null>;
}) {
  const queryClient = useQueryClient();
  const stop = useMutation({
    ...shadowRulesStopMutation(),
    onSuccess: () => {
      void invalidateAfter(queryClient, "shadowStopped");
    },
    onError: () => {
      void invalidateAfter(queryClient, "shadowStopRefused");
    },
  });
  const dialog = useActionDialog({
    pending: stop.isPending,
    returnFocus,
    onOpen: () => stop.reset(),
  });
  const name = modelName(rule.model_version);
  const confirm = () =>
    stop.mutate(
      { path: { campaign_id: rule.campaign_id, rule_id: rule.id } },
      {
        onSuccess: dialog.succeeded,
        onError: (error) => dialog.setNotice(problemMessage(error)),
      },
    );

  return (
    <>
      {offered ? (
        <Button
          ref={dialog.trigger}
          type="button"
          variant="outline"
          size="sm"
          aria-label={`Stop ${shadowRuleName(rule)}`}
          onClick={() => dialog.onOpenChange(true)}
        >
          Stop
        </Button>
      ) : null}
      <Dialog
        open={dialog.open}
        onOpenChange={dialog.onOpenChange}
        onOpenChangeComplete={dialog.onOpenChangeComplete}
      >
        <DialogContent
          className="sm:max-w-md"
          data-testid="stop-shadow-dialog"
          initialFocus={dialog.dismiss}
          finalFocus={dialog.finalFocus}
        >
          <DialogHeader>
            <DialogTitle>Stop shadowing with {name}?</DialogTitle>
            <DialogDescription>
              Prompt style: {promptStyleText(rule.prompt_style)}
            </DialogDescription>
          </DialogHeader>
          <ul className="list-disc space-y-1 pl-5 text-sm">
            <li>
              It scores none of this campaign&apos;s calls from now on, calls
              already queued for it included.
            </li>
            <li>
              The rule and the shadow assessments it wrote are kept: the
              model&apos;s comparison still reads them.
            </li>
            <li>The model may shadow the campaign again later.</li>
          </ul>
          <output
            className="min-h-4 text-sm text-destructive"
            data-testid="stop-shadow-notice"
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
                  disabled={stop.isPending}
                />
              }
            >
              Keep shadowing
            </DialogClose>
            <Button type="button" onClick={confirm} disabled={stop.isPending}>
              {stop.isPending ? "Stopping…" : "Stop shadowing"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}
