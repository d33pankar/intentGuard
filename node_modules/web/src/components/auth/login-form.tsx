"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useQueryClient } from "@tanstack/react-query";
import { useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { Button } from "@/components/ui/button";
import { Field, FieldError, FieldLabel } from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { fieldMessages, problemMessage } from "@/lib/api/errors";
import { login, pendingFlows } from "@/lib/auth/api";
import { safeNext } from "@/lib/safe-next";

const schema = z.object({
  email: z.email("Enter a valid email address"),
  password: z.string().min(12, "Passwords are at least 12 characters"),
});

type Values = z.infer<typeof schema>;

export function LoginForm() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const next = useSearchParams().get("next");
  const [notice, setNotice] = useState<string | null>(null);
  const form = useForm<Values>({
    resolver: zodResolver(schema),
    defaultValues: { email: "", password: "" },
  });
  const { errors, isSubmitting } = form.formState;

  const onSubmit = form.handleSubmit(async (values) => {
    setNotice(null);
    const result = await login(values.email, values.password);
    if (result.ok || result.status === 409) {
      // Query keys carry no user: whatever an earlier user of this tab left
      // in the cache is dropped before the next page renders.
      queryClient.clear();
      router.push(safeNext(next));
      router.refresh();
      return;
    }
    if (
      result.status === 401 &&
      pendingFlows(result.error).includes("verify_email")
    ) {
      setNotice("Verify your email address first; we sent you a link.");
      return;
    }
    const fields = fieldMessages(result.error);
    for (const [name, message] of Object.entries(fields)) {
      if (name === "email" || name === "password") {
        form.setError(name, { message });
      }
    }
    if (Object.keys(fields).length === 0) {
      setNotice(problemMessage(result.error, "Sign-in failed"));
    }
  });

  return (
    <form
      onSubmit={onSubmit}
      noValidate
      className="space-y-4"
      aria-describedby="login-notice"
    >
      <Field data-invalid={errors.email ? true : undefined}>
        <FieldLabel htmlFor="login-email">Email</FieldLabel>
        <Input
          id="login-email"
          type="email"
          autoComplete="email"
          aria-invalid={errors.email ? true : undefined}
          {...form.register("email")}
        />
        {errors.email ? (
          <FieldError role="alert">{errors.email.message}</FieldError>
        ) : null}
      </Field>
      <Field data-invalid={errors.password ? true : undefined}>
        <FieldLabel htmlFor="login-password">Password</FieldLabel>
        <Input
          id="login-password"
          type="password"
          autoComplete="current-password"
          aria-invalid={errors.password ? true : undefined}
          {...form.register("password")}
        />
        {errors.password ? (
          <FieldError role="alert">{errors.password.message}</FieldError>
        ) : null}
      </Field>
      <Button type="submit" className="w-full" disabled={isSubmitting}>
        {isSubmitting ? "Signing in…" : "Sign in"}
      </Button>
      <output
        id="login-notice"
        className="block min-h-4 text-center text-xs text-muted-foreground"
      >
        {notice}
      </output>
      <p className="text-center text-xs text-muted-foreground">
        <a
          className="underline underline-offset-4 hover:text-primary"
          href="/account/password/reset"
        >
          Forgot your password?
        </a>
      </p>
    </form>
  );
}
