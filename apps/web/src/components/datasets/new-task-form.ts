import type { AnnotationTaskIn } from "@intentguard/api-client";
import type { DefaultValues, UseFormReturn } from "react-hook-form";
import { z } from "zod";
import {
  CHANNELS,
  INSTRUCTIONS_MAX_CHARS,
  seedSchema,
  TASK_MAX_ITEMS,
  TASK_NAME_MAX_CHARS,
} from "@/lib/datasets/limits";
import { dayAfter, dayStart } from "@/lib/datasets/periods";
import { CASE_LABEL_RULE, TASK_KINDS } from "@/lib/datasets/vocabulary";

/*
 * The "New task" form (ADR-0029): a name, the instructions annotators read,
 * the kind of its items and, for communications, the selection that draws
 * them. A case task (slice 4.9) is created empty and takes its cases one at
 * a time, so it has no selection; it labels under the case rule, the one a
 * multichannel dataset cuts by default.
 */

const SAMPLE_RULE = `A whole number from 1 to ${TASK_MAX_ITEMS.toLocaleString("en")}`;

export const taskSchema = z
  .object({
    name: z
      .string()
      .trim()
      .min(1, "Name the task")
      .max(TASK_NAME_MAX_CHARS, `At most ${TASK_NAME_MAX_CHARS} characters`),
    instructions: z
      .string()
      .trim()
      .max(
        INSTRUCTIONS_MAX_CHARS,
        `At most ${INSTRUCTIONS_MAX_CHARS.toLocaleString("en")} characters`,
      ),
    campaign_id: z.string(),
    event_from: z.string(),
    event_to: z.string(),
    channel: z.union([z.literal(""), z.enum(CHANNELS)]),
    not_in_other_task: z.boolean(),
    kind: z.enum(TASK_KINDS),
    // Read only for a communication task: a case task has no selection.
    sample_size: z.string().trim(),
    seed: z.string(),
  })
  .superRefine((v, ctx) => {
    // Read only for a communication task: a case task has no selection.
    if (v.kind !== "communication") {
      return;
    }
    const seed = seedSchema.safeParse(v.seed);
    if (!seed.success) {
      ctx.addIssue({
        code: "custom",
        path: ["seed"],
        message: seed.error.issues[0]?.message ?? "Not a seed",
      });
    }
    const size = Number(v.sample_size);
    if (!/^\d+$/.test(v.sample_size) || size < 1 || size > TASK_MAX_ITEMS) {
      ctx.addIssue({
        code: "custom",
        path: ["sample_size"],
        message: SAMPLE_RULE,
      });
    }
    if (v.event_from && v.event_to && v.event_from > v.event_to) {
      ctx.addIssue({
        code: "custom",
        path: ["event_to"],
        message: "The period ends on or after the day it starts",
      });
    }
  });

export type TaskValues = z.input<typeof taskSchema>;
export type TaskParsed = z.output<typeof taskSchema>;
export type TaskForm = UseFormReturn<TaskValues, unknown, TaskParsed>;

/** The fields the API may name in a 422; the selection's come as `selection.<name>`. */
export const TASK_FIELDS = [
  "name",
  "instructions",
  "campaign_id",
  "event_from",
  "event_to",
  "channel",
  "sample_size",
  "seed",
] as const;

export const TASK_DEFAULTS: DefaultValues<TaskValues> = {
  name: "",
  instructions: "",
  kind: "communication",
  campaign_id: "",
  event_from: "",
  event_to: "",
  channel: "",
  // Each communication read in one task only, unless asked otherwise.
  not_in_other_task: true,
  sample_size: "100",
  seed: "0",
};

/**
 * The request body: what is not narrowed is left out, the period in whole
 * UTC days. A case task sends no selection and labels under the case rule;
 * the API orders its cases itself.
 */
export function taskBody(values: TaskParsed): AnnotationTaskIn {
  if (values.kind === "case") {
    return {
      name: values.name,
      instructions: values.instructions,
      kind: "case",
      label_rule: CASE_LABEL_RULE,
    };
  }
  return {
    name: values.name,
    instructions: values.instructions,
    kind: "communication",
    selection: {
      campaign_id: values.campaign_id || null,
      event_from: dayStart(values.event_from),
      event_to: dayAfter(values.event_to),
      channel: values.channel || null,
      not_in_other_task: values.not_in_other_task,
      sample_size: Number(values.sample_size),
      seed: seedSchema.parse(values.seed),
    },
  };
}
