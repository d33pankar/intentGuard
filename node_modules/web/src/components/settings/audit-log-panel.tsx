"use client";

import {
  type AuditAction,
  type AuditEventOut,
  auditEventsListInfiniteOptions,
} from "@intentguard/api-client";
import { useInfiniteQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useId, useState } from "react";
import { ChangeSummary } from "@/components/audit/change-summary";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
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
import {
  AUDIT_ACTIONS,
  actorDetail,
  actorName,
  SUBJECT_TYPES,
  subjectHref,
  subjectTypeLabel,
} from "@/lib/audit";
import { formatDate } from "@/lib/format";

const PAGE_SIZE = 50;

function isAction(value: string): value is AuditAction {
  return (AUDIT_ACTIONS as readonly string[]).includes(value);
}

/** The kind of subject over its handle, which links to the subject's page when it has one. */
function Subject({ event }: { event: AuditEventOut }) {
  const href = subjectHref(event);
  const label = event.subject_label || "—";
  return (
    <span className="flex flex-col">
      <span className="text-xs text-muted-foreground">
        {subjectTypeLabel(event.subject_type)}
      </span>
      {href ? (
        <Link className="font-mono text-xs hover:underline" href={href}>
          {label}
        </Link>
      ) : (
        <span className="font-mono text-xs">{label}</span>
      )}
    </span>
  );
}

export function AuditLogPanel({ canView }: { canView: boolean }) {
  const [action, setAction] = useState<AuditAction | "">("");
  const [subjectType, setSubjectType] = useState("");
  const actionId = useId();
  const subjectTypeId = useId();
  // Reading the trail needs audit.view, so it is only requested for a member
  // the API would show it to.
  const events = useInfiniteQuery({
    ...auditEventsListInfiniteOptions({
      query: {
        action: action || null,
        subject_type: subjectType || null,
        limit: PAGE_SIZE,
      },
    }),
    // The generated helper spreads the page param into the request, so the
    // first page is an empty override and later pages carry the cursor.
    initialPageParam: { query: {} },
    getNextPageParam: (last) => last.data?.next_cursor ?? null,
    enabled: canView,
  });
  const rows = events.data?.pages.flatMap((p) => p.data?.items ?? []) ?? [];

  if (!canView) {
    return (
      <Card>
        <CardHeader>
          <CardTitle>Audit log</CardTitle>
          <CardDescription>
            Every change made in this organization.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <p className="text-sm text-muted-foreground">
            The audit log is open to owners and admins. Ask one of them if you
            need to know who changed something.
          </p>
        </CardContent>
      </Card>
    );
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Audit log</CardTitle>
        <CardDescription>
          Every change made in this organization, newest first. A change to a
          customer's name or address shows only that it changed.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-end">
          <div className="space-y-1.5">
            <label htmlFor={actionId} className="text-sm font-medium">
              Action
            </label>
            <NativeSelect
              id={actionId}
              value={action}
              onChange={(e) =>
                setAction(isAction(e.target.value) ? e.target.value : "")
              }
            >
              <NativeSelectOption value="">Any action</NativeSelectOption>
              {AUDIT_ACTIONS.map((a) => (
                <NativeSelectOption key={a} value={a}>
                  {a}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          </div>
          <div className="space-y-1.5">
            <label htmlFor={subjectTypeId} className="text-sm font-medium">
              Subject
            </label>
            <NativeSelect
              id={subjectTypeId}
              value={subjectType}
              onChange={(e) => setSubjectType(e.target.value)}
            >
              <NativeSelectOption value="">Any subject</NativeSelectOption>
              {SUBJECT_TYPES.map((s) => (
                <NativeSelectOption key={s.value} value={s.value}>
                  {s.label}
                </NativeSelectOption>
              ))}
            </NativeSelect>
          </div>
        </div>
        {events.isPending ? <Skeleton className="h-24 w-full" /> : null}
        {events.isError ? (
          <p className="text-sm text-destructive">
            {problemMessage(events.error)}
          </p>
        ) : null}
        {events.isSuccess && rows.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            {action || subjectType
              ? "No events match these filters."
              : "No events recorded yet."}
          </p>
        ) : null}
        {rows.length > 0 ? (
          <Table data-testid="audit-table">
            <TableHeader>
              <TableRow>
                <TableHead>Time</TableHead>
                <TableHead>Actor</TableHead>
                <TableHead>Action</TableHead>
                <TableHead>Subject</TableHead>
                <TableHead>Changes</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((e) => (
                <TableRow key={e.id}>
                  <TableCell className="text-muted-foreground">
                    <time dateTime={e.created_at}>
                      {formatDate(e.created_at)}
                    </time>
                  </TableCell>
                  <TableCell>
                    <span className="font-medium">{actorName(e)}</span>{" "}
                    <Badge variant="outline">{actorDetail(e)}</Badge>
                  </TableCell>
                  <TableCell className="font-mono text-xs">
                    {e.action}
                  </TableCell>
                  <TableCell>
                    <Subject event={e} />
                  </TableCell>
                  <TableCell className="min-w-56 whitespace-normal">
                    <ChangeSummary changes={e.changes} />
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        ) : null}
        {events.hasNextPage ? (
          <Button
            variant="outline"
            onClick={() => events.fetchNextPage()}
            disabled={events.isFetchingNextPage}
          >
            {events.isFetchingNextPage ? "Loading…" : "Load more"}
          </Button>
        ) : null}
      </CardContent>
    </Card>
  );
}
