"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import {
  type ModelVersionOut,
  modelsPromoteMutation,
} from "@intentguard/api-client";
import { useMutation } from "@tanstack/react-query";
import Link from "next/link";
import { type RefObject, useState } from "react";
import { Controller, useForm, useWatch } from "react-hook-form";
import { z } from "zod";
import { useActionDialog } from "@/components/batches/use-action-dialog";
import {
  type EvidenceChoices,
  EvidenceField,
} from "@/components/models/evidence-field";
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
import { problemCode } from "@/lib/api/errors";
import {
  MAX_EVIDENCE,
  modelHref,
  modelName,
  modelRefusal,
  reasonSchema,
} from "@/lib/models";

export type { EvidenceChoices } from "@/components/models/evidence-field";

export const promoteSchema = z.object({
  reason: reasonSchema,
  evidence_run_ids: z
    .array(z.string())
    .min(1, "Choose at least one run that evaluated this version")
    .max(MAX_EVIDENCE, `At most ${MAX_EVIDENCE} runs`),
});

type PromoteValues = z.input<typeof promoteSchema>;
type PromoteParsed = z.output<typeof promoteSchema>;

const DEFAULTS: PromoteValues = { reason: "", evidence_run_ids: [] };

type Version = Pick<ModelVersionOut, "id" | "name" | "version">;

/** Why the promotion was refused, with a link to the active version a `model_name_active` names. */
function PromoteNotice({
  problem,
  activeVersion,
}: {
  problem: unknown;
  activeVersion: Version | undefined;
}) {
  return (
    <output
      className="min-h-4 text-sm text-destructive"
      data-testid="promote-notice"
    >
      {problem ? modelRefusal(problem, { activeVersion }) : null}
      {problem &&
      activeVersion &&
      problemCode(problem) === "model_name_active" ? (
        <>
          {" "}
          <Link className="underline" href={modelHref(activeVersion.id)}>
            Open {modelName(activeVersion)}
          </Link>
        </>
      ) : null}
    </output>
  );
}

/**
 * Promote one of the organization's candidates to active (ADR-0030,
 * `models.promote`): from then on a campaign's policy version or a scoring
 * request may name it. It takes a reason and at least one recorded val or
 * test run that evaluated the version.
 *
 * The button shows while the version is a candidate (`offered`); the dialog
 * stays mounted whatever the status, so a refusal that means the page was
 * out of date (someone promoted it meanwhile) keeps its explanation on
 * screen while the page reads the model again, and a promotion closes it
 * and hands focus to `returnFocus` once it has closed, the button gone with
 * the candidate. Opening it again starts afresh, and it does not come back
 * when Next shows a hidden page.
 */
export function PromoteDialog({
  model,
  offered,
  choices,
  activeVersion,
  returnFocus,
}: {
  model: Version;
  offered: boolean;
  choices: EvidenceChoices;
  /** The organization's other active version of the name, if the list shows one. */
  activeVersion?: Version;
  returnFocus?: RefObject<HTMLElement | null>;
}) {
  const [problem, setProblem] = useState<unknown>(null);
  const action = useModelAction(model.id, "modelPromoted");
  const form = useForm<PromoteValues, unknown, PromoteParsed>({
    resolver: zodResolver(promoteSchema),
    defaultValues: DEFAULTS,
  });
  const reason = useWatch({ control: form.control, name: "reason" }) ?? "";
  const promote = useMutation({
    ...modelsPromoteMutation(),
    onSuccess: action.answered,
    onError: (error) => {
      const fields = action.refused(error, ["reason", "evidence_run_ids"]);
      const named = Object.entries(fields);
      for (const [name, message] of named) {
        form.setError(name as keyof PromoteValues, { message });
      }
      setProblem(named.length > 0 ? null : error);
    },
  });
  const dialog = useActionDialog({
    pending: promote.isPending,
    returnFocus,
    onOpen: () => {
      form.reset(DEFAULTS);
      promote.reset();
      setProblem(null);
    },
  });
  const pending = promote.isPending;

  return (
    <>
      {offered ? (
        <Button ref={dialog.trigger} onClick={() => dialog.onOpenChange(true)}>
          Promote
        </Button>
      ) : null}
      <Dialog
        open={dialog.open}
        onOpenChange={dialog.onOpenChange}
        onOpenChangeComplete={dialog.onOpenChangeComplete}
      >
        <DialogContent
          className="max-h-[90vh] overflow-y-auto sm:max-w-lg"
          data-testid="promote-dialog"
          finalFocus={dialog.finalFocus}
        >
          <DialogHeader>
            <DialogTitle>Promote {modelName(model)}?</DialogTitle>
            <DialogDescription>
              An active version may score a campaign whose policy version names
              it, and a call scored with it by name. Its promotion is recorded
              with your reason and its evidence, and can be taken back with a
              demotion.
            </DialogDescription>
          </DialogHeader>
          <form
            onSubmit={form.handleSubmit((values) => {
              setProblem(null);
              promote.mutate(
                {
                  path: { model_id: model.id },
                  body: {
                    reason: values.reason,
                    evidence_run_ids: values.evidence_run_ids,
                  },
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
            <Controller
              name="evidence_run_ids"
              control={form.control}
              render={({ field, fieldState }) => (
                <EvidenceField
                  choices={choices}
                  value={field.value}
                  onChange={field.onChange}
                  error={fieldState.error?.message}
                  disabled={pending}
                />
              )}
            />
            <PromoteNotice problem={problem} activeVersion={activeVersion} />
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
                {pending ? "Promoting…" : "Promote to active"}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </>
  );
}
