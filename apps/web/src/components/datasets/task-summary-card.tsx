"use client";

import {
  type AnnotationTaskOut,
  campaignsListOptions,
} from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { channelName } from "@/lib/communications";
import { periodLabel } from "@/lib/datasets/periods";
import { type TaskSelection, taskSelection } from "@/lib/datasets/tasks";
import { campaignLabel, formatDate } from "@/lib/format";

function Term({ children }: { children: ReactNode }) {
  return <dt className="text-muted-foreground">{children}</dt>;
}

/** How a communication task's items were chosen: its selection, and what it matched and drew. */
function SelectionTerms({
  selection,
  campaignName,
  total,
}: {
  selection: TaskSelection;
  campaignName: string;
  total: number;
}) {
  return (
    <>
      <Term>Campaign</Term>
      <dd>{campaignName}</dd>
      <Term>Event time</Term>
      <dd>{periodLabel(selection.eventFrom, selection.eventTo)}</dd>
      <Term>Channel</Term>
      <dd>{selection.channel ? channelName(selection.channel) : "Any"}</dd>
      <Term>In no other task</Term>
      <dd>{selection.notInOtherTask ? "Yes" : "No"}</dd>
      <Term>Sample</Term>
      <dd data-testid="task-sample">
        {selection.chosen ?? total} drawn
        {selection.matched === null
          ? ""
          : ` of ${selection.matched.toLocaleString("en")} matching`}
        {selection.sampleSize === null
          ? ""
          : `; asked for ${selection.sampleSize.toLocaleString("en")}`}
        {selection.seed === null ? "" : `, seed ${selection.seed}`}
      </dd>
    </>
  );
}

/**
 * What a task is and how its items were chosen: the label rule, its kind,
 * the instructions annotators read, and for a communication task the
 * selection (campaign, period of
 * event time, channel, "in no other task", sample size and seed) with how
 * many communications it matched and drew.
 */
export function TaskSummaryCard({ task }: { task: AnnotationTaskOut }) {
  const cases = task.kind === "case";
  const selection = taskSelection(task.selection);
  const campaigns = useQuery({
    ...campaignsListOptions({ query: {} }),
    enabled: !cases && selection.campaignId !== null,
  });
  const campaign = (campaigns.data?.data ?? []).find(
    (c) => c.id === selection.campaignId,
  );
  return (
    <Card data-testid="task-summary">
      <CardHeader>
        <CardTitle>Task</CardTitle>
        <CardDescription>
          {cases
            ? "What annotators read: cases, added one at a time."
            : "What annotators read, and how its items were chosen."}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <dl className="grid grid-cols-[8rem_minmax(0,1fr)] gap-x-4 gap-y-1 text-sm">
          <Term>Label rule</Term>
          <dd className="font-mono text-xs leading-5">{task.label_rule}</dd>
          <Term>Items</Term>
          <dd data-testid="task-kind">
            {cases
              ? "Cases: one customer in one campaign over one window, each labelled once across its communications"
              : "Communications, each labelled on its own"}
          </dd>
          {cases ? null : (
            <SelectionTerms
              selection={selection}
              campaignName={
                selection.campaignId === null
                  ? "Any campaign"
                  : campaign
                    ? campaignLabel(campaign)
                    : selection.campaignId
              }
              total={task.progress.total}
            />
          )}
          {task.closed_at ? (
            <>
              <Term>Closed</Term>
              <dd>
                <time dateTime={task.closed_at}>
                  {formatDate(task.closed_at)}
                </time>
              </dd>
            </>
          ) : null}
        </dl>
        <div className="space-y-1">
          <h3 className="text-sm font-medium">Instructions</h3>
          {task.instructions ? (
            <p
              className="whitespace-pre-wrap text-sm"
              data-testid="task-instructions"
            >
              {task.instructions}
            </p>
          ) : (
            <p className="text-sm text-muted-foreground">None given.</p>
          )}
        </div>
      </CardContent>
    </Card>
  );
}
