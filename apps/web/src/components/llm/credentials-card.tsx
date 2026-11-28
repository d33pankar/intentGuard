"use client";

import type { LlmCredentialOut } from "@intentguard/api-client";
import { CredentialTest } from "@/components/llm/credential-test";
import { LlmScorerDialog } from "@/components/llm/llm-scorer-dialog";
import { RevokeCredentialDialog } from "@/components/llm/revoke-credential-dialog";
import { Badge } from "@/components/ui/badge";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { problemMessage } from "@/lib/api/errors";
import { formatDate } from "@/lib/format";
import {
  credentialStatusLabel,
  lastErrorText,
  providerLabel,
  secretPrefixText,
  usageText,
} from "@/lib/llm";

const TERM = "text-muted-foreground";

/** One credential: what it names, its usage and last error, and what may be done with it. */
function CredentialRow({
  credential: c,
  canRegisterScorer,
}: {
  credential: LlmCredentialOut;
  canRegisterScorer: boolean;
}) {
  const active = c.status === "active";
  const consented = c.consent_granted === true;
  return (
    <li
      className="space-y-3 py-4"
      data-testid="llm-credential-row"
      data-label={c.label}
      data-status={c.status}
    >
      <div className="flex flex-wrap items-center gap-2">
        <p className="font-medium">{c.label}</p>
        <Badge
          variant={active ? "secondary" : "outline"}
          data-testid="llm-credential-status"
        >
          {credentialStatusLabel(c.status)}
        </Badge>
      </div>
      <dl className="grid grid-cols-[8rem_minmax(0,1fr)] gap-x-4 gap-y-1 text-sm">
        <dt className={TERM}>Provider</dt>
        <dd data-testid="llm-credential-provider">
          {providerLabel(c.provider)}
        </dd>
        <dt className={TERM}>Host</dt>
        <dd className="font-mono text-xs leading-5" data-testid="llm-host">
          {c.host}
          <span className="block break-all text-muted-foreground">
            {c.base_url}
          </span>
        </dd>
        <dt className={TERM}>Model</dt>
        <dd className="break-all font-mono text-xs leading-5">{c.model}</dd>
        <dt className={TERM}>Secret</dt>
        <dd
          className="font-mono text-xs leading-5"
          data-testid="llm-secret-prefix"
        >
          {active ? secretPrefixText(c.secret_prefix) : "erased"}
        </dd>
        <dt className={TERM}>Today</dt>
        <dd className="tabular-nums" data-testid="llm-credential-usage">
          {usageText(c)}
        </dd>
        <dt className={TERM}>Consent</dt>
        <dd data-testid="llm-credential-consent">
          {consented
            ? "An owner consented to sending text to its host."
            : "No consent for its host: it scores nothing until an owner consents."}
        </dd>
        <dt className={TERM}>Last error</dt>
        <dd data-testid="llm-credential-error">
          {c.last_error_code ? (
            <>
              {lastErrorText(c.last_error_code)}{" "}
              <span className="font-mono text-xs text-muted-foreground">
                {c.last_error_code}
              </span>
            </>
          ) : (
            "None"
          )}
        </dd>
        <dt className={TERM}>Last used</dt>
        <dd>{c.last_used_at ? formatDate(c.last_used_at) : "Never"}</dd>
        {c.revoked_at ? (
          <>
            <dt className={TERM}>Revoked</dt>
            <dd>{formatDate(c.revoked_at)}</dd>
          </>
        ) : null}
      </dl>
      {active ? (
        <div className="flex flex-wrap items-start gap-2">
          <CredentialTest credentialId={c.id} label={c.label} />
          {canRegisterScorer && consented ? (
            <LlmScorerDialog credential={c} />
          ) : null}
          <RevokeCredentialDialog credentialId={c.id} label={c.label} />
        </div>
      ) : null}
    </li>
  );
}

/**
 * The organization's LLM provider credentials (ADR-0036), revoked ones
 * kept for the record: each with its host and model, the first characters
 * of its secret (never more), today's calls against its cap, whether its
 * host has an owner's consent and its last error. An active one is tested,
 * revoked after asking, and, with `research.manage` and consent, turned
 * into an LLM scorer.
 */
export function CredentialsCard({
  credentials,
  pending,
  error,
  canRegisterScorer,
}: {
  credentials: readonly LlmCredentialOut[];
  pending: boolean;
  error: unknown;
  canRegisterScorer: boolean;
}) {
  return (
    <Card data-testid="llm-credentials">
      <CardHeader>
        <CardTitle>Credentials</CardTitle>
        <CardDescription>
          Each names one endpoint and model. The secret is never shown again:
          only its first characters.
        </CardDescription>
      </CardHeader>
      <CardContent>
        {pending ? <Skeleton className="h-16 w-full" /> : null}
        {error ? (
          <p className="text-sm text-destructive">{problemMessage(error)}</p>
        ) : null}
        {!pending && !error && credentials.length === 0 ? (
          <p
            className="text-sm text-muted-foreground"
            data-testid="llm-credentials-empty"
          >
            No credential yet: add one above.
          </p>
        ) : null}
        <ul className="divide-y">
          {credentials.map((c) => (
            <CredentialRow
              key={c.id}
              credential={c}
              canRegisterScorer={canRegisterScorer}
            />
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}
