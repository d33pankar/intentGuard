import type {
  ConflictCandidateOut,
  QueueItemOut,
} from "@intentguard/api-client";
import { formatDuration, titleCase } from "@/lib/format";

/**
 * The review vocabulary shared by the queue, a queue item's page, the
 * override dialog (ADR-0019) and an identity conflict's page (ADR-0022). The
 * API is the authority (`domain/reviews.py`, `domain/merge.py`); these mirror
 * its rules so a form can say what is missing before it asks.
 */

/** What a reviewer says about a decision: keep contacting the customer, or stop. */
export const VERDICT_VALUES = ["interested", "not_interested"] as const;

export type Verdict = (typeof VERDICT_VALUES)[number];

/** How each verdict reads next to its radio button. */
export const VERDICT_LABELS: Readonly<Record<Verdict, string>> = {
  interested: "Interested → continue",
  not_interested: "Not interested → stop",
};

export function isVerdict(value: unknown): value is Verdict {
  return (
    typeof value === "string" &&
    (VERDICT_VALUES as readonly string[]).includes(value)
  );
}

/** The reviewer's reading of the communication, kept as a labelled example. */
export const REVIEW_LABELS = ["INTERESTED", "UNCERTAIN", "DISENGAGED"] as const;

export type ReviewLabel = (typeof REVIEW_LABELS)[number];

export const REVIEW_LABEL_NAMES: Readonly<Record<ReviewLabel, string>> = {
  INTERESTED: "Interested",
  UNCERTAIN: "Uncertain",
  DISENGAGED: "Disengaged",
};

/** The label a verdict suggests; the reviewer may choose UNCERTAIN instead. */
export function labelForVerdict(verdict: Verdict): ReviewLabel {
  return verdict === "interested" ? "INTERESTED" : "DISENGAGED";
}

/** The fields of a decision that say what it decided. */
export interface DecisionOutcome {
  status: string;
  engine_resolution: string | null;
  to_stop: boolean | null;
}

/** The verdict a decided decision already carries; null while it waits for review. */
export function verdictOf(decision: DecisionOutcome): Verdict | null {
  if (decision.status !== "DECIDED" || decision.engine_resolution === null) {
    return null;
  }
  return decision.to_stop ? "not_interested" : "interested";
}

/**
 * The verdict an override starts from: the other one, since an override that
 * keeps the resolution changes nothing (409 `no_change`); none while the
 * decision waits for review.
 */
export function overrideVerdict(decision: DecisionOutcome): Verdict | null {
  const current = verdictOf(decision);
  if (current === null) {
    return null;
  }
  return current === "interested" ? "not_interested" : "interested";
}

/** A decide's optional note. */
export const NOTE_MAX_CHARS = 2000;
/** An override's required reason. */
export const REASON_MIN_CHARS = 10;
export const REASON_MAX_CHARS = 1000;
export const REASON_RULE = `Give a reason of ${REASON_MIN_CHARS} to ${REASON_MAX_CHARS.toLocaleString("en")} characters`;

/** Shown under every note and reason a reviewer writes. */
export const NOTE_WARNING =
  "Do not paste contact details; notes are kept for the life of the organization.";

const GUARD_NAMES: Readonly<Record<string, string>> = {
  opt_out: "opt-out",
  bare_reply: "bare reply",
};

/** A scoring guard as a queue row names it ("bare reply"); empty when none fired. */
export function guardName(guard: string): string {
  if (!guard) {
    return "";
  }
  return GUARD_NAMES[guard] ?? titleCase(guard).toLowerCase();
}

/** Where a queue item stands against the organization's review SLA. */
export type SlaStanding =
  | { state: "none" }
  | { state: "due"; text: string }
  | { state: "overdue"; text: string };

/**
 * Due in so long, or overdue; `none` when the organization has no SLA. The
 * API says whether the item was overdue when it was read; an item whose due
 * time has passed since then is overdue too.
 */
export function slaStanding(
  item: Pick<QueueItemOut, "due_at" | "overdue">,
  now: number,
): SlaStanding {
  const due = item.due_at ? Date.parse(item.due_at) : Number.NaN;
  if (Number.isNaN(due)) {
    return { state: "none" };
  }
  if (item.overdue || due <= now) {
    return { state: "overdue", text: "Overdue" };
  }
  return { state: "due", text: `Due in ${formatDuration(due - now)}` };
}

/** How long an item has waited since it entered the queue. */
export function waitingTime(enteredAt: string, now: number): string {
  const entered = Date.parse(enteredAt);
  return Number.isNaN(entered) ? "—" : formatDuration(now - entered);
}

/**
 * A queue item's page. The route names the decision; the communication
 * behind it rides along (an id, not a secret) so the page can show its
 * transcript.
 */
export function queueItemHref(
  decisionId: string,
  communicationId: string | null,
): string {
  const path = `/review/decisions/${encodeURIComponent(decisionId)}`;
  return communicationId
    ? `${path}?${new URLSearchParams({ communication: communicationId })}`
    : path;
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** An id from a search parameter: its first value when it is a UUID, else null. */
export function idFromSearchParam(
  value: string | string[] | undefined,
): string | null {
  const first = Array.isArray(value) ? value[0] : value;
  return first && UUID.test(first) ? first : null;
}

/** The review page's tabs; a link may open the conflicts tab (`?tab=conflicts`). */
export const QUEUE_TABS = ["decisions", "conflicts"] as const;

export type QueueTab = (typeof QUEUE_TABS)[number];

/** The tab a `tab` search parameter names; the decisions tab otherwise. */
export function queueTab(value: string | string[] | undefined): QueueTab {
  const first = Array.isArray(value) ? value[0] : value;
  return QUEUE_TABS.find((tab) => tab === first) ?? "decisions";
}

/** The review page, open on its identity conflicts tab. */
export const CONFLICTS_TAB_HREF = "/review?tab=conflicts";

/** An identity conflict's page. */
export function conflictHref(conflictId: string): string {
  return `/review/conflicts/${encodeURIComponent(conflictId)}`;
}

/** What a reviewer says about an identity conflict (ADR-0022). */
export const CONFLICT_VERDICTS = [
  "same_customer",
  "different_customers",
  "not_actionable",
] as const;

export type ConflictVerdict = (typeof CONFLICT_VERDICTS)[number];

/** How each conflict verdict reads, next to its radio button and once recorded. */
export const CONFLICT_VERDICT_LABELS: Readonly<
  Record<ConflictVerdict, string>
> = {
  same_customer: "Same customer",
  different_customers: "Different customers",
  not_actionable: "Not actionable",
};

export function isConflictVerdict(value: unknown): value is ConflictVerdict {
  return (
    typeof value === "string" &&
    (CONFLICT_VERDICTS as readonly string[]).includes(value)
  );
}

/** A recorded conflict verdict's label, else its words: the API may add verdicts first. */
export function conflictVerdictLabel(verdict: string): string {
  return isConflictVerdict(verdict)
    ? CONFLICT_VERDICT_LABELS[verdict]
    : titleCase(verdict);
}

/** A conflict verdict's note becomes the conflict's resolution, which holds 500 characters. */
export const RESOLUTION_MAX_CHARS = 500;
/** A merge's optional note. */
export const MERGE_NOTE_MAX_CHARS = 1000;

const CONFLICT_SOURCES: Readonly<Record<string, string>> = {
  communication: "a call upload",
  contact_attempt: "a contact attempt import",
  customer_form: "the customers page",
};

/** Where a conflict was first seen, as a sentence ends: "a call upload". */
export function conflictSourceLabel(source: string): string {
  return CONFLICT_SOURCES[source] ?? titleCase(source).toLowerCase();
}

/**
 * A value of a conflict's submission as text. The API keeps what was
 * submitted as it came (`phone`, `email`, `full_name`, `address`): a string,
 * or nothing.
 */
export function submittedText(
  submitted: Readonly<Record<string, unknown>>,
  key: string,
): string {
  const value = submitted[key];
  return typeof value === "string" ? value.trim() : "";
}

/** A candidate of a conflict, as the merge rules read it. */
export type MergeCandidate = Pick<
  ConflictCandidateOut,
  "mid" | "merged_into_mid"
>;

/**
 * Where another candidate stands against a conflict resolved as the same
 * customer: merged into the survivor already, merged into someone else
 * (`into`), held back because the survivor was itself merged since into
 * `into` (the API would refuse: merges stay one hop deep), or still to merge.
 */
export type MergeStanding =
  | { state: "merged" }
  | { state: "elsewhere"; into: string }
  | { state: "blocked"; into: string }
  | { state: "pending" };

export function mergeStanding(
  candidate: MergeCandidate,
  survivor: MergeCandidate,
): MergeStanding {
  if (candidate.merged_into_mid === survivor.mid) {
    return { state: "merged" };
  }
  if (candidate.merged_into_mid !== null) {
    return { state: "elsewhere", into: candidate.merged_into_mid };
  }
  if (survivor.merged_into_mid !== null) {
    return { state: "blocked", into: survivor.merged_into_mid };
  }
  return { state: "pending" };
}
