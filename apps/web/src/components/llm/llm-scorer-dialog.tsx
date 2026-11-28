"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import {
  type LlmCredentialOut,
  llmScorersCreateMutation,
} from "@intentguard/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useId, useState } from "react";
import { useForm } from "react-hook-form";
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
import {
  Field,
  FieldDescription,
  FieldError,
  FieldLabel,
} from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { invalidateAfter } from "@/lib/api/invalidate";
import {
  providerLabel,
  type ScorerParsed,
  type ScorerValues,
  scorerRefusal,
  scorerSchema,
} from "@/lib/llm";
import { modelHref } from "@/lib/models";

const DEFAULTS: ScorerValues = {
  name: "",
  version: "",
  label: "",
  description: "",
};

/**
 * Register an LLM scorer from a credential (ADR-0036, `research.manage`):
 * a model version of family `llm`, born a candidate, that sends to the
 * credential's endpoint and model with this build's prompt. It never
 * decides until it is shadowed, measured and promoted. The API needs an
 * owner's consent for the credential's host (409 `consent_missing`) and an
 * active credential; each refusal is worded, and the page's view of the
 * credentials and consents is read again. On success the model's page opens.
 */
export function LlmScorerDialog({
  credential,
}: {
  credential: Pick<
    LlmCredentialOut,
    "id" | "label" | "provider" | "host" | "model"
  >;
}) {
  const ids = {
    name: useId(),
    version: useId(),
    label: useId(),
    description: useId(),
  };
  const router = useRouter();
  const queryClient = useQueryClient();
  const [notice, setNotice] = useState<string | null>(null);
  const form = useForm<ScorerValues, unknown, ScorerParsed>({
    resolver: zodResolver(scorerSchema),
    defaultValues: DEFAULTS,
  });
  const create = useMutation({
    ...llmScorersCreateMutation(),
    onSuccess: (data) => {
      void invalidateAfter(queryClient, "llmScorerRegistered");
      const id = data.data?.id;
      if (id) {
        router.push(modelHref(id));
      }
    },
    onError: (error) => {
      void invalidateAfter(queryClient, "llmScorerRefused");
      const refusal = scorerRefusal(error);
      if (refusal.field) {
        form.setError(refusal.field, { message: refusal.message });
      } else {
        setNotice(refusal.message);
      }
    },
  });
  const pending = create.isPending;
  const dialog = useActionDialog({
    pending,
    onOpen: () => {
      form.reset(DEFAULTS);
      create.reset();
      setNotice(null);
    },
  });
  const { errors } = form.formState;

  return (
    <>
      <Button
        ref={dialog.trigger}
        type="button"
        variant="outline"
        size="sm"
        aria-label={`Create a scorer from ${credential.label}`}
        onClick={() => dialog.onOpenChange(true)}
      >
        Create a scorer
      </Button>
      <Dialog
        open={dialog.open}
        onOpenChange={dialog.onOpenChange}
        onOpenChangeComplete={dialog.onOpenChangeComplete}
      >
        <DialogContent
          className="sm:max-w-lg"
          data-testid="llm-scorer-dialog"
          finalFocus={dialog.finalFocus}
        >
          <DialogHeader>
            <DialogTitle>Create an LLM scorer</DialogTitle>
            <DialogDescription>
              A candidate model that asks {credential.model} at{" "}
              {credential.host} ({providerLabel(credential.provider)}) through{" "}
              {credential.label}. It never decides until it is shadowed,
              measured and promoted.
            </DialogDescription>
          </DialogHeader>
          <form
            onSubmit={form.handleSubmit((values) => {
              setNotice(null);
              create.mutate(
                {
                  body: {
                    credential_id: credential.id,
                    name: values.name,
                    version: values.version,
                    label: values.label,
                    description: values.description,
                  },
                },
                { onSuccess: dialog.succeeded },
              );
            })}
            noValidate
            className="grid gap-4"
          >
            <div className="grid gap-4 sm:grid-cols-2">
              <Field data-invalid={errors.name ? true : undefined}>
                <FieldLabel htmlFor={ids.name}>Name</FieldLabel>
                <Input
                  id={ids.name}
                  autoComplete="off"
                  spellCheck={false}
                  {...form.register("name")}
                  disabled={pending}
                  aria-invalid={errors.name ? true : undefined}
                />
                <FieldDescription>
                  Lowercase letters and digits joined by hyphens.
                </FieldDescription>
                {errors.name ? (
                  <FieldError>{errors.name.message}</FieldError>
                ) : null}
              </Field>
              <Field data-invalid={errors.version ? true : undefined}>
                <FieldLabel htmlFor={ids.version}>Version</FieldLabel>
                <Input
                  id={ids.version}
                  autoComplete="off"
                  spellCheck={false}
                  {...form.register("version")}
                  disabled={pending}
                  aria-invalid={errors.version ? true : undefined}
                />
                {errors.version ? (
                  <FieldError>{errors.version.message}</FieldError>
                ) : null}
              </Field>
            </div>
            <Field data-invalid={errors.label ? true : undefined}>
              <FieldLabel htmlFor={ids.label}>Label (optional)</FieldLabel>
              <Input
                id={ids.label}
                {...form.register("label")}
                disabled={pending}
                aria-invalid={errors.label ? true : undefined}
              />
              {errors.label ? (
                <FieldError>{errors.label.message}</FieldError>
              ) : null}
            </Field>
            <Field data-invalid={errors.description ? true : undefined}>
              <FieldLabel htmlFor={ids.description}>
                Description (optional)
              </FieldLabel>
              <Textarea
                id={ids.description}
                rows={2}
                {...form.register("description")}
                disabled={pending}
                aria-invalid={errors.description ? true : undefined}
              />
              {errors.description ? (
                <FieldError>{errors.description.message}</FieldError>
              ) : null}
            </Field>
            <output
              className="min-h-4 text-sm text-destructive"
              data-testid="llm-scorer-notice"
            >
              {notice}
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
                {pending ? "Registering…" : "Register candidate"}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </>
  );
}
