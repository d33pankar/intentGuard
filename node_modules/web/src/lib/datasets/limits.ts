import { z } from "zod";

/*
 * The API's limits on annotation tasks, readings and versions
 * (`domain/annotation.py`, `datasets/schemas.py`), so a form says what is
 * wrong before it asks.
 */

export const TASK_NAME_MAX_CHARS = 120;
export const INSTRUCTIONS_MAX_CHARS = 4000;
export const TASK_MAX_ITEMS = 5000;
export const ANNOTATION_NOTE_MAX_CHARS = 1000;
export const VERSION_NOTE_MAX_CHARS = 2000;
export const SEED_MAX = 2 ** 31 - 1;
export const TASKS_PER_VERSION = 50;
export const DATASET_NAME_MAX_CHARS = 64;
/** Lowercase letters and digits joined by hyphens, as the API names datasets. */
export const DATASET_NAME_PATTERN = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;

export const DATASET_NAME_RULE =
  "Lowercase letters and digits, words joined by hyphens, at most 64 characters";

/** The channels a task's selection may narrow to. */
export const CHANNELS = ["call", "email", "chat", "form"] as const;

export const SEED_RULE = `A whole number from 0 to ${SEED_MAX.toLocaleString("en")}`;

/**
 * A seed as a form takes it: digits, at most `SEED_MAX`; left empty, 0. The
 * same seed draws the same sample and deals the same splits.
 */
export const seedSchema = z
  .string()
  .trim()
  .regex(/^\d*$/, SEED_RULE)
  .transform((seed) => (seed === "" ? 0 : Number(seed)))
  .refine((seed) => seed <= SEED_MAX, SEED_RULE);
