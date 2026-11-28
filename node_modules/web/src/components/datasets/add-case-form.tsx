"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import {
  type CampaignOut,
  type CaseItemIn,
  campaignsListOptions,
  customersGetOptions,
} from "@intentguard/api-client";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useId } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { useAddCase } from "@/components/datasets/use-add-case";
import { Button } from "@/components/ui/button";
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
import { problemCode, problemMessage } from "@/lib/api/errors";
import { campaignLabel } from "@/lib/format";
import { ROLLING_WINDOW } from "@/lib/windows";

/*
 * "Add a case" on a case task's page (slice 4.9, `research.manage`): a
 * customer by MID, one of the organization's campaigns that decides by
 * windows, and its window: a month for a monthly campaign, or the end of a
 * rolling one's 30 days, in UTC. A windowed decision's page adds its own
 * case in one click; this form is for a case no decision page is open on.
 */

const MID = /^MID-\d+$/;
const MONTH = /^\d{4}-(0[1-9]|1[0-2])$/;
// `datetime-local` gives minutes, or seconds when they are set.
const LOCAL_INSTANT = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2})?$/;

export const addCaseSchema = z
  .object({
    mid: z
      .string()
      .trim()
      .toUpperCase()
      .regex(MID, "A customer's MID, such as MID-000042"),
    campaign_id: z.string().min(1, "Choose a campaign that decides by windows"),
    month: z.string(),
    window_end: z.string(),
    rolling: z.boolean(),
  })
  .superRefine((v, ctx) => {
    if (!v.campaign_id) {
      return;
    }
    if (!v.rolling && !MONTH.test(v.month)) {
      ctx.addIssue({
        code: "custom",
        path: ["month"],
        message: "Choose the month",
      });
    }
    if (v.rolling && !LOCAL_INSTANT.test(v.window_end)) {
      ctx.addIssue({
        code: "custom",
        path: ["window_end"],
        message: "Give the window's end, in UTC",
      });
    }
  });

type AddCaseValues = z.input<typeof addCaseSchema>;
type AddCaseParsed = z.output<typeof addCaseSchema>;

const DEFAULTS: AddCaseValues = {
  mid: "",
  campaign_id: "",
  month: "",
  window_end: "",
  rolling: false,
};

/** The campaigns a case can be of: those that decide by windows. */
export function windowedCampaigns(
  campaigns: readonly CampaignOut[],
): CampaignOut[] {
  return campaigns.filter((c) => c.window_policy !== "per_communication");
}

/** The case's window as the API names it, from the form's month or UTC end. */
export function caseWindowOf(
  values: Pick<AddCaseParsed, "rolling" | "month" | "window_end">,
): Pick<CaseItemIn, "window_id" | "window_end"> {
  if (!values.rolling) {
    return { window_id: values.month, window_end: null };
  }
  const seconds = values.window_end.length === 16 ? ":00" : "";
  return {
    window_id: ROLLING_WINDOW,
    window_end: `${values.window_end}${seconds}Z`,
  };
}

/** The form: who, which campaign and which window; the case goes to the end of this task. */
export function AddCaseForm({ taskId }: { taskId: string }) {
  const ids = {
    mid: useId(),
    campaign: useId(),
    month: useId(),
    end: useId(),
  };
  const queryClient = useQueryClient();
  const campaigns = useQuery(campaignsListOptions({ query: {} }));
  const offered = windowedCampaigns(campaigns.data?.data ?? []);
  const form = useForm<AddCaseValues, unknown, AddCaseParsed>({
    resolver: zodResolver(addCaseSchema),
    defaultValues: DEFAULTS,
  });
  const addCase = useAddCase({
    onAdded: () => form.reset({ ...form.getValues(), mid: "" }),
  });
  const chosen = offered.find((c) => c.id === form.watch("campaign_id"));
  const rolling = chosen?.window_policy === ROLLING_WINDOW;
  const { errors } = form.formState;
  // Busy from the MID lookup on (the submit's own await), then the add itself.
  const busy = form.formState.isSubmitting || addCase.pending;

  const submit = async (values: AddCaseParsed) => {
    let customerId: string | undefined;
    try {
      const customer = await queryClient.fetchQuery(
        customersGetOptions({ path: { mid: values.mid } }),
      );
      customerId = customer.data?.id;
    } catch (error) {
      form.setError("mid", {
        message:
          problemCode(error) === "not_found"
            ? "No customer of this organization has this MID."
            : problemMessage(error),
      });
      return;
    }
    if (!customerId) {
      form.setError("mid", {
        message: "No customer of this organization has this MID.",
      });
      return;
    }
    addCase.submit(taskId, {
      kind: "case",
      customer_id: customerId,
      campaign_id: values.campaign_id,
      ...caseWindowOf(values),
    });
  };

  return (
    <form
      noValidate
      className="grid gap-4 sm:grid-cols-3"
      data-testid="add-case-form"
      onSubmit={form.handleSubmit(submit)}
    >
      <Field data-invalid={errors.mid ? true : undefined}>
        <FieldLabel htmlFor={ids.mid}>Customer MID</FieldLabel>
        <Input
          id={ids.mid}
          autoComplete="off"
          placeholder="MID-000042"
          {...form.register("mid")}
          aria-invalid={errors.mid ? true : undefined}
        />
        {errors.mid ? <FieldError>{errors.mid.message}</FieldError> : null}
      </Field>
      <Field data-invalid={errors.campaign_id ? true : undefined}>
        <FieldLabel htmlFor={ids.campaign}>Campaign</FieldLabel>
        <NativeSelect
          id={ids.campaign}
          className="w-full"
          {...form.register("campaign_id", {
            onChange: (event) => {
              const next = offered.find((c) => c.id === event.target.value);
              form.setValue("rolling", next?.window_policy === ROLLING_WINDOW);
            },
          })}
          aria-invalid={errors.campaign_id ? true : undefined}
        >
          <NativeSelectOption value="">Choose a campaign</NativeSelectOption>
          {offered.map((c) => (
            <NativeSelectOption key={c.id} value={c.id}>
              {campaignLabel(c)}
            </NativeSelectOption>
          ))}
        </NativeSelect>
        <FieldDescription>
          {campaigns.isSuccess && offered.length === 0
            ? "No campaign decides by windows: a case is a window of one."
            : "Only campaigns that decide by windows have cases."}
        </FieldDescription>
        {errors.campaign_id ? (
          <FieldError>{errors.campaign_id.message}</FieldError>
        ) : null}
      </Field>
      {rolling ? (
        <Field data-invalid={errors.window_end ? true : undefined}>
          <FieldLabel htmlFor={ids.end}>Window end (UTC)</FieldLabel>
          <Input
            id={ids.end}
            type="datetime-local"
            {...form.register("window_end")}
            aria-invalid={errors.window_end ? true : undefined}
          />
          <FieldDescription>
            The case is the 30 days up to this instant, as a decision of the
            window names its end.
          </FieldDescription>
          {errors.window_end ? (
            <FieldError>{errors.window_end.message}</FieldError>
          ) : null}
        </Field>
      ) : (
        <Field data-invalid={errors.month ? true : undefined}>
          <FieldLabel htmlFor={ids.month}>Month</FieldLabel>
          <Input
            id={ids.month}
            type="month"
            {...form.register("month")}
            aria-invalid={errors.month ? true : undefined}
          />
          <FieldDescription>The calendar month, in UTC.</FieldDescription>
          {errors.month ? (
            <FieldError>{errors.month.message}</FieldError>
          ) : null}
        </Field>
      )}
      <div className="flex flex-wrap items-center gap-4 sm:col-span-3">
        <Button type="submit" disabled={busy}>
          {busy ? "Adding…" : "Add the case"}
        </Button>
        <p className="text-xs text-muted-foreground">
          Whoever adds a case does not label it: two other people do.
        </p>
        <output
          className="text-sm text-destructive"
          data-testid="add-case-form-refused"
        >
          {addCase.refusal}
        </output>
        {addCase.added && !addCase.refusal ? (
          <output
            className="text-sm text-muted-foreground"
            data-testid="add-case-form-added"
          >
            Added: the task holds it now.
          </output>
        ) : null}
      </div>
    </form>
  );
}
