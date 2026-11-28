"use client";

import {
  egressConsentsListOptions,
  llmCredentialsListOptions,
} from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import { ConsentsCard } from "@/components/llm/consents-card";
import { CredentialForm } from "@/components/llm/credential-form";
import { CredentialsCard } from "@/components/llm/credentials-card";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";

interface LlmProvidersPanelProps {
  /** `credentials.manage`: owners and admins. */
  canManage: boolean;
  /** `egress.consent`: owners. */
  canConsent: boolean;
  /** `research.manage`: registering an LLM scorer from a credential. */
  canRegisterScorer: boolean;
  /** The organization's slug, which an owner types to consent. */
  slug: string;
}

/**
 * Settings, LLM providers (ADR-0036): add a credential, the credentials
 * with their tests, usage and revocation, and each host's consent. Both
 * lists are read only for a member the API would show them to
 * (`credentials.manage`).
 */
export function LlmProvidersPanel({
  canManage,
  canConsent,
  canRegisterScorer,
  slug,
}: LlmProvidersPanelProps) {
  const credentials = useQuery({
    ...llmCredentialsListOptions(),
    enabled: canManage,
  });
  const consents = useQuery({
    ...egressConsentsListOptions(),
    enabled: canManage,
  });

  if (!canManage) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>LLM providers</CardTitle>
          <CardDescription>
            Credentials for LLM scorers, and consent to send text to them.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <p className="text-sm text-muted-foreground">
            LLM providers are managed by owners and admins, and only an owner
            consents to sending text to one.
          </p>
        </CardContent>
      </Card>
    );
  }

  const rows = credentials.data?.data ?? [];
  return (
    <div className="space-y-6" data-testid="llm-providers">
      <CredentialForm />
      <CredentialsCard
        credentials={rows}
        pending={credentials.isPending}
        error={credentials.error}
        canRegisterScorer={canRegisterScorer}
      />
      <ConsentsCard
        credentials={rows}
        consents={consents.data?.data?.items ?? []}
        statement={consents.data?.data?.statement ?? ""}
        statementVersion={consents.data?.data?.statement_version ?? 0}
        pending={consents.isPending}
        error={consents.error}
        canConsent={canConsent}
        slug={slug}
      />
    </div>
  );
}
