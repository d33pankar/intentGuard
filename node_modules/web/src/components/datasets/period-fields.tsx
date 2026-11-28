"use client";

import { useId } from "react";
import type { UseFormRegisterReturn } from "react-hook-form";
import {
  Field,
  FieldDescription,
  FieldError,
  FieldLabel,
  FieldLegend,
  FieldSet,
} from "@/components/ui/field";
import { Input } from "@/components/ui/input";

/** A registered field and the error it shows. */
export interface FieldInput {
  registration: UseFormRegisterReturn;
  error?: string;
}

function DayField({
  label,
  input,
  disabled,
}: {
  label: string;
  input: FieldInput;
  disabled?: boolean;
}) {
  const id = useId();
  return (
    <Field data-invalid={input.error ? true : undefined}>
      <FieldLabel htmlFor={id}>{label}</FieldLabel>
      <Input
        id={id}
        type="date"
        {...input.registration}
        disabled={disabled}
        aria-invalid={input.error ? true : undefined}
      />
      {input.error ? <FieldError>{input.error}</FieldError> : null}
    </Field>
  );
}

/**
 * A period in whole days, "From" and "To", both included: the forms send
 * them as `[from, to)` in UTC (`lib/datasets/periods`).
 */
export function DayPeriodFields({
  legend,
  description,
  from,
  to,
  disabled,
}: {
  legend: string;
  description: string;
  from: FieldInput;
  to: FieldInput;
  disabled?: boolean;
}) {
  return (
    <FieldSet className="gap-2">
      <FieldLegend variant="label">{legend}</FieldLegend>
      <div className="grid gap-4 sm:grid-cols-2">
        <DayField label="From" input={from} disabled={disabled} />
        <DayField label="To" input={to} disabled={disabled} />
      </div>
      <FieldDescription>{description}</FieldDescription>
    </FieldSet>
  );
}

/** A seed: the same one draws the same sample, or deals the same splits. */
export function SeedField({
  input,
  description,
  disabled,
  className,
}: {
  input: FieldInput;
  description: string;
  disabled?: boolean;
  className?: string;
}) {
  const id = useId();
  return (
    <Field data-invalid={input.error ? true : undefined}>
      <FieldLabel htmlFor={id}>Seed</FieldLabel>
      <Input
        id={id}
        inputMode="numeric"
        className={className}
        {...input.registration}
        disabled={disabled}
        aria-invalid={input.error ? true : undefined}
      />
      <FieldDescription>{description}</FieldDescription>
      {input.error ? <FieldError>{input.error}</FieldError> : null}
    </Field>
  );
}
