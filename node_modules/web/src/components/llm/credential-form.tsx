"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { llmCredentialsCreate } from "@intentguard/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useId, useRef, useState } from "react";
import { useForm, useWatch } from "react-hook-form";
import { SecretInput, takeSecret } from "@/components/llm/secret-input";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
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
import { invalidateAfter } from "@/lib/api/invalidate";
import {
  baseUrlAfterProviderChange,
  baseUrlHelp,
  CAP_DEFAULT,
  CAP_MAX,
  type CredentialParsed,
  type CredentialValues,
  credentialRefusal,
  credentialSchema,
  DEFAULT_PROVIDER,
  PROVIDERS,
  providerBaseUrl,
  providerLabel,
  providerNeedsKey,
  secretProblem,
} from "@/lib/llm";

const DEFAULTS: CredentialValues = {
  label: "",
  provider: DEFAULT_PROVIDER,
  base_url: "",
  model: "",
  daily_request_cap: CAP_DEFAULT,
};

/**
 * Add an LLM provider credential (ADR-0036, `credentials.manage`): a label,
 * the provider (OpenAI-compatible, Anthropic or Google), the endpoint's base
 * URL (on the operator's allowlist, fixed once added), the provider's model
 * id, the secret and a daily cap. Choosing Anthropic or Google fills in the
 * vendor's endpoint, which stays editable, and makes the secret required
 * (an OpenAI-compatible endpoint may take no key).
 *
 * The secret is write-only. It is read from its field at submit, sent in
 * the request body alone, and the field is emptied at once, whatever the
 * answer: it is never in the form's state, the mutation's variables (it is
 * read inside the request), the URL, a log or the page again. The list
 * shows the prefix the API keeps. A refusal is worded at its field or in
 * the form's notice; the secret has to be typed again after one.
 */
export function CredentialForm() {
  const ids = {
    label: useId(),
    provider: useId(),
    baseUrl: useId(),
    model: useId(),
    secret: useId(),
    secretHelp: useId(),
    cap: useId(),
  };
  const queryClient = useQueryClient();
  const secretRef = useRef<HTMLInputElement>(null);
  const [secretError, setSecretError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [added, setAdded] = useState<string | null>(null);
  const form = useForm<CredentialValues, unknown, CredentialParsed>({
    resolver: zodResolver(credentialSchema),
    defaultValues: DEFAULTS,
  });
  const provider =
    useWatch({ control: form.control, name: "provider" }) ?? DEFAULT_PROVIDER;
  const keyRequired = providerNeedsKey(provider);
  const providerField = form.register("provider", {
    // The vendor's own endpoint, unless the member typed another.
    onChange: (event: { target: { value: string } }) => {
      form.setValue(
        "base_url",
        baseUrlAfterProviderChange(
          form.getValues("base_url"),
          event.target.value,
        ),
        { shouldDirty: true },
      );
      form.clearErrors("base_url");
      setSecretError(null);
    },
  });
  const create = useMutation({
    // The variables hold the other fields; the secret joins the body here.
    mutationFn: async (fields: CredentialParsed) => {
      const { data } = await llmCredentialsCreate({
        body: { ...fields, secret: takeSecret(secretRef.current) },
        throwOnError: true,
      });
      return data;
    },
    onSuccess: (data) => {
      form.reset(DEFAULTS);
      setAdded(
        `Added ${data.data?.label ?? "the credential"}. Its secret is sealed and is never shown again; the list shows its first characters.`,
      );
      void invalidateAfter(queryClient, "llmCredentialCreated");
    },
    onError: (error) => {
      const refusal = credentialRefusal(error);
      if (refusal.field === "secret") {
        setSecretError(refusal.message);
      } else if (refusal.field) {
        form.setError(refusal.field, { message: refusal.message });
      } else {
        setNotice(refusal.message);
      }
    },
    onSettled: () => {
      // Whatever came back, the field is empty (it was emptied when read).
      takeSecret(secretRef.current);
    },
  });
  const { errors } = form.formState;
  const pending = create.isPending;

  return (
    <Card>
      <CardHeader>
        <CardTitle>Add a credential</CardTitle>
        <CardDescription>
          An endpoint of an OpenAI-compatible provider, Anthropic or Google and
          its key, for LLM scorers. Nothing is sent to it until an owner
          consents to its host, apart from the test&apos;s one invented
          sentence.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <form
          method="post"
          onSubmit={form.handleSubmit((values) => {
            setNotice(null);
            setAdded(null);
            const problem = secretProblem(
              secretRef.current?.value ?? "",
              values.provider,
            );
            if (problem) {
              takeSecret(secretRef.current);
              setSecretError(problem);
              return;
            }
            setSecretError(null);
            create.mutate(values);
          })}
          noValidate
          className="grid gap-4 sm:grid-cols-2"
          data-testid="llm-credential-form"
        >
          <Field data-invalid={errors.label ? true : undefined}>
            <FieldLabel htmlFor={ids.label}>Label</FieldLabel>
            <Input
              id={ids.label}
              {...form.register("label")}
              disabled={pending}
              aria-invalid={errors.label ? true : undefined}
            />
            <FieldDescription>
              How the list names it; unique in your organization.
            </FieldDescription>
            {errors.label ? (
              <FieldError>{errors.label.message}</FieldError>
            ) : null}
          </Field>
          <Field>
            <FieldLabel htmlFor={ids.provider}>Provider</FieldLabel>
            <NativeSelect
              className="w-full"
              id={ids.provider}
              {...providerField}
              disabled={pending}
            >
              {PROVIDERS.map((p) => (
                <NativeSelectOption key={p.value} value={p.value}>
                  {p.label}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          </Field>
          <Field
            className="sm:col-span-2"
            data-invalid={errors.base_url ? true : undefined}
          >
            <FieldLabel htmlFor={ids.baseUrl}>Base URL</FieldLabel>
            <Input
              id={ids.baseUrl}
              inputMode="url"
              autoComplete="off"
              spellCheck={false}
              placeholder={
                providerBaseUrl(provider) || "https://api.example.com/v1"
              }
              {...form.register("base_url")}
              disabled={pending}
              aria-invalid={errors.base_url ? true : undefined}
            />
            <FieldDescription data-testid="llm-base-url-help">
              {baseUrlHelp(provider)}
            </FieldDescription>
            {errors.base_url ? (
              <FieldError>{errors.base_url.message}</FieldError>
            ) : null}
          </Field>
          <Field data-invalid={errors.model ? true : undefined}>
            <FieldLabel htmlFor={ids.model}>Model id</FieldLabel>
            <Input
              id={ids.model}
              autoComplete="off"
              spellCheck={false}
              {...form.register("model")}
              disabled={pending}
              aria-invalid={errors.model ? true : undefined}
            />
            <FieldDescription>
              The provider&apos;s model id, exactly as it names it.
            </FieldDescription>
            {errors.model ? (
              <FieldError>{errors.model.message}</FieldError>
            ) : null}
          </Field>
          <Field data-invalid={errors.daily_request_cap ? true : undefined}>
            <FieldLabel htmlFor={ids.cap}>Daily request cap</FieldLabel>
            <Input
              id={ids.cap}
              type="number"
              inputMode="numeric"
              min={1}
              max={CAP_MAX}
              step={1}
              {...form.register("daily_request_cap")}
              disabled={pending}
              aria-invalid={errors.daily_request_cap ? true : undefined}
            />
            <FieldDescription>
              Calls a day, counted from midnight UTC, tests included.
            </FieldDescription>
            {errors.daily_request_cap ? (
              <FieldError>{errors.daily_request_cap.message}</FieldError>
            ) : null}
          </Field>
          <Field
            className="sm:col-span-2"
            data-invalid={secretError ? true : undefined}
          >
            <FieldLabel htmlFor={ids.secret}>Secret</FieldLabel>
            <SecretInput
              id={ids.secret}
              inputRef={secretRef}
              disabled={pending}
              invalid={secretError !== null}
              describedBy={ids.secretHelp}
            />
            <FieldDescription id={ids.secretHelp}>
              Write-only: sealed at rest and never shown again. The field
              empties when you submit; type it again if the form is refused.{" "}
              {keyRequired
                ? `Required: ${providerLabel(provider)} takes no request without a key.`
                : "Leave it blank for an endpoint that takes no key."}
            </FieldDescription>
            {secretError ? <FieldError>{secretError}</FieldError> : null}
          </Field>
          <div className="space-y-2 sm:col-span-2">
            <output
              className="block min-h-4 text-sm text-destructive"
              data-testid="llm-credential-notice"
            >
              {notice}
            </output>
            <output
              className="block text-sm text-muted-foreground"
              data-testid="llm-credential-added"
            >
              {added}
            </output>
            <Button type="submit" disabled={pending}>
              {pending ? "Adding…" : "Add credential"}
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}
