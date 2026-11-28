"use client";

import type { PolicyOut } from "@intentguard/api-client";
import type { UseFormReturn } from "react-hook-form";
import { z } from "zod";
import type {
  PolicyParsed,
  PolicyValues,
} from "@/components/catalog/policy-version-form";
import {
  Field,
  FieldDescription,
  FieldError,
  FieldLabel,
  FieldLegend,
  FieldSet,
} from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { fieldMessages } from "@/lib/api/errors";
import { CUTOFF_HOURS, MIN_CHANNELS } from "@/lib/windows";

/*
 * When a windowed campaign's window is ready to decide (slice 4.8,
 * ADR-0035): it waits for `min_channels` channels with a usable score (a
 * bare reply counts only at 1), or until `cutoff_hours`
 * after its first communication was received, and then decides with what
 * it has. An opt-out never waits. A per-communication campaign never reads
 * them: its form shows neither and a new version keeps the current
 * version's.
 */

export const MIN_CHANNELS_RULE = `Channels needed is a whole number from ${MIN_CHANNELS.min} to ${MIN_CHANNELS.max}`;
export const CUTOFF_HOURS_RULE = `Decide anyway after is a whole number of hours from ${CUTOFF_HOURS.min} to ${CUTOFF_HOURS.max}`;

/** A whole number from `min` to `max`, one message for every way it is not. */
function wholeNumber(bounds: { min: number; max: number }, rule: string) {
  return z.coerce
    .number({ message: rule })
    .int(rule)
    .min(bounds.min, rule)
    .max(bounds.max, rule);
}

/** The readiness fields of the policy form's schema, in the API's bounds. */
export const readinessShape = {
  min_channels: wholeNumber(MIN_CHANNELS, MIN_CHANNELS_RULE),
  cutoff_hours: wholeNumber(CUTOFF_HOURS, CUTOFF_HOURS_RULE),
};

/** The readiness as a version sends it. */
export interface ReadinessBody {
  min_channels: number;
  cutoff_hours: number;
}

/**
 * The current version's readiness, or the API's defaults for a campaign's
 * first version: the form starts from it, so an unchanged save keeps it.
 */
export function storedReadiness(current: PolicyOut | undefined): ReadinessBody {
  return {
    min_channels: current?.min_channels ?? MIN_CHANNELS.default,
    cutoff_hours: current?.cutoff_hours ?? CUTOFF_HOURS.default,
  };
}

/**
 * What the version sends: a windowed campaign the form's values, a
 * per-communication one, which never reads them, the stored ones unchanged.
 */
export function readinessBody(
  values: Pick<PolicyParsed, "min_channels" | "cutoff_hours">,
  current: PolicyOut | undefined,
  windowed: boolean,
): ReadinessBody {
  return windowed
    ? { min_channels: values.min_channels, cutoff_hours: values.cutoff_hours }
    : storedReadiness(current);
}

export type ReadinessField = keyof ReadinessBody;

/** The readiness field a refusal names, with the API's message, or null. */
export function readinessRefusal(
  error: unknown,
): { name: ReadinessField; message: string } | null {
  const fields = fieldMessages(error);
  for (const name of ["min_channels", "cutoff_hours"] as const) {
    if (fields[name]) {
      return { name, message: fields[name] };
    }
  }
  return null;
}

type PolicyForm = UseFormReturn<PolicyValues, unknown, PolicyParsed>;

/** How many channels a window waits for, and for how long at most, explained. */
export function PolicyReadinessFields({ form }: { form: PolicyForm }) {
  const { errors } = form.formState;
  return (
    <FieldSet className="gap-2" data-testid="policy-readiness">
      <FieldLegend variant="label">When a window decides</FieldLegend>
      <FieldDescription>
        The window waits for this many channels with a usable score, or until
        this many hours after its first communication arrived, and then decides
        with what it has. An opt-out never waits: a window with one decides at
        once.
      </FieldDescription>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field data-invalid={errors.min_channels ? true : undefined}>
          <FieldLabel htmlFor="policy-min-channels">
            Channels needed before deciding
          </FieldLabel>
          <Input
            id="policy-min-channels"
            type="number"
            inputMode="numeric"
            min={MIN_CHANNELS.min}
            max={MIN_CHANNELS.max}
            step="1"
            {...form.register("min_channels")}
            aria-invalid={errors.min_channels ? true : undefined}
          />
          <FieldDescription>
            {MIN_CHANNELS.min} to {MIN_CHANNELS.max}. At 1 a window decides on
            its first scored communication, a bare reply included. Above 1 a
            channel counts once it has a usable score (a bare reply has none),
            however many of its communications arrive.
          </FieldDescription>
          {errors.min_channels ? (
            <FieldError role="alert">{errors.min_channels.message}</FieldError>
          ) : null}
        </Field>
        <Field data-invalid={errors.cutoff_hours ? true : undefined}>
          <FieldLabel htmlFor="policy-cutoff-hours">
            Decide anyway after (hours)
          </FieldLabel>
          <Input
            id="policy-cutoff-hours"
            type="number"
            inputMode="numeric"
            min={CUTOFF_HOURS.min}
            max={CUTOFF_HOURS.max}
            step="1"
            {...form.register("cutoff_hours")}
            aria-invalid={errors.cutoff_hours ? true : undefined}
          />
          <FieldDescription>
            {CUTOFF_HOURS.min} to {CUTOFF_HOURS.max} (30 days), counted from
            when the window&apos;s first communication was received, not its
            event time. A window whose communications all failed waits until
            then too.
          </FieldDescription>
          {errors.cutoff_hours ? (
            <FieldError role="alert">{errors.cutoff_hours.message}</FieldError>
          ) : null}
        </Field>
      </div>
    </FieldSet>
  );
}
