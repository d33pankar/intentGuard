"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { customersResolveMutation } from "@intentguard/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useState } from "react";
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
import { fieldMessages, problemCode, problemNotice } from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";

const schema = z
  .object({
    phone: z.string().max(64).default(""),
    email: z.union([z.literal(""), z.email("Enter a valid email address")]),
    full_name: z.string().max(240).default(""),
    address: z.string().max(2000).default(""),
  })
  .refine((v) => v.phone.replace(/\D/g, "").length >= 7 || v.email !== "", {
    message: "Provide a phone number (7+ digits) or an email address",
    path: ["phone"],
  });

type Values = z.input<typeof schema>;
type Parsed = z.output<typeof schema>;
const NAMES = ["phone", "email", "full_name", "address"] as const;

export function CustomerResolveForm() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const [notice, setNotice] = useState<string | null>(null);
  const form = useForm<Values, unknown, Parsed>({
    resolver: zodResolver(schema),
    defaultValues: { phone: "", email: "", full_name: "", address: "" },
  });
  const resolve = useMutation({
    ...customersResolveMutation(),
    onSuccess: (data) => {
      // Every cached customer list (any search, any page) may lack the customer.
      invalidateAfter(queryClient, "customerResolved");
      const result = data.data;
      if (!result) {
        return;
      }
      form.reset();
      setNotice(
        result.status === "matched"
          ? `Matched existing customer ${result.customer.mid}.`
          : `Created ${result.customer.mid}.`,
      );
      router.push(`/customers/${result.customer.mid}`);
    },
    onError: (error) => {
      if (problemCode(error) === "identity_conflict") {
        // Refused, but recorded for review: this screen lists open conflicts.
        invalidateAfter(queryClient, "identityConflict");
      }
      const fields = fieldMessages(error);
      let matched = false;
      for (const name of NAMES) {
        if (fields[name]) {
          form.setError(name, { message: fields[name] });
          matched = true;
        }
      }
      if (!matched) {
        // An identity conflict names the conflict it was recorded as.
        setNotice(problemNotice(error));
      }
    },
  });
  const { errors } = form.formState;
  return (
    <form
      onSubmit={form.handleSubmit((values) =>
        resolve.mutate({
          body: {
            phone: values.phone || null,
            email: values.email || null,
            full_name: values.full_name,
            address: values.address,
          },
        }),
      )}
      noValidate
      className="grid gap-4 sm:grid-cols-2"
      data-testid="customer-form"
    >
      <Field data-invalid={errors.phone ? true : undefined}>
        <FieldLabel htmlFor="customer-phone">Phone</FieldLabel>
        <Input
          id="customer-phone"
          type="tel"
          placeholder="+91 98765 43210"
          {...form.register("phone")}
          aria-invalid={errors.phone ? true : undefined}
        />
        {errors.phone ? (
          <FieldError role="alert">{errors.phone.message}</FieldError>
        ) : null}
      </Field>
      <Field data-invalid={errors.email ? true : undefined}>
        <FieldLabel htmlFor="customer-email">Email</FieldLabel>
        <Input
          id="customer-email"
          type="email"
          placeholder="asha@example.com"
          {...form.register("email")}
          aria-invalid={errors.email ? true : undefined}
        />
        {errors.email ? (
          <FieldError role="alert">{errors.email.message}</FieldError>
        ) : null}
      </Field>
      <Field>
        <FieldLabel htmlFor="customer-name">Full name</FieldLabel>
        <Input id="customer-name" {...form.register("full_name")} />
      </Field>
      <Field>
        <FieldLabel htmlFor="customer-address">Address</FieldLabel>
        <Input id="customer-address" {...form.register("address")} />
        <FieldDescription>
          Matching is on phone or email; an existing customer is reused.
        </FieldDescription>
      </Field>
      <div className="sm:col-span-2 flex items-center gap-4">
        <Button type="submit" disabled={resolve.isPending}>
          {resolve.isPending ? "Resolving…" : "Add customer"}
        </Button>
        <output
          className="text-xs text-muted-foreground"
          data-testid="customer-notice"
        >
          {notice}
        </output>
      </div>
    </form>
  );
}
