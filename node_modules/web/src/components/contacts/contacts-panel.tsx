"use client";

import {
  campaignsListOptions,
  contactAttemptsListInfiniteOptions,
} from "@intentguard/api-client";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useId, useState } from "react";
import { AttemptsTable } from "@/components/contacts/attempts-table";
import { ExportMenu } from "@/components/exports/export-menu";
import { Button, buttonVariants } from "@/components/ui/button";
import {
  Card,
  CardAction,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
import { Skeleton } from "@/components/ui/skeleton";
import { problemMessage } from "@/lib/api/errors";
import {
  CONTACT_CHANNELS,
  CONTACT_OUTCOMES,
  channelLabel,
  outcomeLabel,
} from "@/lib/contacts";
import { campaignLabel } from "@/lib/format";

const PAGE_SIZE = 50;
/** The longest MID the API takes as a filter; a longer one is refused, not unmatched. */
const MID_MAX_CHARS = 32;

/** What the list is narrowed to; an empty value is no filter. */
interface AttemptFilter {
  outcome: string;
  channel: string;
  campaignId: string;
  customer: string;
}

const NO_FILTER: AttemptFilter = {
  outcome: "",
  channel: "",
  campaignId: "",
  customer: "",
};

/**
 * What the attempt export holds (ADR-0023). It takes a campaign only, so
 * when the list is narrowed further the caption says the file is not.
 */
function exportCaption(filter: AttemptFilter): string {
  const scope = filter.campaignId ? "the selected campaign" : "every campaign";
  const file = `Every attempt of ${scope}, in the import format, with customers by MID and no phone, email or name.`;
  const narrowed = [filter.outcome, filter.channel, filter.customer].some(
    (value) => value !== "",
  );
  return narrowed
    ? `${file} The outcome, channel and customer filters do not apply.`
    : file;
}

/**
 * Every contact attempt recorded for the organization, newest first. Any
 * member may read the list; `communications.ingest` holders also get the
 * way to import a file of attempts, and `data.export` holders a download of
 * a campaign's attempts that imports again unchanged.
 */
export function ContactsPanel({
  canIngest,
  canExport,
}: {
  canIngest: boolean;
  canExport: boolean;
}) {
  const [filter, setFilter] = useState<AttemptFilter>(NO_FILTER);
  const list = useInfiniteQuery({
    ...contactAttemptsListInfiniteOptions({
      query: {
        outcome: filter.outcome || null,
        channel: filter.channel || null,
        campaign_id: filter.campaignId || null,
        customer: filter.customer || null,
        limit: PAGE_SIZE,
      },
    }),
    // The generated helper spreads the page param into the request, so the
    // first page is an empty override and later pages carry the cursor.
    initialPageParam: { query: {} },
    getNextPageParam: (last) => last.data?.next_cursor ?? null,
  });
  const rows = list.data?.pages.flatMap((p) => p.data?.items ?? []) ?? [];
  const filtered = Object.values(filter).some((value) => value !== "");

  return (
    <Card>
      <CardHeader>
        <CardTitle>Contact attempts</CardTitle>
        <CardDescription>
          Newest first. Only a connected attempt counts as contact; every other
          outcome is a failed attempt.
        </CardDescription>
        {canIngest ? (
          <CardAction>
            <Link className={buttonVariants()} href="/contacts/import">
              Import attempts
            </Link>
          </CardAction>
        ) : null}
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-end">
          <AttemptFilters
            filter={filter}
            onChange={(change) => setFilter((f) => ({ ...f, ...change }))}
          />
          {canExport ? (
            <ExportMenu
              kind="contact-attempts"
              filters={{ campaign_id: filter.campaignId || null }}
              caption={exportCaption(filter)}
            />
          ) : null}
        </div>
        {list.isPending ? <Skeleton className="h-24 w-full" /> : null}
        {list.isError ? (
          <p className="text-sm text-destructive">
            {problemMessage(list.error)}
          </p>
        ) : null}
        {list.isSuccess && rows.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            {filtered
              ? "No contact attempts match these filters."
              : "No contact attempts yet."}
          </p>
        ) : null}
        {rows.length > 0 ? <AttemptsTable attempts={rows} /> : null}
        {list.hasNextPage ? (
          <Button
            variant="outline"
            onClick={() => list.fetchNextPage()}
            disabled={list.isFetchingNextPage}
          >
            {list.isFetchingNextPage ? "Loading…" : "Load more"}
          </Button>
        ) : null}
      </CardContent>
    </Card>
  );
}

/**
 * The outcome, channel and campaign narrow the list at once; a customer's
 * MID, typed in full, when the form is submitted. A MID covers the
 * customer's merge group, and one nobody holds matches nothing. Campaigns
 * are named with their product: every product starts with one called
 * "Default".
 */
function AttemptFilters({
  filter,
  onChange,
}: {
  filter: AttemptFilter;
  onChange: (change: Partial<AttemptFilter>) => void;
}) {
  const [mid, setMid] = useState(filter.customer);
  const campaigns = useQuery(campaignsListOptions({ query: {} }));
  const ids = {
    outcome: useId(),
    channel: useId(),
    campaign: useId(),
    customer: useId(),
  };
  return (
    <div className="flex flex-col gap-3 sm:flex-1 sm:flex-row sm:flex-wrap sm:items-end">
      <div className="space-y-1.5">
        <Label htmlFor={ids.outcome}>Outcome</Label>
        <NativeSelect
          id={ids.outcome}
          value={filter.outcome}
          onChange={(e) => onChange({ outcome: e.target.value })}
        >
          <NativeSelectOption value="">Any outcome</NativeSelectOption>
          {CONTACT_OUTCOMES.map((o) => (
            <NativeSelectOption key={o} value={o}>
              {outcomeLabel(o)}
            </NativeSelectOption>
          ))}
        </NativeSelect>
      </div>
      <div className="space-y-1.5">
        <Label htmlFor={ids.channel}>Channel</Label>
        <NativeSelect
          id={ids.channel}
          value={filter.channel}
          onChange={(e) => onChange({ channel: e.target.value })}
        >
          <NativeSelectOption value="">Any channel</NativeSelectOption>
          {CONTACT_CHANNELS.map((c) => (
            <NativeSelectOption key={c} value={c}>
              {channelLabel(c)}
            </NativeSelectOption>
          ))}
        </NativeSelect>
      </div>
      <div className="space-y-1.5">
        <Label htmlFor={ids.campaign}>Campaign</Label>
        <NativeSelect
          id={ids.campaign}
          value={filter.campaignId}
          onChange={(e) => onChange({ campaignId: e.target.value })}
        >
          <NativeSelectOption value="">All campaigns</NativeSelectOption>
          {(campaigns.data?.data ?? []).map((c) => (
            <NativeSelectOption key={c.id} value={c.id}>
              {campaignLabel(c)}
            </NativeSelectOption>
          ))}
        </NativeSelect>
      </div>
      <form
        className="flex flex-1 items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          onChange({ customer: mid.trim() });
        }}
      >
        <div className="flex-1 space-y-1.5">
          <Label htmlFor={ids.customer}>Customer MID</Label>
          <Input
            id={ids.customer}
            placeholder="MID-000001"
            maxLength={MID_MAX_CHARS}
            value={mid}
            onChange={(e) => setMid(e.target.value)}
          />
        </div>
        <Button type="submit" variant="outline">
          Filter
        </Button>
      </form>
    </div>
  );
}
