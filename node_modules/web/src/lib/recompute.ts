import type { DecisionOut, RecomputeProblemOut } from "@intentguard/api-client";
import { problemCode, problemMessage } from "@/lib/api/errors";
import { WINDOW_DEFAULT } from "@/lib/windows";

/*
 * Recompute (slice 4.8, ADR-0035): a decision's window decided again with
 * the campaign's current policy and the stored scores, scoring nothing
 * (`decisions_recompute`, `catalog.manage`). The API is the authority; these
 * mirror its rules so the history offers it only where it can go through.
 */

/** Said before a recompute, in the confirmation. */
export const RECOMPUTE_NOTES = [
  "It decides this version's window again with the campaign's current policy version.",
  "It reads the scores already stored and scores nothing again: no model runs.",
  "A new engine version is written only when the result differs; this one stays in the history.",
] as const;

/** The fields of a version the offer reads. */
export type RecomputeSubject = Pick<
  DecisionOut,
  "id" | "window_id" | "source" | "status" | "supersedes_id" | "created_at"
> & { inputs: readonly Pick<DecisionOut["inputs"][number], "review_reason">[] };

/**
 * Whether a person's verdict holds the window, as far as the version shows
 * it (`decisions.selectors.verdict_holder`): a human version, or an engine
 * review of evidence that contests a verdict (`verdict_contested`). Only new
 * evidence or another verdict replaces a verdict.
 */
export function verdictHolds(decision: RecomputeSubject): boolean {
  if (decision.source !== "engine") {
    return true;
  }
  return (
    decision.status === "REQUIRES_REVIEW" &&
    decision.inputs.some((input) => input.review_reason === "verdict_contested")
  );
}

/**
 * Whether the version is its window's current one among those listed: no
 * listed version of the same window supersedes it or came after it. The
 * list covers the pair's merge group, newest first.
 */
export function currentInWindow(
  decision: RecomputeSubject,
  listed: readonly RecomputeSubject[],
): boolean {
  const created = Date.parse(decision.created_at);
  return !listed.some(
    (other) =>
      other.id !== decision.id &&
      other.window_id === decision.window_id &&
      (other.supersedes_id === decision.id ||
        Date.parse(other.created_at) > created),
  );
}

/** What the history knows of the pair beside its versions. */
export interface RecomputeContext {
  /**
   * Whether the campaign decides by windows: its window policy when the
   * page read it, else whether any listed version is windowed.
   */
  windowedCampaign: boolean;
  /** The windows of the pair that wait for more channels (their ids). */
  waitingWindows: readonly string[];
}

/**
 * Whether the history offers Recompute on a version: its window's current
 * one, no verdict holding it, not a per-communication version left from
 * before the campaign decided by windows (409 `legacy_decision`), and no
 * window of its series waiting (409 `window_waiting`): a month by its id, the
 * rolling series by its one id.
 */
export function recomputeOffered(
  decision: RecomputeSubject,
  listed: readonly RecomputeSubject[],
  context: RecomputeContext = { windowedCampaign: false, waitingWindows: [] },
): boolean {
  if (context.windowedCampaign && decision.window_id === WINDOW_DEFAULT) {
    return false;
  }
  if (context.waitingWindows.includes(decision.window_id)) {
    return false;
  }
  return currentInWindow(decision, listed) && !verdictHolds(decision);
}

/** A refusal the endpoint declares (`RecomputeRefusedOut`, its 409s). */
export type RecomputeRefusalCode = RecomputeProblemOut["code"];

/**
 * What each refusal means, in words: one for every code the endpoint
 * declares, so a code the client gains fails the build until it is worded.
 */
const REFUSALS: Readonly<Record<RecomputeRefusalCode, string>> = {
  no_change:
    "Nothing changed: the campaign's current policy and the stored scores give what this version already says, so no version was written.",
  decision_superseded:
    "This is no longer its window's current version: new evidence or a verdict decided the window since the page was read. The history is read again; recompute the current version if it still needs it.",
  human_verdict_current:
    "A person's verdict holds this window (a review or an override, or a review of new evidence that disagrees with one): only new evidence or another verdict replaces it.",
  model_inactive:
    "The campaign's current policy names a model that is no longer active, so nothing can be decided with it: give the campaign a policy version with an active model first.",
  legacy_decision:
    "This version was decided per communication, before the campaign decided by windows: it is kept as it was and never recomputed. The campaign's windows have versions of their own.",
  window_waiting:
    "Its window waits for another channel: it decides at its cutoff, or when the next channel arrives, with the campaign's current policy. Nothing needs recomputing meanwhile.",
};

/** A refusal that leaves nothing stale: the version already says what a recompute gives. */
export function isNoChange(error: unknown): boolean {
  return problemCode(error) === "no_change";
}

/** A refused recompute in words: the 409's meaning, else the API's message. */
export function recomputeRefusal(error: unknown): string {
  const code = problemCode(error);
  return code && isRefusalCode(code) ? REFUSALS[code] : problemMessage(error);
}

function isRefusalCode(code: string): code is RecomputeRefusalCode {
  return Object.hasOwn(REFUSALS, code);
}
