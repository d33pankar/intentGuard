"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import {
  annotationTasksListOptions,
  datasetsListOptions,
} from "@intentguard/api-client";
import { useQuery } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { useLayoutEffect, useState } from "react";
import { useForm } from "react-hook-form";
import { useVersionCut } from "@/components/datasets/use-version-cut";
import { VersionFormFields } from "@/components/datasets/version-fields";
import {
  closedChoices,
  cutKey,
  datasetsFor,
  datasetTaskOf,
  NEW_DATASET,
  type TaskChoice,
  type VersionParsed,
  type VersionValues,
  versionBody,
  versionDefaults,
  versionSchema,
} from "@/components/datasets/version-form";
import { VersionPreview } from "@/components/datasets/version-preview";
import { VersionProblem } from "@/components/datasets/version-problem";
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
import { TASKS_PER_VERSION } from "@/lib/datasets/limits";
import { versionHref } from "@/lib/datasets/routes";

/** The choices the form offers: the organization's own datasets, and the closed tasks. */
function useVersionChoices(task: TaskChoice) {
  const datasets = useQuery(datasetsListOptions({ query: { limit: 200 } }));
  const closed = useQuery(
    annotationTasksListOptions({
      query: { status: "closed", limit: TASKS_PER_VERSION },
    }),
  );
  // The project's datasets are read from the repository and take no API write;
  // a task is cut into a dataset of its kind (slice 4.9).
  const own = datasetsFor(
    task,
    (datasets.data?.data?.items ?? []).filter((d) => !d.is_project),
  );
  return { own, choices: closedChoices(task, closed.data?.data?.items ?? []) };
}

/**
 * Cut a dataset version (ADR-0029) from closed annotation tasks, this one
 * checked, into one of the organization's datasets or a new one named
 * here (`useVersionCut`). The items are the tasks' labelled examples, and
 * optionally the organization's review examples of whole UTC days. The seed
 * deals new items to splits; a parent version's items keep theirs.
 *
 * The cut is previewed first (ADR-0031): a dry run shows the counts, what
 * would be left out and stranded, the leakage report, and the refusal the
 * cut would meet, writing nothing. "Create version" cuts only what the
 * preview showed: once the tasks, the period or the seed change, the
 * preview is stale and is run again.
 *
 * A refused cut keeps the dialog open and says why (`VersionProblem`); a cut
 * closes it and goes on to the version's page. Next keeps a page it left
 * hidden, state and all: an open dialog does not come back with it.
 */
export function VersionDialog({ task }: { task: TaskChoice }) {
  const router = useRouter();
  const [open, setOpen] = useState(false);
  useLayoutEffect(() => () => setOpen(false), []);
  const { own, choices } = useVersionChoices(task);
  const form = useForm<VersionValues, unknown, VersionParsed>({
    resolver: zodResolver(versionSchema),
    defaultValues: versionDefaults(task, own),
  });
  const version = useVersionCut({
    // A new dataset is of the task's kind; a case task's labels its cases by the task's rule.
    newDataset:
      datasetTaskOf(task) === "multichannel"
        ? { task: "multichannel", case_label_rule: task.label_rule }
        : { task: "intent" },
    onCut: (id) => {
      setOpen(false);
      router.push(versionHref(id));
    },
    onFieldErrors: (errors) => {
      for (const [name, message] of Object.entries(errors)) {
        form.setError(name as keyof VersionValues, { message });
      }
    },
    onDatasetCreated: (id) => {
      form.setValue("dataset", id);
      form.setValue("name", "");
    },
  });
  const { pending, previewed } = version;
  const watched = form.watch();
  // The preview holds while the form still names what it ran on.
  const fresh =
    previewed &&
    previewed.datasetId === watched.dataset &&
    previewed.key === cutKey(watched)
      ? previewed.result
      : null;
  const cuttable = fresh !== null && fresh.refusal === null;

  // A multichannel cut takes no review period (422): it is never sent.
  const multichannel = datasetTaskOf(task) === "multichannel";
  const requestOf = (values: VersionParsed) => ({
    dataset: values.dataset,
    name: values.name,
    body: versionBody(
      multichannel ? { ...values, reviews_from: "", reviews_to: "" } : values,
    ),
  });
  const runPreview = (values: VersionParsed) =>
    version.preview(requestOf(values), cutKey(values));

  const onOpenChange = (next: boolean) => {
    if (!next && pending) {
      return;
    }
    if (next) {
      form.reset(versionDefaults(task, own));
      version.reset();
    }
    setOpen(next);
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogTrigger render={<Button />}>Create dataset version</DialogTrigger>
      <DialogContent
        className="max-h-[90vh] overflow-y-auto sm:max-w-lg"
        data-testid="version-dialog"
      >
        <DialogHeader>
          <DialogTitle>Create dataset version</DialogTitle>
          <DialogDescription>
            A frozen selection of labelled examples, with its manifest, its
            checksums and a leakage report. An example enters only with training
            consent or a synthetic origin, and while its text is stored.
          </DialogDescription>
        </DialogHeader>
        <form
          onSubmit={form.handleSubmit((values) =>
            // Only a fresh preview that met no refusal cuts; else it runs again.
            cuttable ? version.cut(requestOf(values)) : runPreview(values),
          )}
          noValidate
          className="grid gap-4"
        >
          <VersionFormFields
            reviews={datasetTaskOf(task) === "intent"}
            form={form}
            own={own}
            choices={choices}
            current={task.id}
            disabled={pending}
          />
          {datasetTaskOf(task) === "multichannel" ? (
            <p
              className="text-sm text-muted-foreground"
              data-testid="version-multichannel-note"
            >
              A case task is cut into a multichannel dataset whose cases are
              labelled under {task.label_rule}: each case keeps its texts
              together in one split, and each text carries its own label where a
              communication task labelled it. It takes its cases from closed
              case tasks only, never a period of reviews. A new dataset here is
              created that way.
            </p>
          ) : null}
          {version.problem ? <VersionProblem error={version.problem} /> : null}
          {fresh ? <VersionPreview preview={fresh} /> : null}
          {previewed && !fresh ? (
            <p
              className="text-sm text-muted-foreground"
              data-testid="version-preview-stale"
            >
              The dataset, the tasks, the period or the seed changed since the
              preview: preview the cut again.
            </p>
          ) : null}
          {!previewed && !version.problem ? (
            <p className="text-sm text-muted-foreground">
              Preview the cut first: it shows what the version would hold and
              leave out, and writes no version.
            </p>
          ) : null}
          {watched.dataset === NEW_DATASET ? (
            <p
              className="text-sm text-muted-foreground"
              data-testid="version-new-dataset-note"
            >
              Previewing into a new dataset first creates the dataset, empty
              (the audit trail records it); it stays among your datasets if you
              cancel afterwards.
            </p>
          ) : null}
          {version.created ? (
            <output
              className="block text-sm"
              data-testid="version-dataset-created"
            >
              Created the dataset {version.created.name}, empty: the version is
              cut into it. Cancelling now leaves it, empty, among your datasets.
            </output>
          ) : null}
          <DialogFooter>
            <DialogClose
              render={
                <Button type="button" variant="outline" disabled={pending} />
              }
            >
              Cancel
            </DialogClose>
            {/* Enter submits with the form's first enabled submit button:
                the preview until a fresh one holds, then the cut. */}
            <Button
              type={cuttable ? "button" : "submit"}
              variant={cuttable ? "outline" : "default"}
              disabled={pending}
              onClick={cuttable ? form.handleSubmit(runPreview) : undefined}
            >
              {pending && !cuttable ? "Previewing…" : "Preview cut"}
            </Button>
            <Button
              type={cuttable ? "submit" : "button"}
              disabled={pending || !cuttable}
            >
              {pending && cuttable ? "Creating…" : "Create version"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
