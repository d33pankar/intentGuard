"use client";

import {
  customersAddIdentifierMutation,
  customersGetOptions,
  customersUpdateMutation,
} from "@intentguard/api-client";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";
import { SubjectHistory } from "@/components/audit/subject-history";
import { ContactHistory } from "@/components/contacts/contact-history";
import { MidLink } from "@/components/customers/mid-link";
import { PageHeader } from "@/components/layout/page-header";
import { CampaignStatus } from "@/components/status/campaign-status";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
import { Skeleton } from "@/components/ui/skeleton";
import { problemMessage } from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";
import { formatDate } from "@/lib/format";

const KINDS = ["phone", "email"] as const;

export function CustomerDetail({
  mid,
  canIngest,
  canViewAudit,
}: {
  mid: string;
  canIngest: boolean;
  canViewAudit: boolean;
}) {
  const queryClient = useQueryClient();
  const [notice, setNotice] = useState<string | null>(null);
  const [fullName, setFullName] = useState<string | null>(null);
  const [address, setAddress] = useState<string | null>(null);
  const [kind, setKind] = useState<(typeof KINDS)[number]>("phone");
  const [value, setValue] = useState("");
  const nameId = useId();
  const addressId = useId();
  const kindId = useId();
  const valueId = useId();
  const options = customersGetOptions({ path: { mid } });
  const customer = useQuery(options);
  const refresh = () =>
    queryClient.invalidateQueries({ queryKey: options.queryKey });
  const update = useMutation({
    ...customersUpdateMutation(),
    onSuccess: () => {
      setNotice("Saved.");
      refresh();
      invalidateAfter(queryClient, "customerUpdated");
    },
    onError: (error) => setNotice(problemMessage(error)),
  });
  const addIdentifier = useMutation({
    ...customersAddIdentifierMutation(),
    onSuccess: () => {
      setValue("");
      setNotice("Identifier added.");
      refresh();
      invalidateAfter(queryClient, "identifierAdded");
    },
    onError: (error) => setNotice(problemMessage(error)),
  });

  if (customer.isPending) {
    return <Skeleton className="h-32 w-full" />;
  }
  if (customer.isError || !customer.data?.data) {
    return (
      <p className="text-sm text-destructive">
        {problemMessage(customer.error, "Customer not found")}
      </p>
    );
  }
  const c = customer.data.data;
  const byKind = (k: string) => c.identifiers.filter((i) => i.kind === k);

  return (
    <div className="space-y-6">
      {c.merged_into_mid ? (
        <MergedBanner survivorMid={c.merged_into_mid} />
      ) : null}
      <PageHeader
        crumbs={[{ href: "/customers", label: "Customers" }]}
        title={
          <span data-testid="customer-title">
            {c.full_name || "Unnamed customer"}{" "}
            <span className="font-mono text-base text-muted-foreground">
              {c.mid}
            </span>
          </span>
        }
        description={`Created ${formatDate(c.created_at)}`}
      />
      {c.merged_mids.length > 0 ? <MergedMids mids={c.merged_mids} /> : null}
      <output className="block min-h-4 text-xs text-muted-foreground">
        {notice}
      </output>

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Identifiers</CardTitle>
            <CardDescription>
              Up to five per kind, kept in the order they were first seen.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            {KINDS.map((k) => (
              <div key={k}>
                <p className="mb-1 text-xs font-medium uppercase tracking-wide text-muted-foreground">
                  {k}
                </p>
                <ul
                  className="flex flex-wrap gap-1"
                  data-testid={`identifiers-${k}`}
                >
                  {byKind(k).length === 0 ? (
                    <li className="text-sm text-muted-foreground">—</li>
                  ) : (
                    byKind(k).map((i) => (
                      <li key={i.position}>
                        <Badge
                          variant="secondary"
                          className="font-mono text-[11px]"
                        >
                          {i.value}
                        </Badge>
                      </li>
                    ))
                  )}
                </ul>
              </div>
            ))}
            {canIngest ? (
              <form
                className="flex flex-col gap-2 border-t pt-4 sm:flex-row sm:items-end"
                onSubmit={(e) => {
                  e.preventDefault();
                  addIdentifier.mutate({
                    path: { mid },
                    body: { kind, value },
                  });
                }}
              >
                <div className="space-y-1.5">
                  <label htmlFor={kindId} className="text-sm font-medium">
                    Kind
                  </label>
                  <NativeSelect
                    id={kindId}
                    value={kind}
                    onChange={(e) =>
                      setKind(e.target.value as (typeof KINDS)[number])
                    }
                  >
                    {KINDS.map((k) => (
                      <NativeSelectOption key={k} value={k}>
                        {k}
                      </NativeSelectOption>
                    ))}
                  </NativeSelect>
                </div>
                <div className="flex-1 space-y-1.5">
                  <label htmlFor={valueId} className="text-sm font-medium">
                    Value
                  </label>
                  <Input
                    id={valueId}
                    required
                    value={value}
                    onChange={(e) => setValue(e.target.value)}
                  />
                </div>
                <Button type="submit" disabled={addIdentifier.isPending}>
                  Add identifier
                </Button>
              </form>
            ) : null}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Details</CardTitle>
            <CardDescription>
              Name and address are informational only.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <form
              className="space-y-4"
              onSubmit={(e) => {
                e.preventDefault();
                update.mutate({
                  path: { mid },
                  body: {
                    full_name: fullName ?? c.full_name,
                    address: address ?? c.address,
                  },
                });
              }}
            >
              <div className="space-y-1.5">
                <label htmlFor={nameId} className="text-sm font-medium">
                  Full name
                </label>
                <Input
                  id={nameId}
                  value={fullName ?? c.full_name}
                  onChange={(e) => setFullName(e.target.value)}
                  readOnly={!canIngest}
                />
              </div>
              <div className="space-y-1.5">
                <label htmlFor={addressId} className="text-sm font-medium">
                  Address
                </label>
                <Input
                  id={addressId}
                  value={address ?? c.address}
                  onChange={(e) => setAddress(e.target.value)}
                  readOnly={!canIngest}
                />
              </div>
              {canIngest ? (
                <Button type="submit" disabled={update.isPending}>
                  {update.isPending ? "Saving…" : "Save details"}
                </Button>
              ) : null}
            </form>
          </CardContent>
        </Card>
      </div>

      <CampaignStatus mid={c.mid} />

      <ContactHistory mid={c.mid} />

      {canViewAudit ? (
        <SubjectHistory subjectType="customer" subjectId={c.id} />
      ) : null}
    </div>
  );
}

/**
 * A merged customer (ADR-0017, ADR-0022): its rows stay where they are, but
 * its identity resolves to the survivor, whose page shows its history now.
 */
function MergedBanner({ survivorMid }: { survivorMid: string }) {
  return (
    <p
      className="rounded-md border border-brand-sky/40 bg-brand-mist px-4 py-3 text-sm text-brand-navy"
      data-testid="merged-notice"
    >
      Merged into <MidLink mid={survivorMid} />. This customer&apos;s history
      now shows under the survivor, and its phone numbers and emails resolve
      there.
    </p>
  );
}

/** A survivor's merged customers: its campaign status and contact history cover theirs. */
function MergedMids({ mids }: { mids: string[] }) {
  return (
    <p className="text-sm text-muted-foreground" data-testid="merged-mids">
      Also holds the history of{" "}
      {mids.map((mid, index) => (
        <span key={mid}>
          {index > 0 ? ", " : null}
          <MidLink mid={mid} />
        </span>
      ))}
      .
    </p>
  );
}
