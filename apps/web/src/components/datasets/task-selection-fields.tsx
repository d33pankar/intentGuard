"use client";

import type { CampaignOut } from "@intentguard/api-client";
import { useId } from "react";
import { Controller } from "react-hook-form";
import type { TaskForm } from "@/components/datasets/new-task-form";
import {
  DayPeriodFields,
  SeedField,
} from "@/components/datasets/period-fields";
import { Checkbox } from "@/components/ui/checkbox";
import {
  Field,
  FieldContent,
  FieldDescription,
  FieldError,
  FieldLabel,
  FieldLegend,
  FieldSet,
} from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
import { channelName } from "@/lib/communications";
import { CHANNELS, TASK_MAX_ITEMS } from "@/lib/datasets/limits";
import { campaignLabel } from "@/lib/format";

function CampaignField({
  form,
  campaigns,
}: {
  form: TaskForm;
  campaigns: readonly CampaignOut[];
}) {
  const id = useId();
  const error = form.formState.errors.campaign_id;
  return (
    <Field data-invalid={error ? true : undefined}>
      <FieldLabel htmlFor={id}>Campaign</FieldLabel>
      <NativeSelect
        id={id}
        className="w-full"
        {...form.register("campaign_id")}
        aria-invalid={error ? true : undefined}
      >
        <NativeSelectOption value="">Any campaign</NativeSelectOption>
        {campaigns.map((c) => (
          <NativeSelectOption key={c.id} value={c.id}>
            {campaignLabel(c)}
          </NativeSelectOption>
        ))}
      </NativeSelect>
      {error ? <FieldError>{error.message}</FieldError> : null}
    </Field>
  );
}

function ChannelField({ form }: { form: TaskForm }) {
  const id = useId();
  const error = form.formState.errors.channel;
  return (
    <Field data-invalid={error ? true : undefined}>
      <FieldLabel htmlFor={id}>Channel</FieldLabel>
      <NativeSelect
        id={id}
        className="w-full"
        {...form.register("channel")}
        aria-invalid={error ? true : undefined}
      >
        <NativeSelectOption value="">Any channel</NativeSelectOption>
        {CHANNELS.map((channel) => (
          <NativeSelectOption key={channel} value={channel}>
            {channelName(channel)}
          </NativeSelectOption>
        ))}
      </NativeSelect>
      {error ? <FieldError>{error.message}</FieldError> : null}
    </Field>
  );
}

function NotInOtherTaskField({ form }: { form: TaskForm }) {
  const id = useId();
  return (
    <Controller
      name="not_in_other_task"
      control={form.control}
      render={({ field }) => (
        <Field orientation="horizontal">
          <Checkbox
            id={id}
            checked={field.value}
            onCheckedChange={(checked) => field.onChange(checked)}
          />
          <FieldContent>
            <FieldLabel htmlFor={id}>In no other task</FieldLabel>
            <FieldDescription>
              Leave out communications another task already holds.
            </FieldDescription>
          </FieldContent>
        </Field>
      )}
    />
  );
}

function SampleField({ form }: { form: TaskForm }) {
  const id = useId();
  const error = form.formState.errors.sample_size;
  return (
    <Field data-invalid={error ? true : undefined}>
      <FieldLabel htmlFor={id}>Sample size</FieldLabel>
      <Input
        id={id}
        inputMode="numeric"
        {...form.register("sample_size")}
        aria-invalid={error ? true : undefined}
      />
      <FieldDescription>
        At most {TASK_MAX_ITEMS.toLocaleString("en")} items.
      </FieldDescription>
      {error ? <FieldError>{error.message}</FieldError> : null}
    </Field>
  );
}

/**
 * What draws a task's items: a seeded sample of the organization's
 * communications that still hold their text, narrowed by campaign, period
 * of event time (whole UTC days), channel and "in no other task".
 */
export function TaskSelectionFields({
  form,
  campaigns,
}: {
  form: TaskForm;
  campaigns: readonly CampaignOut[];
}) {
  const { errors } = form.formState;
  return (
    <FieldSet className="gap-3">
      <FieldLegend variant="label">Selection</FieldLegend>
      <CampaignField form={form} campaigns={campaigns} />
      <DayPeriodFields
        legend="Event time (optional)"
        description="When the communications happened, in whole days (UTC), both included. Leave empty for any time."
        from={{
          registration: form.register("event_from"),
          error: errors.event_from?.message,
        }}
        to={{
          registration: form.register("event_to"),
          error: errors.event_to?.message,
        }}
      />
      <ChannelField form={form} />
      <NotInOtherTaskField form={form} />
      <div className="grid gap-4 sm:grid-cols-2">
        <SampleField form={form} />
        <SeedField
          input={{
            registration: form.register("seed"),
            error: errors.seed?.message,
          }}
          description="The same seed draws the same sample."
        />
      </div>
    </FieldSet>
  );
}
