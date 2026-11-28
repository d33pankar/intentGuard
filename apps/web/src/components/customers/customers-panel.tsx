"use client";

import {
  customersListInfiniteOptions,
  identityConflictsListOptions,
} from "@intentguard/api-client";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useId, useState } from "react";
import { CustomerResolveForm } from "@/components/customers/customer-resolve-form";
import { Badge } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { problemMessage } from "@/lib/api/errors";
import { formatDate } from "@/lib/format";
import { CONFLICTS_TAB_HREF, conflictHref, submittedText } from "@/lib/reviews";

const PAGE_SIZE = 50;

export function CustomersPanel({ canIngest }: { canIngest: boolean }) {
  const [search, setSearch] = useState("");
  const [q, setQ] = useState("");
  const searchId = useId();
  const customers = useInfiniteQuery({
    ...customersListInfiniteOptions({
      query: { q: q || null, limit: PAGE_SIZE },
    }),
    // The generated helper spreads the page param into the request, so the
    // first page is an empty override and later pages carry the cursor.
    initialPageParam: { query: {} },
    getNextPageParam: (last) => last.data?.next_cursor ?? null,
  });
  const conflicts = useQuery({
    ...identityConflictsListOptions({ query: { status: "open" } }),
    enabled: canIngest,
  });
  const rows = customers.data?.pages.flatMap((p) => p.data?.items ?? []) ?? [];
  const openConflicts = conflicts.data?.data ?? [];

  return (
    <div className="space-y-6">
      {canIngest ? (
        <Card>
          <CardHeader>
            <CardTitle>Add a customer</CardTitle>
            <CardDescription>
              The MID is assigned by the system; identifiers decide identity.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <CustomerResolveForm />
          </CardContent>
        </Card>
      ) : null}

      {openConflicts.length > 0 ? (
        <Card className="border-destructive/40" data-testid="conflicts-card">
          <CardHeader>
            <CardTitle>
              <Link className="hover:underline" href={CONFLICTS_TAB_HREF}>
                Identity conflicts
              </Link>
            </CardTitle>
            <CardDescription>
              Submissions where the phone and the email pointed at different
              customers. Nothing was recorded; a reviewer decides each on the
              review queue.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <ul className="divide-y text-sm" data-testid="conflicts-list">
              {openConflicts.map((c) => (
                <li
                  key={c.id}
                  className="flex flex-wrap items-center gap-2 py-2"
                >
                  <span className="font-mono text-xs">
                    {submittedText(c.submitted, "phone")}{" "}
                    {submittedText(c.submitted, "email")}
                  </span>
                  <span className="text-muted-foreground">→</span>
                  {c.candidate_mids.map((mid) => (
                    <Link
                      key={mid}
                      className="underline"
                      href={`/customers/${mid}`}
                    >
                      {mid}
                    </Link>
                  ))}
                  <span className="ml-auto text-xs text-muted-foreground">
                    {formatDate(c.created_at)}
                  </span>
                  <Link
                    className={buttonVariants({
                      variant: "outline",
                      size: "sm",
                    })}
                    href={conflictHref(c.id)}
                  >
                    Open
                  </Link>
                </li>
              ))}
            </ul>
          </CardContent>
        </Card>
      ) : null}

      <Card>
        <CardHeader>
          <CardTitle>Customers</CardTitle>
          <CardDescription>
            Search by MID, name, phone digits or email.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-4">
          <form
            className="flex gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              setQ(search.trim());
            }}
          >
            <label htmlFor={searchId} className="sr-only">
              Search customers
            </label>
            <Input
              id={searchId}
              placeholder="MID-000001, Asha, 98765, a@example.com"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
            <Button type="submit" variant="outline">
              Search
            </Button>
          </form>
          {customers.isPending ? <Skeleton className="h-24 w-full" /> : null}
          {customers.isError ? (
            <p className="text-sm text-destructive">
              {problemMessage(customers.error)}
            </p>
          ) : null}
          {customers.isSuccess && rows.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              {q ? "No customers match." : "No customers yet."}
            </p>
          ) : null}
          {rows.length > 0 ? (
            <Table data-testid="customers-table">
              <TableHeader>
                <TableRow>
                  <TableHead>MID</TableHead>
                  <TableHead>Name</TableHead>
                  <TableHead>Identifiers</TableHead>
                  <TableHead>Created</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((c) => (
                  <TableRow key={c.id}>
                    <TableCell className="font-mono text-xs">
                      <Link
                        className="hover:underline"
                        href={`/customers/${c.mid}`}
                      >
                        {c.mid}
                      </Link>
                    </TableCell>
                    <TableCell className="font-medium">
                      {c.full_name || "—"}
                    </TableCell>
                    <TableCell>
                      <span className="flex flex-wrap gap-1">
                        {c.identifiers.map((i) => (
                          <Badge
                            key={`${i.kind}-${i.position}`}
                            variant="secondary"
                            className="font-mono text-[11px]"
                          >
                            {i.value}
                          </Badge>
                        ))}
                      </span>
                    </TableCell>
                    <TableCell className="text-muted-foreground">
                      {formatDate(c.created_at)}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          ) : null}
          {customers.hasNextPage ? (
            <Button
              variant="outline"
              onClick={() => customers.fetchNextPage()}
              disabled={customers.isFetchingNextPage}
            >
              {customers.isFetchingNextPage ? "Loading…" : "Load more"}
            </Button>
          ) : null}
        </CardContent>
      </Card>
    </div>
  );
}
