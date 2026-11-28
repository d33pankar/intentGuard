"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { productsCreateMutation } from "@intentguard/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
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
import { Textarea } from "@/components/ui/textarea";
import { fieldMessages, problemMessage } from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";

const schema = z.object({
  code: z
    .string()
    .min(1, "Give the product a code")
    .max(64)
    .regex(
      /^[a-z0-9](?:[a-z0-9_-]*[a-z0-9])?$/,
      "Lowercase letters, digits, dashes and underscores",
    ),
  name: z.string().min(1, "Give the product a name").max(200),
  description: z.string().max(4000).default(""),
});

type Values = z.input<typeof schema>;
type Parsed = z.output<typeof schema>;
const NAMES = ["code", "name", "description"] as const;

export function ProductForm({ onCreated }: { onCreated?: () => void }) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const form = useForm<Values, unknown, Parsed>({
    resolver: zodResolver(schema),
    defaultValues: { code: "", name: "", description: "" },
  });
  const create = useMutation({
    ...productsCreateMutation(),
    onSuccess: (data) => {
      form.reset();
      // Every product list is stale (the scoring form reads one too), and so
      // are the campaign lists: the product came with a default campaign.
      invalidateAfter(queryClient, "productChanged");
      onCreated?.();
      const id = data.data?.id;
      if (id) {
        router.push(`/products/${id}`);
      }
    },
    onError: (error) => {
      const fields = fieldMessages(error);
      let matched = false;
      for (const name of NAMES) {
        if (fields[name]) {
          form.setError(name, { message: fields[name] });
          matched = true;
        }
      }
      if (!matched) {
        form.setError("code", { message: problemMessage(error) });
      }
    },
  });
  const { errors } = form.formState;
  return (
    <form
      onSubmit={form.handleSubmit((values) =>
        create.mutate({ body: { ...values, metadata: {} } }),
      )}
      noValidate
      className="grid gap-4 sm:grid-cols-2"
      data-testid="product-form"
    >
      <Field data-invalid={errors.code ? true : undefined}>
        <FieldLabel htmlFor="product-code">Code</FieldLabel>
        <Input
          id="product-code"
          placeholder="gold-card"
          {...form.register("code")}
          aria-invalid={errors.code ? true : undefined}
        />
        <FieldDescription>Stable identifier used in imports.</FieldDescription>
        {errors.code ? (
          <FieldError role="alert">{errors.code.message}</FieldError>
        ) : null}
      </Field>
      <Field data-invalid={errors.name ? true : undefined}>
        <FieldLabel htmlFor="product-name">Name</FieldLabel>
        <Input
          id="product-name"
          placeholder="Gold Card"
          {...form.register("name")}
          aria-invalid={errors.name ? true : undefined}
        />
        {errors.name ? (
          <FieldError role="alert">{errors.name.message}</FieldError>
        ) : null}
      </Field>
      <Field className="sm:col-span-2">
        <FieldLabel htmlFor="product-description">Description</FieldLabel>
        <Textarea
          id="product-description"
          rows={2}
          {...form.register("description")}
        />
      </Field>
      <div className="sm:col-span-2">
        <Button type="submit" disabled={create.isPending}>
          {create.isPending ? "Creating…" : "Create product"}
        </Button>
      </div>
    </form>
  );
}
