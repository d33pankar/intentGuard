"use client";

import { useId } from "react";
import type {
  FieldError as FormFieldError,
  UseFormRegisterReturn,
} from "react-hook-form";
import {
  Field,
  FieldDescription,
  FieldError,
  FieldLabel,
} from "@/components/ui/field";
import { Textarea } from "@/components/ui/textarea";
import { REASON_MAX, REASON_MIN } from "@/lib/models";
import { cn } from "@/lib/utils";

/** What the count beside the field says while the reason is out of bounds, else null. */
export function reasonHint(length: number): string | null {
  if (length > 0 && length < REASON_MIN) {
    const more = REASON_MIN - length;
    return `${more} more character${more === 1 ? "" : "s"} needed.`;
  }
  if (length > REASON_MAX) {
    const over = length - REASON_MAX;
    return `${over} character${over === 1 ? "" : "s"} over the limit.`;
  }
  return null;
}

/**
 * The reason a promotion or a demotion records (ADR-0030): staff's free
 * text, kept on the promotion history for the organization's members,
 * masked while the organization masks, and never in a log line or the
 * audit trail.
 *
 * Nothing typed or pasted is cut short: the count (of the trimmed text, as
 * the API counts) says how long it is, and a hint says while it is too
 * short or too long; the form refuses it on submit. The description, the
 * count and any error are the field's description for assistive technology.
 */
export function ReasonField({
  registration,
  length,
  error,
  disabled,
}: {
  registration: UseFormRegisterReturn<"reason">;
  /** The reason's length once trimmed. */
  length: number;
  error: FormFieldError | undefined;
  disabled: boolean;
}) {
  const ids = {
    field: useId(),
    description: useId(),
    count: useId(),
    error: useId(),
  };
  const hint = reasonHint(length);
  const describedBy = [ids.description, ids.count, error ? ids.error : null]
    .filter(Boolean)
    .join(" ");
  return (
    <Field data-invalid={error ? true : undefined}>
      <FieldLabel htmlFor={ids.field}>Reason</FieldLabel>
      <Textarea
        id={ids.field}
        rows={3}
        disabled={disabled}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy}
        {...registration}
      />
      <div className="flex items-start justify-between gap-3">
        <FieldDescription id={ids.description}>
          {REASON_MIN} to {REASON_MAX} characters. Your organization&apos;s
          members read it in the promotion history; the audit trail records the
          change without it.
        </FieldDescription>
        <p
          id={ids.count}
          data-testid="reason-count"
          className={cn(
            "shrink-0 text-xs tabular-nums text-muted-foreground",
            hint && "text-destructive",
          )}
        >
          {length}/{REASON_MAX}
          {hint ? (
            <>
              {" "}
              <span className="block">{hint}</span>
            </>
          ) : null}
        </p>
      </div>
      {error ? <FieldError id={ids.error}>{error.message}</FieldError> : null}
    </Field>
  );
}
