"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { orgsCreateMutation } from "@intentguard/api-client";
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
import { fieldMessages, problemMessage } from "@/lib/api/errors";

const schema = z.object({
  name: z.string().min(2, "Give the organization a name").max(200),
  slug: z
    .string()
    .min(2)
    .max(64)
    .regex(
      /^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$/,
      "Lowercase letters, digits and dashes",
    ),
});

type Values = z.infer<typeof schema>;

export function CreateOrgForm() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const form = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: { name: "", slug: "" },
  });
  const create = useMutation({
    ...orgsCreateMutation(),
    onSuccess: () => {
      // The new organization is now the active one, and query keys carry no
      // organization: drop the cache before its dashboard renders.
      queryClient.clear();
      router.push("/dashboard");
      router.refresh();
    },
    onError: (error) => {
      const fields = fieldMessages(error);
      for (const [name, message] of Object.entries(fields)) {
        if (name === "name" || name === "slug") {
          form.setError(name, { message });
        }
      }
      if (Object.keys(fields).length === 0) {
        form.setError("slug", { message: problemMessage(error) });
      }
    },
  });
  const { errors } = form.formState;
  return (
    <form
      onSubmit={form.handleSubmit((values) => create.mutate({ body: values }))}
      noValidate
      className="space-y-4"
    >
      <Field data-invalid={errors.name ? true : undefined}>
        <FieldLabel htmlFor="org-name">Organization name</FieldLabel>
        <Input
          id="org-name"
          {...form.register("name")}
          aria-invalid={errors.name ? true : undefined}
        />
        {errors.name ? (
          <FieldError role="alert">{errors.name.message}</FieldError>
        ) : null}
      </Field>
      <Field data-invalid={errors.slug ? true : undefined}>
        <FieldLabel htmlFor="org-slug">Slug</FieldLabel>
        <Input
          id="org-slug"
          placeholder="acme"
          {...form.register("slug")}
          aria-invalid={errors.slug ? true : undefined}
        />
        <FieldDescription>
          Short identifier used in URLs and exports.
        </FieldDescription>
        {errors.slug ? (
          <FieldError role="alert">{errors.slug.message}</FieldError>
        ) : null}
      </Field>
      <Button type="submit" className="w-full" disabled={create.isPending}>
        {create.isPending ? "Creating…" : "Create organization"}
      </Button>
    </form>
  );
}
