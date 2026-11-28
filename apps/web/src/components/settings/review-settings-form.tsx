"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { orgsUpdateMutation } from "@intentguard/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useId, useState } from "react";
import { Controller, useForm } from "react-hook-form";
import { z } from "zod";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Field,
  FieldContent,
  FieldDescription,
  FieldError,
  FieldLabel,
} from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
import { fieldMessages, problemMessage } from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";

/** The API's bound: 0 disables the SLA, otherwise up to 30 days. */
export const SLA_MAX_HOURS = 720;

const DATA_ORIGINS = [
  { value: "real", label: "Real customers" },
  { value: "synthetic", label: "Synthetic: invented, such as the demo" },
] as const;

const ORIGIN_VALUES = ["real", "synthetic"] as const;

type DataOrigin = (typeof ORIGIN_VALUES)[number];

const schema = z.object({
  review_sla_hours: z
    .string()
    .trim()
    .regex(/^\d*$/, "Enter whole hours")
    // Empty, like 0, keeps no SLA.
    .transform((hours) => (hours === "" ? 0 : Number(hours)))
    .refine(
      (hours) => hours <= SLA_MAX_HOURS,
      `At most ${SLA_MAX_HOURS} hours (30 days)`,
    ),
  training_consent: z.boolean(),
  data_origin: z.enum(ORIGIN_VALUES, {
    message: "Choose where the communications come from",
  }),
});

type Values = z.input<typeof schema>;
type Parsed = z.output<typeof schema>;
const FIELDS = ["review_sla_hours", "training_consent", "data_origin"] as const;

function originOf(value: string): DataOrigin {
  return value === "synthetic" ? "synthetic" : "real";
}

/**
 * The organization's review settings: how long a decision may wait in the
 * review queue, and what every labelled example records about its data
 * (consent to train on it, and whether it is real). Saving sends these three
 * fields only.
 */
export function ReviewSettingsForm({
  reviewSlaHours,
  trainingConsent,
  dataOrigin,
  canManage,
}: {
  /** Null when the organization keeps no SLA. */
  reviewSlaHours: number | null;
  trainingConsent: boolean;
  dataOrigin: string;
  canManage: boolean;
}) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const ids = { sla: useId(), consent: useId(), origin: useId() };
  const [notice, setNotice] = useState<string | null>(null);
  const form = useForm<Values, unknown, Parsed>({
    resolver: zodResolver(schema),
    defaultValues: {
      review_sla_hours: reviewSlaHours === null ? "" : String(reviewSlaHours),
      training_consent: trainingConsent,
      data_origin: originOf(dataOrigin),
    },
  });
  const update = useMutation({
    ...orgsUpdateMutation(),
    onSuccess: () => {
      setNotice("Saved.");
      invalidateAfter(queryClient, "organizationUpdated");
      router.refresh();
    },
    onError: (error) => {
      const fields = fieldMessages(error);
      const named = FIELDS.filter((name) => fields[name]);
      for (const name of named) {
        form.setError(name, { message: fields[name] });
      }
      setNotice(named.length === 0 ? problemMessage(error) : null);
    },
  });
  const { errors } = form.formState;

  return (
    <Card>
      <CardHeader>
        <CardTitle>Reviews and training data</CardTitle>
        <CardDescription>
          How long a decision may wait for review, and what each labelled
          example made from a review records about its data.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form
          onSubmit={form.handleSubmit((values) => {
            setNotice(null);
            update.mutate({
              body: {
                review_sla_hours: values.review_sla_hours,
                training_consent: values.training_consent,
                data_origin: values.data_origin,
              },
            });
          })}
          noValidate
          className="grid gap-4 sm:grid-cols-2"
          data-testid="review-settings-form"
        >
          <Field data-invalid={errors.review_sla_hours ? true : undefined}>
            <FieldLabel htmlFor={ids.sla}>Review SLA (hours)</FieldLabel>
            <Input
              id={ids.sla}
              type="number"
              inputMode="numeric"
              min={0}
              max={SLA_MAX_HOURS}
              step={1}
              {...form.register("review_sla_hours")}
              aria-invalid={errors.review_sla_hours ? true : undefined}
              disabled={!canManage}
            />
            <FieldDescription>
              How long a decision may wait before it counts as overdue. 0 or
              empty: no SLA.
            </FieldDescription>
            {errors.review_sla_hours ? (
              <FieldError>{errors.review_sla_hours.message}</FieldError>
            ) : null}
          </Field>
          <Field data-invalid={errors.data_origin ? true : undefined}>
            <FieldLabel htmlFor={ids.origin}>Data origin</FieldLabel>
            <NativeSelect
              id={ids.origin}
              className="w-full"
              {...form.register("data_origin")}
              aria-invalid={errors.data_origin ? true : undefined}
              disabled={!canManage}
            >
              {DATA_ORIGINS.map((origin) => (
                <NativeSelectOption key={origin.value} value={origin.value}>
                  {origin.label}
                </NativeSelectOption>
              ))}
            </NativeSelect>
            <FieldDescription>
              Whether this organization's communications are real or invented.
            </FieldDescription>
            {errors.data_origin ? (
              <FieldError>{errors.data_origin.message}</FieldError>
            ) : null}
          </Field>
          <Controller
            name="training_consent"
            control={form.control}
            render={({ field, fieldState }) => (
              <Field
                orientation="horizontal"
                className="sm:col-span-2"
                data-invalid={fieldState.error ? true : undefined}
              >
                <Checkbox
                  id={ids.consent}
                  checked={field.value}
                  onCheckedChange={(checked) => field.onChange(checked)}
                  disabled={!canManage}
                />
                <FieldContent>
                  <FieldLabel htmlFor={ids.consent}>
                    Labelled examples may be used to train models
                  </FieldLabel>
                  <FieldDescription>
                    Each labelled example records this consent as it was when
                    the example was made.
                  </FieldDescription>
                  {fieldState.error ? (
                    <FieldError>{fieldState.error.message}</FieldError>
                  ) : null}
                </FieldContent>
              </Field>
            )}
          />
          <div className="flex items-center gap-4 sm:col-span-2">
            <Button type="submit" disabled={!canManage || update.isPending}>
              {update.isPending ? "Saving…" : "Save review settings"}
            </Button>
            <output className="text-xs text-muted-foreground">{notice}</output>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}
