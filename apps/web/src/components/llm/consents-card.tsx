"use client";

import type {
  EgressConsentOut,
  LlmCredentialOut,
} from "@intentguard/api-client";
import { ConsentDialog } from "@/components/llm/consent-dialog";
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
import {
  consentByline,
  consentFor,
  consentHosts,
  consentState,
  consentStateText,
  providerOfHost,
} from "@/lib/llm";

interface ConsentsCardProps {
  credentials: readonly LlmCredentialOut[];
  consents: readonly EgressConsentOut[];
  /** The consent statement, as the API words it ("" until it is read). */
  statement: string;
  statementVersion: number;
  pending: boolean;
  error: unknown;
  /** Whether the member may grant and revoke (`egress.consent`: owners). */
  canConsent: boolean;
  slug: string;
}

/**
 * Each host the organization's credentials name, or that ever had a
 * consent row (ADR-0036), with its state and who granted or revoked it; a
 * consent given to an earlier statement needs consent again. An owner
 * opens the consent dialog for a host; an admin reads.
 */
export function ConsentsCard({
  credentials,
  consents,
  statement,
  statementVersion,
  pending,
  error,
  canConsent,
  slug,
}: ConsentsCardProps) {
  const hosts = consentHosts(credentials, consents);
  return (
    <Card data-testid="llm-consents">
      <CardHeader>
        <CardTitle>Consents</CardTitle>
        <CardDescription>
          No customer&apos;s words leave for a host until an owner consents to
          it.{" "}
          {canConsent
            ? "Consent is per host, and revoking it stops calls at once."
            : "Only an owner grants or revokes consent."}
        </CardDescription>
      </CardHeader>
      <CardContent>
        {pending ? <Skeleton className="h-12 w-full" /> : null}
        {error ? (
          <p className="text-sm text-destructive">{problemMessage(error)}</p>
        ) : null}
        {!pending && !error && hosts.length === 0 ? (
          <p
            className="text-sm text-muted-foreground"
            data-testid="llm-consents-empty"
          >
            No host yet: a credential names the host it sends to.
          </p>
        ) : null}
        <ul className="divide-y">
          {hosts.map((host) => {
            const consent = consentFor(consents, host);
            const state = consentState(consent);
            return (
              <li
                key={host}
                className="flex flex-wrap items-center justify-between gap-3 py-3 text-sm"
                data-testid="consent-row"
                data-host={host}
                data-state={state}
              >
                <div>
                  <p className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-xs">{host}</span>
                    <Badge
                      variant={state === "granted" ? "secondary" : "outline"}
                      data-testid="consent-state"
                    >
                      {consentStateText(consent)}
                    </Badge>
                  </p>
                  <p
                    className="text-xs text-muted-foreground"
                    data-testid="consent-row-byline"
                  >
                    {consent ? consentByline(consent) : "Never granted."}
                  </p>
                </div>
                {canConsent ? (
                  <ConsentDialog
                    host={host}
                    provider={providerOfHost(credentials, consents, host)}
                    consent={consent}
                    slug={slug}
                    statement={statement}
                    statementVersion={statementVersion}
                  />
                ) : null}
              </li>
            );
          })}
        </ul>
      </CardContent>
    </Card>
  );
}
