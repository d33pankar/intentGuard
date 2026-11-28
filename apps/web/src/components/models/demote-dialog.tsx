"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import {
  type CampaignOut,
  type ModelVersionOut,
  modelsDemoteMutation,
} from "@intentguard/api-client";
import { useMutation } from "@tanstack/react-query";
import { type RefObject, useState } from "react";
import { useForm, useWatch } from "react-hook-form";
import { z } from "zod";
import { useActionDialog } from "@/components/batches/use-action-dialog";
import { CampaignLinks } from "@/components/models/campaign-links";
import { ReasonField } from "@/components/models/reason-field";
import { useModelAction } from "@/components/models/use-model-action";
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
import { modelName, modelRefusal, reasonSchema } from "@/lib/models";

export const demoteSchema = z.object({ reason: reasonSchema });

type DemoteValues = z.input<typeof demoteSchema>;
type DemoteParsed = z.output<typeof demoteSchema>;

const DEFAULTS: DemoteValues = { reason: "" };

/**
 * Take one of the organization's active versions back to candidate
 * (ADR-0030, `models.promote`): it scores nothing new from then on. The API
 * refuses while a campaign's current policy version names the model (409
 * `model_in_use`); the dialog names those campaigns (`inUse`, which the page
 * reads again after a refusal), each linked to its page, and says to move
 * them to another model first.
 *
 * The button shows while the version is active (`offered`); the dialog
 * stays mounted whatever the status, so a refusal that means the page was
 * out of date (someone demoted it meanwhile) keeps its explanation on
 * screen while the page reads the model again, and a demotion closes it and
 * hands focus to `returnFocus` once it has closed. Opening it again starts
 * afresh, and it does not come back when Next shows a hidden page.
 */
export function DemoteDialog({
  model,
  offered,
  inUse,
  returnFocus,
}: {
  model: Pick<ModelVersionOut, "id" | "name" | "version">;
  offered: boolean;
  inUse: readonly CampaignOut[];
  returnFocus?: RefObject<HTMLElement | null>;
}) {
  const [problem, setProblem] = useState<unknown>(null);
  const action = useModelAction(model.id, "modelDemoted");
  const form = useForm<DemoteValues, unknown, DemoteParsed>({
    resolver: zodResolver(demoteSchema),
    defaultValues: DEFAULTS,
  });
  const reason = useWatch({ control: form.control, name: "reason" }) ?? "";
  const demote = useMutation({
    ...modelsDemoteMutation(),
    onSuccess: action.answered,
    onError: (error) => {
      const { reason } = action.refused(error, ["reason"]);
      if (reason) {
        form.setError("reason", { message: reason });
      }
      setProblem(reason ? null : error);
    },
  });
  const dialog = useActionDialog({
    pending: demote.isPending,
    returnFocus,
    onOpen: () => {
      form.reset(DEFAULTS);
      demote.reset();
      setProblem(null);
    },
  });
  const pending = demote.isPending;

  return (
    <>
      {offered ? (
        <Button
          ref={dialog.trigger}
          variant="outline"
          onClick={() => dialog.onOpenChange(true)}
        >
          Demote
        </Button>
      ) : null}
      <Dialog
        open={dialog.open}
        onOpenChange={dialog.onOpenChange}
        onOpenChangeComplete={dialog.onOpenChangeComplete}
      >
        <DialogContent
          className="sm:max-w-lg"
          data-testid="demote-dialog"
          finalFocus={dialog.finalFocus}
        >
          <DialogHeader>
            <DialogTitle>Demote {modelName(model)}?</DialogTitle>
            <DialogDescription>
              It goes back to candidate: no policy version or request may name
              it until it is promoted again, with its evidence. Calls already
              scored keep their scores.
            </DialogDescription>
          </DialogHeader>
          {inUse.length > 0 ? (
            <p className="text-sm" data-testid="demote-in-use">
              <CampaignLinks campaigns={inUse} />{" "}
              {inUse.length === 1 ? "scores" : "score"} with this model now:
              move {inUse.length === 1 ? "it" : "them"} to another model with a
              new policy version first.
            </p>
          ) : null}
          <form
            onSubmit={form.handleSubmit((values) => {
              setProblem(null);
              demote.mutate(
                {
                  path: { model_id: model.id },
                  body: { reason: values.reason },
                },
                { onSuccess: dialog.succeeded },
              );
            })}
            noValidate
            className="grid gap-4"
          >
            <ReasonField
              registration={form.register("reason")}
              length={reason.trim().length}
              error={form.formState.errors.reason}
              disabled={pending}
            />
            <output
              className="min-h-4 text-sm text-destructive"
              data-testid="demote-notice"
            >
              {problem ? modelRefusal(problem, { inUse }) : null}
            </output>
            <DialogFooter>
              <DialogClose
                ref={dialog.dismiss}
                render={
                  <Button type="button" variant="outline" disabled={pending} />
                }
              >
                Cancel
              </DialogClose>
              <Button type="submit" disabled={pending}>
                {pending ? "Demoting…" : "Demote to candidate"}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </>
  );
}
