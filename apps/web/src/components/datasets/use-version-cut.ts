"use client";

import {
  type DatasetIn,
  type DatasetVersionIn,
  type DatasetVersionPreviewOut,
  datasetsCreateMutation,
  datasetVersionsCreateMutation,
  datasetVersionsPreviewMutation,
} from "@intentguard/api-client";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import {
  NEW_DATASET,
  VERSION_FIELDS,
  type VersionField,
} from "@/components/datasets/version-form";
import { fieldMessages, problemCode, problemMessage } from "@/lib/api/errors";
import { invalidateAfter } from "@/lib/api/invalidate";

/** The refusals the dialog explains in full (`VersionProblem`), never field by field. */
const EXPLAINED = new Set([
  "dataset_leakage",
  "dataset_empty",
  "dataset_too_large",
  "dataset_split_empty",
  "dataset_stranded",
]);

/** The one refusal that leaves a preview standing: the cut was only asked too fast. */
const RATE_LIMITED = "rate_limited";

export type FieldErrors = Partial<Record<VersionField, string>>;

/** The form's fields a refused cut names, or null: then the problem is said whole. */
function namedFields(error: unknown): FieldErrors | null {
  if (EXPLAINED.has(problemCode(error) ?? "")) {
    return null;
  }
  const fields = fieldMessages(error);
  const named = VERSION_FIELDS.filter((name) => fields[name]);
  return named.length > 0
    ? Object.fromEntries(named.map((name) => [name, fields[name]]))
    : null;
}

export interface CutRequest {
  dataset: string;
  name: string;
  body: DatasetVersionIn;
}

/** What a dry run showed, for the dataset and the choices (`cutKey`) it ran on. */
export interface Previewed {
  datasetId: string;
  key: string;
  result: DatasetVersionPreviewOut;
}

export interface VersionCut {
  /** Cut a version into `dataset`, creating it first when it is `NEW_DATASET`. */
  cut: (request: CutRequest) => Promise<void>;
  /**
   * Show what the cut would do (`dataset_versions_preview`), creating a new
   * dataset first, as the cut would: a dry run needs the dataset it would
   * cut into. `key` names the choices it ran on.
   */
  preview: (request: CutRequest, key: string) => Promise<void>;
  /** The last dry run's result, or null before one, or after a cut was refused. */
  previewed: Previewed | null;
  /** The dataset this dialog created, empty, for a preview or a cut: it stays if cancelled. */
  created: { id: string; name: string } | null;
  pending: boolean;
  /** Why the API refused, when no field says it. */
  problem: unknown;
  reset: () => void;
}

/**
 * Cutting a version (ADR-0029): a dry run first shows what the cut would
 * do (ADR-0031), then the version is cut. A new dataset is created before
 * either. Once created, the dataset is the form's choice
 * (`onDatasetCreated`), so trying again after a refused cut never names it
 * twice; the dialog says it was created, since it stays if the dialog is
 * cancelled. What each write leaves stale is marked; a dry run writes no
 * version and is not audited, so it marks nothing; a cut goes on
 * (`onCut`), and a refused cut drops the preview, which no longer holds.
 */
export function useVersionCut({
  newDataset = { task: "intent" },
  onCut,
  onFieldErrors,
  onDatasetCreated,
}: {
  /** What a new dataset is: its task and, for `multichannel`, its case label rule (slice 4.9). */
  newDataset?: Pick<DatasetIn, "task" | "case_label_rule">;
  onCut: (versionId: string) => void;
  onFieldErrors: (errors: FieldErrors) => void;
  onDatasetCreated: (datasetId: string) => void;
}): VersionCut {
  const queryClient = useQueryClient();
  const [problem, setProblem] = useState<unknown>(null);
  const createDataset = useMutation({ ...datasetsCreateMutation() });
  const cutVersion = useMutation({ ...datasetVersionsCreateMutation() });
  const previewVersion = useMutation({ ...datasetVersionsPreviewMutation() });
  const [previewed, setPreviewed] = useState<Previewed | null>(null);
  const [created, setCreated] = useState<{ id: string; name: string } | null>(
    null,
  );

  /** A refused request: on its fields when it names the form's, else said whole. */
  const refused = (error: unknown) => {
    const named = namedFields(error);
    if (named) {
      onFieldErrors(named);
    } else {
      setProblem(error);
    }
  };

  /** The dataset's id: the chosen one, or the one just created; null when refused. */
  const datasetFor = async (dataset: string, name: string) => {
    if (dataset !== NEW_DATASET) {
      return dataset;
    }
    try {
      const created = await createDataset.mutateAsync({
        body: { name, ...newDataset },
      });
      const id = created.data?.id ?? null;
      if (id) {
        void invalidateAfter(queryClient, "datasetCreated");
        setCreated({ id, name });
        onDatasetCreated(id);
      }
      return id;
    } catch (error) {
      const message =
        problemCode(error) === "dataset_name_taken"
          ? problemMessage(error)
          : fieldMessages(error).name;
      if (message) {
        onFieldErrors({ name: message });
      } else {
        setProblem(error);
      }
      return null;
    }
  };

  const cut: VersionCut["cut"] = async ({ dataset, name, body }) => {
    setProblem(null);
    const datasetId = await datasetFor(dataset, name);
    if (!datasetId) {
      return;
    }
    try {
      const version = await cutVersion.mutateAsync({
        path: { dataset_id: datasetId },
        body,
      });
      void invalidateAfter(queryClient, "datasetVersionCreated");
      const id = version.data?.id;
      if (id) {
        onCut(id);
      }
    } catch (error) {
      // What the preview showed no longer holds once the cut was refused (the
      // organization's test set or its tasks moved since): it is run again.
      // Only a refusal to go so fast leaves it standing.
      if (problemCode(error) !== RATE_LIMITED) {
        setPreviewed(null);
      }
      refused(error);
    }
  };

  const preview: VersionCut["preview"] = async (
    { dataset, name, body },
    key,
  ) => {
    setProblem(null);
    setPreviewed(null);
    const datasetId = await datasetFor(dataset, name);
    if (!datasetId) {
      return;
    }
    try {
      const shown = await previewVersion.mutateAsync({
        path: { dataset_id: datasetId },
        body,
      });
      if (shown.data) {
        setPreviewed({ datasetId, key, result: shown.data });
      }
    } catch (error) {
      refused(error);
    }
  };

  return {
    cut,
    preview,
    previewed,
    created,
    pending:
      createDataset.isPending ||
      cutVersion.isPending ||
      previewVersion.isPending,
    problem,
    reset: () => {
      setProblem(null);
      setPreviewed(null);
      setCreated(null);
      createDataset.reset();
      cutVersion.reset();
      previewVersion.reset();
    },
  };
}
