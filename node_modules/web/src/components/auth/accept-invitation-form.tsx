"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { invitationsAcceptMutation } from "@intentguard/api-client";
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

const schema = z
  .object({
    display_name: z.string().max(150),
    password: z
      .string()
      .min(12, "Passwords are at least 12 characters")
      .max(128),
    confirm: z.string(),
  })
  .refine((v) => v.password === v.confirm, {
    path: ["confirm"],
    message: "Passwords do not match",
  });

type Values = z.infer<typeof schema>;

export function AcceptInvitationForm({
  token,
  email,
}: {
  token: string;
  email: string;
}) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const form = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: { display_name: "", password: "", confirm: "" },
  });
  const accept = useMutation({
    ...invitationsAcceptMutation(),
    onSuccess: () => {
      // Accepting signs the invited user in and makes the organization active;
      // query keys carry neither, so drop the cache before the dashboard renders.
      queryClient.clear();
      router.push("/dashboard");
      router.refresh();
    },
    onError: (error) => {
      const fields = fieldMessages(error);
      form.setError("password", {
        message: fields.password ?? problemMessage(error),
      });
    },
  });
  const { errors } = form.formState;
  return (
    <form
      noValidate
      className="space-y-4"
      onSubmit={form.handleSubmit((v) =>
        // The token is a credential, so it travels in the body, never in a URL
        // (ADR-0015).
        accept.mutate({
          body: {
            token,
            password: v.password,
            display_name: v.display_name,
          },
        }),
      )}
    >
      <Field>
        <FieldLabel htmlFor="invite-email">Email</FieldLabel>
        <Input id="invite-email" value={email} readOnly />
        <FieldDescription>
          If this email already has an account, enter its password to join.
        </FieldDescription>
      </Field>
      <Field>
        <FieldLabel htmlFor="invite-name">Display name</FieldLabel>
        <Input
          id="invite-name"
          autoComplete="name"
          {...form.register("display_name")}
        />
      </Field>
      <Field data-invalid={errors.password ? true : undefined}>
        <FieldLabel htmlFor="invite-password">Password</FieldLabel>
        <Input
          id="invite-password"
          type="password"
          autoComplete="new-password"
          {...form.register("password")}
          aria-invalid={errors.password ? true : undefined}
        />
        {errors.password ? (
          <FieldError role="alert">{errors.password.message}</FieldError>
        ) : null}
      </Field>
      <Field data-invalid={errors.confirm ? true : undefined}>
        <FieldLabel htmlFor="invite-confirm">Confirm password</FieldLabel>
        <Input
          id="invite-confirm"
          type="password"
          autoComplete="new-password"
          {...form.register("confirm")}
          aria-invalid={errors.confirm ? true : undefined}
        />
        {errors.confirm ? (
          <FieldError role="alert">{errors.confirm.message}</FieldError>
        ) : null}
      </Field>
      <Button type="submit" className="w-full" disabled={accept.isPending}>
        {accept.isPending ? "Joining…" : "Accept invitation"}
      </Button>
    </form>
  );
}
