"use client";

import {
  type ConflictCandidateOut,
  customerStatusListOptions,
} from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { MidLink } from "@/components/customers/mid-link";
import { StatusPill } from "@/components/status/status-pill";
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
import { campaignLabel } from "@/lib/format";
import { submittedText } from "@/lib/reviews";
import { attemptsSentence } from "@/lib/status";

/** What the submission gave, in the order a reviewer compares it with the candidates. */
const SUBMITTED_FIELDS = [
  { key: "phone", label: "Phone", mono: true },
  { key: "email", label: "Email", mono: true },
  { key: "full_name", label: "Name", mono: false },
] as const;

/** The refused submission's identifiers and name, as they came. */
export function SubmittedCard({
  submitted,
}: {
  submitted: Readonly<Record<string, unknown>>;
}) {
  return (
    <Card data-testid="conflict-submitted">
      <CardHeader>
        <CardTitle>Submitted</CardTitle>
        <CardDescription>
          What the refused submission said, as it came. Its phone and its email
          belong to different customers; nothing was recorded for it.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-2 text-sm">
          {SUBMITTED_FIELDS.map((field) => (
            <div key={field.key} className="contents">
              <dt className="text-muted-foreground">{field.label}</dt>
              <dd
                className={field.mono ? "font-mono text-xs leading-5" : ""}
                data-testid={`submitted-${field.key}`}
              >
                {submittedText(submitted, field.key) || "—"}
              </dd>
            </div>
          ))}
        </dl>
      </CardContent>
    </Card>
  );
}

/**
 * A customer the submission's identifiers named: its MID, which opens it,
 * its name and identifiers, where it was merged if it was, and where it
 * stands in each campaign over its merge group (ADR-0021).
 */
export function CandidateCard({
  candidate,
  survivor,
}: {
  candidate: ConflictCandidateOut;
  /** Whether a same-customer verdict named this candidate as the one that survives. */
  survivor: boolean;
}) {
  return (
    <Card data-testid="conflict-candidate" data-mid={candidate.mid}>
      <CardHeader>
        <CardTitle className="flex flex-wrap items-center gap-2">
          <Link
            className="font-mono hover:underline"
            href={`/customers/${candidate.mid}`}
          >
            {candidate.mid}
          </Link>
          {survivor ? (
            <Badge className="bg-brand-mist text-brand-navy">Survivor</Badge>
          ) : null}
        </CardTitle>
        <CardDescription>
          {candidate.full_name || "Unnamed customer"}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4 text-sm">
        {candidate.merged_into_mid ? (
          <p data-testid="candidate-merged">
            Merged into <MidLink mid={candidate.merged_into_mid} />
          </p>
        ) : null}
        <Identifiers candidate={candidate} />
        <CandidateStatuses mid={candidate.mid} />
      </CardContent>
    </Card>
  );
}

/** Each identifier with its kind: the phones and emails a reviewer compares. */
function Identifiers({ candidate }: { candidate: ConflictCandidateOut }) {
  if (candidate.identifiers.length === 0) {
    return <p className="text-muted-foreground">No identifiers.</p>;
  }
  return (
    <ul className="space-y-1" data-testid="candidate-identifiers">
      {candidate.identifiers.map((identifier) => (
        <li
          key={`${identifier.kind}-${identifier.position}`}
          className="flex flex-wrap items-baseline gap-2"
        >
          <span className="w-12 text-xs uppercase tracking-wide text-muted-foreground">
            {identifier.kind}
          </span>
          <span className="font-mono text-xs">{identifier.value}</span>
        </li>
      ))}
    </ul>
  );
}

/** The candidate's campaigns, one line each: the status its history gives and its attempts. */
function CandidateStatuses({ mid }: { mid: string }) {
  const statuses = useQuery(
    customerStatusListOptions({ query: { customer: mid } }),
  );
  const rows = statuses.data?.data?.items ?? [];
  return (
    <div className="space-y-2">
      <p className="text-xs font-medium uppercase tracking-wide text-muted-foreground">
        Campaign status
      </p>
      {statuses.isPending ? <Skeleton className="h-10 w-full" /> : null}
      {statuses.isError ? (
        <p className="text-destructive">{problemMessage(statuses.error)}</p>
      ) : null}
      {statuses.isSuccess && rows.length === 0 ? (
        <p className="text-muted-foreground">No campaign history yet.</p>
      ) : null}
      {rows.length > 0 ? (
        <ul className="space-y-1.5" data-testid="candidate-statuses">
          {rows.map((row) => (
            <li key={row.id} className="flex flex-wrap items-center gap-2">
              <span>{campaignLabel(row.campaign)}</span>
              <StatusPill status={row.status} />
              <span className="text-xs text-muted-foreground">
                {attemptsSentence(row)}
              </span>
            </li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}
