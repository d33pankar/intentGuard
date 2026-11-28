import type { CustomerStatusOut } from "@intentguard/api-client";
import { titleCase } from "@/lib/format";

/**
 * Customer-campaign status as the screens show it (ADR-0021). The API is the
 * authority (`domain/status.py`, the `customer_campaign_status` view); these
 * mirror its vocabulary and say how each status is drawn, so a filter can
 * offer the values and a pill can keep the decision colours for the three
 * statuses a decision gives.
 */

/**
 * What a customer-campaign pair's history comes to, in the API's order of
 * precedence: the three its current decision gives, then a communication
 * still owed a decision, then a connected attempt, then failed tries alone.
 */
export const PAIR_STATUSES = [
  "needs_review",
  "interested",
  "not_interested",
  "awaiting_decision",
  "contacted",
  "not_contacted",
] as const;

export type PairStatus = (typeof PAIR_STATUSES)[number];

const STATUS_LABELS: Readonly<Record<PairStatus, string>> = {
  needs_review: "Needs review",
  interested: "Interested",
  not_interested: "Not interested",
  awaiting_decision: "Awaiting decision",
  contacted: "Contacted",
  not_contacted: "Not contacted",
};

/**
 * How a status pill is drawn. The three statuses a current decision gives
 * take the decision pill's tones (`continue`, `stop`, `review`), the only
 * place the emerald, red and amber decision colours appear. The three that
 * no decision gives are neutral: a decision owed on a communication, a
 * customer reached, a customer only tried.
 */
export type StatusTone =
  | "continue"
  | "stop"
  | "review"
  | "owed"
  | "reached"
  | "tried";

const STATUS_TONES: Readonly<Record<PairStatus, StatusTone>> = {
  needs_review: "review",
  interested: "continue",
  not_interested: "stop",
  awaiting_decision: "owed",
  contacted: "reached",
  not_contacted: "tried",
};

function isPairStatus(value: string): value is PairStatus {
  return Object.hasOwn(STATUS_LABELS, value);
}

/** A status's label, else its words: the API may add statuses first. */
export function statusLabel(status: string): string {
  return isPairStatus(status) ? STATUS_LABELS[status] : titleCase(status);
}

/** A status's pill tone; one the screens do not know yet is drawn neutral. */
export function statusTone(status: string): StatusTone {
  return isPairStatus(status) ? STATUS_TONES[status] : "tried";
}

/** A pair's attempts as the status tables read them, successful / failed: "1 / 3". */
export function attemptsRatio(
  row: Pick<CustomerStatusOut, "attempts_successful" | "attempts_failed">,
): string {
  return `${row.attempts_successful.toLocaleString("en")} / ${row.attempts_failed.toLocaleString("en")}`;
}

/**
 * A pair's attempts in words, and how many reached the customer: "4
 * attempts, 1 connected"; "No attempts" for a pair known only from its
 * communications.
 */
export function attemptsSentence(
  row: Pick<CustomerStatusOut, "attempts_total" | "attempts_successful">,
): string {
  const total = row.attempts_total;
  if (total === 0) {
    return "No attempts";
  }
  const noun = total === 1 ? "attempt" : "attempts";
  return `${total.toLocaleString("en")} ${noun}, ${row.attempts_successful.toLocaleString("en")} connected`;
}

/**
 * What the pair's current decision says: its resolution once decided, else
 * "Needs review", as the decision pill reads a version that waits. Only for
 * a pair that has a decision; `Not contacted` is the view's reading of a
 * history, never a decision.
 */
export function currentDecisionLabel(
  row: Pick<CustomerStatusOut, "decision_status" | "engine_resolution">,
): string {
  if (row.decision_status !== "DECIDED" || row.engine_resolution === null) {
    return STATUS_LABELS.needs_review;
  }
  return row.engine_resolution;
}
