import type { TaskProgressOut } from "@intentguard/api-client";
import { labelOf } from "@/lib/format";
import {
  REVIEW_LABEL_NAMES,
  REVIEW_LABELS,
  type ReviewLabel,
} from "@/lib/reviews";

/*
 * Annotation's vocabulary as the screens name it (ADR-0029). The API is the
 * authority (`domain/annotation.py`); these mirror its values, and a value
 * the API adds first reads in words until it is named here.
 */

/** The labels an annotator gives, in the order the keys 1 to 3 pick them. */
export const ANNOTATION_LABELS = REVIEW_LABELS;

export type AnnotationLabel = ReviewLabel;

export const ANNOTATION_LABEL_NAMES = REVIEW_LABEL_NAMES;

/** A recorded label in words; one the API added first, as it is. */
export function annotationLabelName(label: string): string {
  return labelOf(ANNOTATION_LABEL_NAMES, label, (raw) => raw);
}

/** The frozen benchmark's eight scenarios (`datasets/README.md`), in its order. */
export const SCENARIOS = [
  "clear_interest",
  "explicit_rejection",
  "polite_deflection",
  "not_now",
  "contradictory",
  "varied_style",
  "opt_out",
  "thin_reply",
] as const;

const SCENARIO_NAMES: Readonly<Record<(typeof SCENARIOS)[number], string>> = {
  clear_interest: "Clear interest",
  explicit_rejection: "Explicit rejection",
  polite_deflection: "Polite deflection",
  not_now: "Not now",
  contradictory: "Contradictory",
  varied_style: "Varied style",
  opt_out: "Opt-out",
  thin_reply: "Thin reply",
};

/**
 * A case's scenarios (`domain.cases.CASE_SCENARIOS`, `wts-multichannel`'s
 * eight), in its order: what a case annotation's scenario may be (slice 4.9).
 */
export const CASE_SCENARIOS = [
  "all_warm",
  "one_commits",
  "all_closed",
  "polite_then_refusal",
  "opt_out_one_channel",
  "all_vague",
  "commit_and_refuse",
  "thin_mixed",
] as const;

const CASE_SCENARIO_NAMES: Readonly<
  Record<(typeof CASE_SCENARIOS)[number], string>
> = {
  all_warm: "All warm",
  one_commits: "One commits",
  all_closed: "All closed",
  polite_then_refusal: "Polite, then a refusal",
  opt_out_one_channel: "Opt-out on one channel",
  all_vague: "All vague",
  commit_and_refuse: "Commits and refuses",
  thin_mixed: "Thin and mixed",
};

/** The scenarios a reading of an item of `kind` may name. */
export function scenariosFor(kind: string): readonly string[] {
  return kind === "case" ? CASE_SCENARIOS : SCENARIOS;
}

/** How a communication is written, as the benchmark tells styles apart. */
export const STYLES = [
  "plain",
  "terse",
  "verbose",
  "indirect",
  "hinglish_roman",
  "hinglish_devanagari",
] as const;

const STYLE_NAMES: Readonly<Record<(typeof STYLES)[number], string>> = {
  plain: "Plain",
  terse: "Terse",
  verbose: "Verbose",
  indirect: "Indirect",
  hinglish_roman: "Hinglish, Latin script",
  hinglish_devanagari: "Hinglish, Devanagari",
};

/** Shown for a scenario or a style a reading leaves blank. */
export const NOT_SET = "Not set";

export function scenarioName(value: string): string {
  if (!value) {
    return NOT_SET;
  }
  return Object.hasOwn(CASE_SCENARIO_NAMES, value)
    ? labelOf(CASE_SCENARIO_NAMES, value)
    : labelOf(SCENARIO_NAMES, value);
}

export function styleName(value: string): string {
  return value ? labelOf(STYLE_NAMES, value) : NOT_SET;
}

/** Where an item stands, in the API's order (`domain.annotation.ItemState`). */
export const ITEM_STATES = [
  "open",
  "agreed",
  "disputed",
  "adjudicated",
  "unavailable",
] as const satisfies readonly (keyof TaskProgressOut)[];

const ITEM_STATE_LABELS: Readonly<
  Record<(typeof ITEM_STATES)[number], string>
> = {
  open: "Open",
  agreed: "Agreed",
  disputed: "Disputed",
  adjudicated: "Adjudicated",
  unavailable: "Unavailable",
};

export function itemStateLabel(state: string): string {
  return labelOf(ITEM_STATE_LABELS, state);
}

/** A task is open while people annotate it, and closed once it can be cut. */
export const TASK_STATUSES = ["open", "closed"] as const;

const TASK_STATUS_LABELS: Readonly<
  Record<(typeof TASK_STATUSES)[number], string>
> = {
  open: "Open",
  closed: "Closed",
};

export function taskStatusLabel(status: string): string {
  return labelOf(TASK_STATUS_LABELS, status);
}

/**
 * What a task's items are (ADR-0029, slice 4.9): communications drawn by a
 * selection, or cases (one customer and campaign in one window) added one at
 * a time. A task holds one kind.
 */
export const TASK_KINDS = ["communication", "case"] as const;

export type TaskKind = (typeof TASK_KINDS)[number];

const TASK_KIND_LABELS: Readonly<Record<TaskKind, string>> = {
  communication: "Communications",
  case: "Cases",
};

export function taskKindLabel(kind: string): string {
  return labelOf(TASK_KIND_LABELS, kind);
}

export function isTaskKind(value: string): value is TaskKind {
  return TASK_KINDS.some((kind) => kind === value);
}

/** The rule a text is labelled by on its own (the benchmark's contract). */
export const TEXT_LABEL_RULE = "wts-label-rule-1";

/**
 * The rule a case is labelled by (`domain.cases.CASE_LABEL_RULE`): a case
 * task labels under it, and a multichannel dataset cuts case tasks of its
 * `case_label_rule`, by default this one.
 */
export const CASE_LABEL_RULE = "wts-case-rule-1";

/**
 * The case label contract (`wts-case-rule-1`), in plain words and in its
 * order: the first rule that applies decides. It mirrors how the engine
 * fuses a window (ADR-0035).
 */
export const CASE_RULES = [
  "An opt-out anywhere (the customer asks not to be called, emailed or contacted) makes the case Disengaged, whatever the other texts say.",
  "Otherwise, a commitment beside a closed door (one text Interested, another Disengaged) makes it Uncertain.",
  "Otherwise, a commitment to a concrete next step anywhere makes it Interested.",
  "Otherwise, a closed door anywhere (a plain refusal) makes it Disengaged.",
  "Otherwise, it is Uncertain: vague, deferred, thin or bare replies.",
] as const;
