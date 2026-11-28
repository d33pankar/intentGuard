"use client";

import {
  annotationTasksListOptions,
  type CaseItemIn,
} from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useId, useLayoutEffect, useState } from "react";
import { useAddCase } from "@/components/datasets/use-add-case";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Field, FieldDescription, FieldLabel } from "@/components/ui/field";
import {
  NativeSelect,
  NativeSelectOption,
} from "@/components/ui/native-select";
import { problemMessage } from "@/lib/api/errors";
import { openCaseTasks } from "@/lib/datasets/cases";
import { DATASETS_HREF, itemHref, taskHref } from "@/lib/datasets/routes";

/** How many open tasks the dialog reads to find the case tasks among them. */
export const OPEN_TASKS_READ = 200;

/**
 * "Add to a case task" (slice 4.9, `research.manage`): the case a windowed
 * decision decides, one customer and campaign in one window, goes into an
 * open case task the member chooses. Two people then label it blind
 * (ADR-0029): the annotate view shows the window's texts alone, never this
 * decision. The member who adds it has seen the decision, so the API never
 * lets them label it (409 `adder_not_blind`). The tasks list has no kind filter, so the dialog reads the open
 * tasks and offers the case tasks among them.
 */
export function AddCaseDialog({
  request,
  windowLabel,
}: {
  /** The case: the decision's customer, campaign and window. */
  request: CaseItemIn;
  /** The window in words ("October 2026"), as the decision names it. */
  windowLabel: string;
}) {
  const selectId = useId();
  const [open, setOpen] = useState(false);
  const [chosen, setChosen] = useState("");
  useLayoutEffect(() => () => setOpen(false), []);
  const tasks = useQuery({
    ...annotationTasksListOptions({
      query: { status: "open", limit: OPEN_TASKS_READ },
    }),
    enabled: open,
  });
  const offered = openCaseTasks(tasks.data?.data?.items ?? []);
  const addCase = useAddCase();
  const taskId = offered.some((t) => t.id === chosen)
    ? chosen
    : (offered[0]?.id ?? "");
  const added = addCase.added;
  // Named as chosen: the list read again after the add may page it out.
  const [addedTo, setAddedTo] = useState<string | null>(null);

  const onOpenChange = (next: boolean) => {
    if (!next && addCase.pending) {
      return;
    }
    if (next) {
      addCase.reset();
      setChosen("");
    }
    setOpen(next);
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogTrigger render={<Button variant="outline" size="sm" />}>
        Add to a case task
      </DialogTrigger>
      <DialogContent className="sm:max-w-lg" data-testid="add-case-dialog">
        <DialogHeader>
          <DialogTitle>Add to a case task</DialogTitle>
          <DialogDescription>
            The case is this customer in this campaign over {windowLabel}: every
            communication of the window, read in time order. Two people label it
            blind; they never see this decision, its scores or its labels. You
            have seen this decision, so you will not label this case; another
            person will.
          </DialogDescription>
        </DialogHeader>
        {added ? (
          <output className="block text-sm" data-testid="add-case-added">
            Added to{" "}
            <Link className="underline" href={taskHref(added.task_id)}>
              {addedTo ?? "the task"}
            </Link>
            : annotators read its cases in a seeded order.{" "}
            <Link
              className="underline"
              href={itemHref(added.task_id, added.id)}
            >
              Open the case
            </Link>
          </output>
        ) : (
          <form
            className="grid gap-4"
            noValidate
            onSubmit={(event) => {
              event.preventDefault();
              if (taskId) {
                setAddedTo(offered.find((t) => t.id === taskId)?.name ?? null);
                addCase.submit(taskId, request);
              }
            }}
          >
            {tasks.isPending ? (
              <p className="text-sm text-muted-foreground">
                Reading the open case tasks…
              </p>
            ) : null}
            {tasks.isError ? (
              <p className="text-sm text-destructive">
                The tasks could not be read ({problemMessage(tasks.error)}).
              </p>
            ) : null}
            {tasks.isSuccess && offered.length === 0 ? (
              <p
                className="text-sm text-muted-foreground"
                data-testid="add-case-no-task"
              >
                No case task is open. Create one under{" "}
                <Link className="underline" href={DATASETS_HREF}>
                  Datasets
                </Link>{" "}
                (New task, kind Cases), then add this case to it.
              </p>
            ) : null}
            {offered.length > 0 ? (
              <Field>
                <FieldLabel htmlFor={selectId}>Case task</FieldLabel>
                <NativeSelect
                  id={selectId}
                  className="w-full"
                  value={taskId}
                  onChange={(e) => setChosen(e.target.value)}
                  disabled={addCase.pending}
                >
                  {offered.map((t) => (
                    <NativeSelectOption key={t.id} value={t.id}>
                      {t.name} ({t.progress.total.toLocaleString("en")}{" "}
                      {t.progress.total === 1 ? "case" : "cases"})
                    </NativeSelectOption>
                  ))}
                </NativeSelect>
                <FieldDescription>
                  The open case tasks, newest first.
                </FieldDescription>
              </Field>
            ) : null}
            <output
              className="min-h-4 text-sm text-destructive"
              data-testid="add-case-refused"
            >
              {addCase.refusal}
            </output>
            <DialogFooter>
              <DialogClose
                render={
                  <Button
                    type="button"
                    variant="outline"
                    disabled={addCase.pending}
                  />
                }
              >
                Cancel
              </DialogClose>
              <Button type="submit" disabled={addCase.pending || !taskId}>
                {addCase.pending ? "Adding…" : "Add the case"}
              </Button>
            </DialogFooter>
          </form>
        )}
        {added ? (
          <DialogFooter>
            <DialogClose render={<Button type="button" variant="outline" />}>
              Done
            </DialogClose>
          </DialogFooter>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}
