"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { orgsUpdateMutation } from "@intentguard/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useId, useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Field,
  FieldDescription,
  FieldError,
  FieldLabel,
} from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { fieldMessages, problemMessage } from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";

/** The API's bound: 0 keeps transcripts forever, otherwise up to ten years. */
export const RETENTION_MAX_DAYS = 3650;
/** The window an organization created from slice 2.8 on starts with (ADR-0024). */
export const RETENTION_DEFAULT_DAYS = 90;

/** What the purge empties once a communication is older than the window. */
const PURGED = ["Transcript text", "Evidence quotes", "Raw files"] as const;
/** What stays, so decisions and their history still add up. */
const KEPT = [
  "Hashes and metadata",
  "Assessments",
  "Decisions",
  "Reviews and notes",
  "Labelled examples",
  "Contact history",
] as const;

const schema = z.object({
  retention_days: z
    .string()
    .trim()
    .regex(/^\d*$/, "Enter whole days")
    // Empty, like 0, keeps transcripts forever.
    .transform((days) => (days === "" ? 0 : Number(days)))
    .refine(
      (days) => days <= RETENTION_MAX_DAYS,
      `At most ${RETENTION_MAX_DAYS} days (10 years)`,
    ),
});

type Values = z.input<typeof schema>;
type Parsed = z.output<typeof schema>;

interface RetentionFormProps {
  /** Null when the organization keeps transcripts forever. */
  retentionDays: number | null;
  canManage: boolean;
}

/**
 * The organization's retention window (ADR-0024): days after receipt before
 * the daily purge removes a communication's text, its evidence quotes and
 * its raw file. Saving sends `retention_days` only; 0 keeps everything.
 */
export function RetentionForm({
  retentionDays,
  canManage,
}: RetentionFormProps) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const daysId = useId();
  const [notice, setNotice] = useState<string | null>(null);
  const form = useForm<Values, unknown, Parsed>({
    resolver: zodResolver(schema),
    defaultValues: { retention_days: String(retentionDays ?? 0) },
  });
  const update = useMutation({
    ...orgsUpdateMutation(),
    onSuccess: () => {
      setNotice("Saved.");
      invalidateAfter(queryClient, "organizationUpdated");
      router.refresh();
    },
    onError: (error) => {
      const message = fieldMessages(error).retention_days;
      if (message) {
        form.setError("retention_days", { message });
      }
      setNotice(message ? null : problemMessage(error));
    },
  });
  const error = form.formState.errors.retention_days;

  return (
    <Card>
      <CardHeader>
        <CardTitle>Transcript retention</CardTitle>
        <CardDescription>
          How long transcript text is kept after it is received. A daily purge
          removes it once the window has passed.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form
          onSubmit={form.handleSubmit((values) => {
            setNotice(null);
            update.mutate({
              body: { retention_days: values.retention_days },
            });
          })}
          noValidate
          className="grid gap-4"
          data-testid="retention-form"
        >
          <Field
            className="sm:max-w-md"
            data-invalid={error ? true : undefined}
          >
            <FieldLabel htmlFor={daysId}>Retention (days)</FieldLabel>
            <Input
              id={daysId}
              className="sm:w-32"
              type="number"
              inputMode="numeric"
              min={0}
              max={RETENTION_MAX_DAYS}
              step={1}
              {...form.register("retention_days")}
              aria-invalid={error ? true : undefined}
              disabled={!canManage}
            />
            <FieldDescription>
              Counted from receipt. 0 keeps transcripts forever; new
              organizations start at {RETENTION_DEFAULT_DAYS} days.
            </FieldDescription>
            {error ? <FieldError>{error.message}</FieldError> : null}
          </Field>
          <div className="grid gap-4 sm:grid-cols-2">
            <ScopeList title="A purge removes" items={PURGED} />
            <ScopeList title="It keeps" items={KEPT} />
          </div>
          <div className="flex items-center gap-4">
            <Button type="submit" disabled={!canManage || update.isPending}>
              {update.isPending ? "Saving…" : "Save retention"}
            </Button>
            <output className="text-xs text-muted-foreground">{notice}</output>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}

/** A short list under its heading, which names it for assistive tech. */
function ScopeList({
  title,
  items,
}: {
  title: string;
  items: readonly string[];
}) {
  const id = useId();
  return (
    <div>
      <p id={id} className="font-medium">
        {title}
      </p>
      <ul
        aria-labelledby={id}
        className="mt-1 list-disc space-y-0.5 pl-5 text-muted-foreground"
      >
        {items.map((item) => (
          <li key={item}>{item}</li>
        ))}
      </ul>
    </div>
  );
}
