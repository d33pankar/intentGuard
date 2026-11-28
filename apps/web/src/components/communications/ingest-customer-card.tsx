"use client";

import type {
  CampaignOut,
  ModelVersionOut,
  ProductOut,
} from "@intentguard/api-client";
import { useId } from "react";
import type { UseFormReturn } from "react-hook-form";
import {
  emailIdentityNote,
  type IngestParsed,
  type IngestValues,
} from "@/components/communications/ingest-values";
import { ScoringModelField } from "@/components/communications/scoring-model-field";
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
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
import type { ScoringChannel } from "@/lib/communications";
import { campaignModelText } from "@/lib/models";

/** What the date field is called on each channel, and what an empty one means. */
const DATE_COPY: Readonly<
  Record<ScoringChannel, { label: string; description: string }>
> = {
  call: { label: "Date of call", description: "Defaults to now when empty." },
  email: {
    label: "Date sent",
    description: "Defaults to the email file's Date, else now.",
  },
  form: {
    label: "Date submitted",
    description: "Defaults to now when empty.",
  },
};

/**
 * Which model scores the communication when it names none (ADR-0030): the
 * one the chosen product's default campaign names in its current policy
 * version, else the default model.
 */
function campaignModelHint(
  campaign: CampaignOut | undefined,
  models: readonly ModelVersionOut[],
): string {
  return campaign
    ? campaignModelText(campaign, models)
    : "The model the product's default campaign names in its current policy version, else the default model.";
}

/** A text field of the card: its label, its input and its error. */
function TextField({
  form,
  name,
  label,
  type,
  placeholder,
  description,
}: {
  form: UseFormReturn<IngestValues, unknown, IngestParsed>;
  name: "phone" | "email" | "full_name" | "address" | "date_of_call" | "mid";
  label: string;
  type?: "tel" | "email";
  placeholder?: string;
  description?: string;
}) {
  const id = `ingest-${name}`;
  const error = form.formState.errors[name];
  return (
    <Field data-invalid={error ? true : undefined}>
      <FieldLabel htmlFor={id}>{label}</FieldLabel>
      <Input
        id={id}
        type={type}
        placeholder={placeholder}
        aria-invalid={error ? true : undefined}
        {...form.register(name)}
      />
      {description ? <FieldDescription>{description}</FieldDescription> : null}
      {error ? <FieldError role="alert">{error.message}</FieldError> : null}
    </Field>
  );
}

/**
 * The customer and campaign every channel shares: the product, the model,
 * the customer's identifiers and details, and the date. On the Email tab it
 * says who the customer is: the email file's sender, unless a MID, phone or
 * email entered here names them instead, as the API reads them (ADR-0034).
 */
export function IngestCustomerCard({
  form,
  channel,
  products,
  models,
  campaigns,
}: {
  form: UseFormReturn<IngestValues, unknown, IngestParsed>;
  channel: ScoringChannel;
  products: readonly ProductOut[];
  models: readonly ModelVersionOut[];
  campaigns: readonly CampaignOut[];
}) {
  const productId = useId();
  const { errors } = form.formState;
  const [code, model, sender, mid, phone, email] = form.watch([
    "product_code",
    "model",
    "sender",
    "mid",
    "phone",
    "email",
  ]);
  const product = products.find((p) => p.code === code);
  const campaign = product
    ? campaigns.find((c) => c.product_id === product.id && c.is_default)
    : undefined;
  const identity =
    channel === "email"
      ? emailIdentityNote({ mid, phone, email }, sender ?? "")
      : null;
  const date = DATE_COPY[channel];
  return (
    <Card>
      <CardHeader>
        <CardTitle>Customer and campaign</CardTitle>
        <CardDescription>
          The customer is matched on phone or email, or chosen by MID. The
          product&apos;s default campaign and its current policy decide the
          outcome.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-4 md:grid-cols-2">
        {identity ? (
          <p
            className="rounded-md border bg-muted/40 p-3 text-sm md:col-span-2"
            data-testid="sender-hint"
          >
            {identity}
          </p>
        ) : null}
        <Field data-invalid={errors.product_code ? true : undefined}>
          <FieldLabel htmlFor={productId}>Product</FieldLabel>
          <NativeSelect
            className="w-full"
            id={productId}
            {...form.register("product_code")}
            aria-invalid={errors.product_code ? true : undefined}
          >
            <NativeSelectOption value="">Choose a product…</NativeSelectOption>
            {products.map((p) => (
              <NativeSelectOption key={p.id} value={p.code}>
                {p.name} ({p.code})
              </NativeSelectOption>
            ))}
          </NativeSelect>
          {errors.product_code ? (
            <FieldError role="alert">{errors.product_code.message}</FieldError>
          ) : null}
        </Field>
        <ScoringModelField
          models={models}
          model={model ?? ""}
          modelField={form.register("model", {
            // A prompt style belongs to its model.
            onChange: () => form.setValue("prompt_style", ""),
          })}
          styleField={form.register("prompt_style")}
          emptyLabel="The campaign's model"
          description={
            (model ?? "") === "" ? campaignModelHint(campaign, models) : null
          }
          modelError={errors.model?.message}
          styleError={errors.prompt_style?.message}
        />
        <TextField form={form} name="phone" label="Phone" type="tel" />
        <TextField
          form={form}
          name="email"
          label="Customer email"
          type="email"
        />
        <TextField form={form} name="full_name" label="Customer name" />
        <TextField form={form} name="address" label="Address" />
        <TextField
          form={form}
          name="date_of_call"
          label={date.label}
          placeholder="2026-10-17"
          description={date.description}
        />
        <TextField
          form={form}
          name="mid"
          label="Existing customer MID"
          placeholder="MID-000001"
          description="Skips matching when given."
        />
      </CardContent>
    </Card>
  );
}
