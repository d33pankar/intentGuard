import type {
  AnnotationTaskOut,
  DatasetOut,
  DatasetVersionIn,
} from "@intentguard/api-client";
import type { DefaultValues, UseFormReturn } from "react-hook-form";
import { z } from "zod";
import {
  DATASET_NAME_MAX_CHARS,
  DATASET_NAME_PATTERN,
  DATASET_NAME_RULE,
  seedSchema,
  TASKS_PER_VERSION,
  VERSION_NOTE_MAX_CHARS,
} from "@/lib/datasets/limits";
import { dayAfter, dayStart } from "@/lib/datasets/periods";

/*
 * The "Create dataset version" form (ADR-0029): which dataset, which closed
 * tasks, an optional period of review examples, a seed and a note.
 */

/** The dataset select's choice for a dataset named in the form. */
export const NEW_DATASET = "new";

export const versionSchema = z
  .object({
    dataset: z.string().min(1, "Choose a dataset"),
    name: z.string().trim(),
    task_ids: z
      .array(z.string())
      .max(TASKS_PER_VERSION, `At most ${TASKS_PER_VERSION} tasks`),
    reviews_from: z.string(),
    reviews_to: z.string(),
    seed: seedSchema,
    note: z
      .string()
      .trim()
      .max(
        VERSION_NOTE_MAX_CHARS,
        `A note is at most ${VERSION_NOTE_MAX_CHARS.toLocaleString("en")} characters`,
      ),
  })
  .refine((v) => v.dataset !== NEW_DATASET || v.name !== "", {
    path: ["name"],
    message: "Name the new dataset",
  })
  .refine(
    (v) =>
      v.dataset !== NEW_DATASET ||
      v.name === "" ||
      (v.name.length <= DATASET_NAME_MAX_CHARS &&
        DATASET_NAME_PATTERN.test(v.name)),
    { path: ["name"], message: DATASET_NAME_RULE },
  )
  .refine(
    (v) =>
      v.task_ids.length > 0 || v.reviews_from !== "" || v.reviews_to !== "",
    {
      path: ["task_ids"],
      message: "Choose a closed task, or a period of review examples",
    },
  )
  .refine(
    (v) => !v.reviews_from || !v.reviews_to || v.reviews_from <= v.reviews_to,
    {
      path: ["reviews_to"],
      message: "The period ends on or after the day it starts",
    },
  );

export type VersionValues = z.input<typeof versionSchema>;
export type VersionParsed = z.output<typeof versionSchema>;
export type VersionForm = UseFormReturn<VersionValues, unknown, VersionParsed>;

/** The fields the API may name in a 422. */
export const VERSION_FIELDS = [
  "name",
  "task_ids",
  "reviews_from",
  "reviews_to",
  "seed",
  "note",
] as const;

export type VersionField = (typeof VERSION_FIELDS)[number];

export type TaskChoice = Pick<
  AnnotationTaskOut,
  "id" | "name" | "status" | "kind" | "label_rule"
>;

/**
 * The dataset task a task's items are cut into (slice 4.9): communications
 * into an `intent` dataset, cases into a `multichannel` one.
 */
export function datasetTaskOf(task: Pick<TaskChoice, "kind">): DatasetTask {
  return task.kind === "case" ? "multichannel" : "intent";
}

export type DatasetTask = "intent" | "multichannel";

/**
 * The organization's datasets a task can be cut into: of its kind, and for
 * a case task those whose case label rule is the task's label rule (the
 * API refuses any other, ADR-0029's addendum).
 */
export function datasetsFor(
  task: Pick<TaskChoice, "kind" | "label_rule">,
  own: readonly DatasetOut[],
): DatasetOut[] {
  const kind = datasetTaskOf(task);
  return own.filter(
    (d) =>
      d.task === kind &&
      (kind === "intent" || d.case_label_rule === task.label_rule),
  );
}

/**
 * The task the dialog opened from first, then the other closed tasks of its
 * kind, each once: a version is cut from one kind of task.
 */
export function closedChoices(
  task: TaskChoice,
  closed: readonly TaskChoice[],
): TaskChoice[] {
  const seen = new Set<string>();
  return [task, ...closed].filter((choice) => {
    if (
      choice.status !== "closed" ||
      choice.kind !== task.kind ||
      seen.has(choice.id)
    ) {
      return false;
    }
    seen.add(choice.id);
    return true;
  });
}

/** This task checked, the organization's first dataset or a new one, seed 0. */
export function versionDefaults(
  task: TaskChoice,
  own: readonly DatasetOut[],
): DefaultValues<VersionValues> {
  return {
    dataset: own[0]?.id ?? NEW_DATASET,
    name: "",
    task_ids: task.status === "closed" ? [task.id] : [],
    reviews_from: "",
    reviews_to: "",
    seed: "0",
    note: "",
  };
}

/** The request body: the review period in whole UTC days, sent as `[from, to)`. */
export function versionBody(values: VersionParsed): DatasetVersionIn {
  return {
    task_ids: values.task_ids,
    reviews_from: dayStart(values.reviews_from),
    reviews_to: dayAfter(values.reviews_to),
    seed: values.seed,
    note: values.note,
  };
}

function seedKey(seed: unknown): string {
  if (typeof seed === "number") {
    return String(seed);
  }
  const trimmed = typeof seed === "string" ? seed.trim() : "";
  return /^\d*$/.test(trimmed) ? String(Number(trimmed || "0")) : trimmed;
}

/**
 * What decides a cut's outcome, as one string: the tasks (in any order),
 * the period and the seed. A preview holds for the form while its key is
 * the form's; the note and the dataset's name change nothing it showed.
 */
export function cutKey(
  values: Partial<
    Pick<VersionValues, "task_ids" | "reviews_from" | "reviews_to">
  > & { seed?: unknown },
): string {
  return JSON.stringify([
    [...(values.task_ids ?? [])].sort(),
    values.reviews_from ?? "",
    values.reviews_to ?? "",
    seedKey(values.seed),
  ]);
}
