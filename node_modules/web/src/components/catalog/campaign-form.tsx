"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { campaignsCreateMutation } from "@intentguard/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useForm } from "react-hook-form";
import { z } from "zod";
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
import { fieldMessages, problemMessage } from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";
import {
  WINDOW_POLICIES,
  WINDOW_POLICY_FIXED,
  windowPolicyDescription,
  windowPolicyOptOut,
} from "@/lib/windows";

const schema = z.object({
  name: z.string().min(1, "Give the campaign a name").max(200),
  window_policy: z.enum(["per_communication", "monthly", "rolling_30d"]),
});

type Values = z.infer<typeof schema>;

export function CampaignForm({ productId }: { productId: string }) {
  const queryClient = useQueryClient();
  const form = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: { name: "", window_policy: "per_communication" },
  });
  const create = useMutation({
    ...campaignsCreateMutation(),
    onSuccess: () => {
      form.reset();
      // The product page and the dashboard filter both list campaigns.
      invalidateAfter(queryClient, "campaignChanged");
    },
    onError: (error) => {
      const fields = fieldMessages(error);
      form.setError("name", {
        message: fields.name ?? fields.window_policy ?? problemMessage(error),
      });
    },
  });
  const { errors } = form.formState;
  const windowPolicy = form.watch("window_policy");
  return (
    <form
      onSubmit={form.handleSubmit((values) =>
        create.mutate({ body: { product_id: productId, ...values } }),
      )}
      noValidate
      className="flex flex-col gap-3 sm:flex-row sm:items-start"
      data-testid="campaign-form"
    >
      <Field className="flex-1" data-invalid={errors.name ? true : undefined}>
        <FieldLabel htmlFor="campaign-name">Campaign name</FieldLabel>
        <Input
          id="campaign-name"
          placeholder="Q4 push"
          {...form.register("name")}
          aria-invalid={errors.name ? true : undefined}
        />
        {errors.name ? (
          <FieldError role="alert">{errors.name.message}</FieldError>
        ) : null}
      </Field>
      <Field className="sm:w-72">
        <FieldLabel htmlFor="campaign-window">Window</FieldLabel>
        <NativeSelect
          className="w-full"
          id="campaign-window"
          {...form.register("window_policy")}
        >
          {WINDOW_POLICIES.map((w) => (
            <NativeSelectOption key={w.value} value={w.value}>
              {w.label}
            </NativeSelectOption>
          ))}
        </NativeSelect>
        <FieldDescription data-testid="campaign-window-description">
          {windowPolicyDescription(windowPolicy)} {WINDOW_POLICY_FIXED}
        </FieldDescription>
        {windowPolicyOptOut(windowPolicy) ? (
          <FieldDescription data-testid="campaign-window-opt-out">
            {windowPolicyOptOut(windowPolicy)}
          </FieldDescription>
        ) : null}
      </Field>
      <div className="sm:pt-6">
        <Button type="submit" disabled={create.isPending}>
          {create.isPending ? "Creating…" : "Add campaign"}
        </Button>
      </div>
    </form>
  );
}
