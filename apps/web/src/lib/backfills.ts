import type {
  BackfillEstimateOut,
  BackfillOut,
  BackfillRangeIn,
} from "@intentguard/api-client";
import { z } from "zod";
import { fieldMessages, problemCode, problemMessage } from "@/lib/api/errors";
import { dayAfter, dayStart } from "@/lib/datasets/periods";
import { labelOf, percentOf } from "@/lib/format";
import { llmFailureText } from "@/lib/llm";
import { formatBytes } from "@/lib/models";

/*
 * Scoring a past period as shadow rows, as the screens say it (ADR-0036,
 * slice 4.11): a backfill has a model version score a campaign's earlier
 * communications and writes shadow assessments only: nothing it says
 * decides. The API is the authority (`communications/services/backfills.py`);
 * these mirror its bounds and word its codes.
 */

/** At most this many communications in one backfill (`BACKFILL_LIMIT_MAX`). */
export const BACKFILL_LIMIT_MAX = 10_000;

/** The limit the form opens on: small, since every request counts against a daily cap. */
export const BACKFILL_LIMIT_DEFAULT = 100;

/**
 * How often a running backfill is read: no stream, a plain read until it
 * ends. A jobs backfill moves every few seconds; a provider batch is moved
 * by a poll of the server's own every five minutes and ends within a day or
 * two, so it is read at a long interval: a page of rows shares the member's
 * read budget with every other poll.
 */
export const BACKFILL_POLL_MS = 4000;
export const BACKFILL_BATCH_POLL_MS = 30_000;

/** The interval at which this backfill is read while it has not settled. */
export function backfillPollMs(backfill: Pick<BackfillOut, "mode">): number {
  return backfill.mode === "provider_batch"
    ? BACKFILL_BATCH_POLL_MS
    : BACKFILL_POLL_MS;
}

export const BACKFILL_MODES = ["jobs", "provider_batch"] as const;

export type BackfillMode = (typeof BACKFILL_MODES)[number];

const MODE_LABELS: Readonly<Record<BackfillMode, string>> = {
  jobs: "One job per call",
  provider_batch: "The provider's batch interface",
};

/** A mode as the form and the list name it. */
export function backfillModeLabel(mode: string): string {
  return labelOf(MODE_LABELS, mode);
}

const MODE_PHRASES: Readonly<Record<BackfillMode, string>> = {
  jobs: "with one job per call",
  provider_batch: "through the provider's batch interface",
};

/** A mode as a sentence says how the calls are scored. */
export function backfillModePhrase(mode: string): string {
  return labelOf(MODE_PHRASES, mode, backfillModeLabel);
}

const MODE_NOTES: Readonly<Record<BackfillMode, string>> = {
  jobs: "A job for each call, run after everything live; an LLM model makes one request for each, as the credential's daily cap allows.",
  provider_batch:
    "One batch the provider answers within a day, read every five minutes. Anthropic and Google only, and the range must fit one batch.",
};

export function backfillModeNote(mode: BackfillMode): string {
  return MODE_NOTES[mode];
}

const DAY = /^\d{4}-\d{2}-\d{2}$/;

function validDay(day: string): boolean {
  return DAY.test(day) && dayStart(day) !== null;
}

/** The form's fields: a campaign, whole UTC days, a limit, a mode and a prompt style. */
export const backfillSchema = z
  .object({
    campaign_id: z.string().min(1, "Choose a campaign"),
    from: z.string().refine(validDay, "Give the first day of the period"),
    to: z.string().refine(validDay, "Give the last day of the period"),
    limit: z.coerce
      .number({ message: "The limit is a whole number of calls" })
      .int("The limit is a whole number of calls")
      .min(1, `1 to ${BACKFILL_LIMIT_MAX.toLocaleString("en")} calls`)
      .max(
        BACKFILL_LIMIT_MAX,
        `1 to ${BACKFILL_LIMIT_MAX.toLocaleString("en")} calls`,
      ),
    mode: z.enum(BACKFILL_MODES),
    // Blank: the model's own default style.
    prompt_style: z.string(),
  })
  .refine((values) => values.from <= values.to, {
    path: ["to"],
    message: "The period ends before it starts",
  });

export type BackfillValues = z.input<typeof backfillSchema>;
export type BackfillParsed = z.output<typeof backfillSchema>;

export type BackfillField =
  | "campaign_id"
  | "from"
  | "to"
  | "limit"
  | "mode"
  | "prompt_style";

/**
 * What the API is asked: whole UTC days as `[range_from, range_to)`, the last
 * day included, as the comparison reads a period.
 */
export function rangeOf(values: BackfillParsed): BackfillRangeIn {
  return {
    campaign_id: values.campaign_id,
    range_from: dayStart(values.from) ?? "",
    range_to: dayAfter(values.to) ?? "",
    limit: values.limit,
    mode: values.mode,
    prompt_style: values.prompt_style,
  };
}

/** Whether two requests ask for the same backfill: an estimate holds only for the one it was made for. */
export function sameRange(a: BackfillRangeIn, b: BackfillRangeIn): boolean {
  return (
    a.campaign_id === b.campaign_id &&
    a.range_from === b.range_from &&
    a.range_to === b.range_to &&
    a.limit === b.limit &&
    (a.mode ?? "jobs") === (b.mode ?? "jobs") &&
    (a.prompt_style ?? "") === (b.prompt_style ?? "")
  );
}

/**
 * Whether the provider's batch interface may be chosen, as an estimate says
 * it: the model's provider has one, and the range fits one batch of it. (An
 * estimate in `jobs` mode cannot say the second, and says true.)
 */
export function batchOffered(
  estimate: Pick<BackfillEstimateOut, "batch_supported" | "fits_one_batch">,
): boolean {
  return estimate.batch_supported && estimate.fits_one_batch;
}

/** The mode a form may keep once an estimate has answered: batch only where it is offered. */
export function modeAfterEstimate(
  mode: BackfillMode,
  estimate: Pick<BackfillEstimateOut, "batch_supported" | "fits_one_batch">,
): BackfillMode {
  return mode === "provider_batch" && !batchOffered(estimate) ? "jobs" : mode;
}

/** Why an estimate cannot be started, in words; null when nothing in it stands in the way. */
export function startBlocker(
  estimate: Pick<
    BackfillEstimateOut,
    "count" | "requests" | "cap_remaining" | "consent_granted"
  >,
): string | null {
  if (estimate.count === 0) {
    return "Nothing to score in this range: every scored call in it already has this model's shadow row, was decided by this model, or has no text left, and a call not scored yet is not counted.";
  }
  if (estimate.consent_granted === false) {
    return "No owner's consent stands for this model's host: an owner grants it under Settings, LLM providers, and then this can start.";
  }
  if (
    estimate.cap_remaining !== null &&
    estimate.cap_remaining < estimate.requests
  ) {
    return "The credential has fewer requests left today than this range needs: narrow the range or lower the limit, or wait for midnight UTC.";
  }
  return null;
}

/** The characters an estimate would send, said as measured or as sampled. */
export function charactersText(
  estimate: Pick<BackfillEstimateOut, "characters" | "characters_sampled">,
): string {
  const characters = `${estimate.characters.toLocaleString("en")} characters`;
  return estimate.characters_sampled
    ? `About ${characters}, measured on a sample of the calls and scaled to all of them`
    : characters;
}

/** A provider batch's size, as an estimate. */
export function requestBytesText(bytes: number): string {
  return `about ${formatBytes(bytes)}`;
}

/** The cap an estimate leaves, in words ("not applicable" for a local model). */
export function capText(
  estimate: Pick<BackfillEstimateOut, "cap_remaining" | "requests">,
): string {
  if (estimate.cap_remaining === null) {
    return "No cap: this model scores here, and no provider is called.";
  }
  const left = `${estimate.cap_remaining.toLocaleString("en")} requests left today (UTC)`;
  return estimate.cap_remaining < estimate.requests
    ? `${left}: fewer than this range needs.`
    : `${left}.`;
}

// ---- progress -------------------------------------------------------------------------

const STATUS_LABELS: Readonly<Record<string, string>> = {
  running: "Running",
  completed: "Completed",
  cancelled: "Cancelled",
  failed: "Failed",
};

type Settling = Pick<BackfillOut, "status" | "mode" | "completed_at">;

/**
 * Whether anything about the backfill can still change. A running one can;
 * so can a cancelled provider batch that has not settled (`completed_at`
 * null), which is stored only once the provider ends the batch and the
 * results of the requests it had processed are in. Any other status is over,
 * whatever `completed_at` says: a terminal status or a settled time each
 * stops the following.
 */
export function isUnsettled(backfill: Settling): boolean {
  if (backfill.status === "running") {
    return backfill.completed_at === null;
  }
  return (
    backfill.status === "cancelled" &&
    backfill.mode === "provider_batch" &&
    backfill.completed_at === null
  );
}

/** Whether it can still be cancelled: only a running one (409 `backfill_not_running` otherwise). */
export function isCancellable(backfill: Pick<BackfillOut, "status">): boolean {
  return backfill.status === "running";
}

/** A backfill's status; a cancelled provider batch still ending says so. */
export function backfillStatusLabel(backfill: Settling): string {
  if (backfill.status === "cancelled" && isUnsettled(backfill)) {
    return "Cancelling";
  }
  return labelOf(STATUS_LABELS, backfill.status);
}

/** The communications that settled (scored, or failed), of the total. */
export function settledCount(
  backfill: Pick<BackfillOut, "done" | "failed">,
): number {
  return backfill.done + backfill.failed;
}

/** The settled share, as a whole percentage. */
export function settledPercent(
  backfill: Pick<BackfillOut, "done" | "failed" | "total">,
): number {
  return percentOf(settledCount(backfill), backfill.total);
}

/** "2 of 3 scored, 1 failed" for the numbers a progress bar sits over. */
export function progressText(
  backfill: Pick<BackfillOut, "done" | "failed" | "total">,
): string {
  const done = `${backfill.done.toLocaleString("en")} of ${backfill.total.toLocaleString("en")} scored`;
  return backfill.failed > 0
    ? `${done}, ${backfill.failed.toLocaleString("en")} failed`
    : done;
}

/** What a backfill is doing, or how it ended, in a sentence. */
export function phaseText(
  backfill: Pick<
    BackfillOut,
    "status" | "mode" | "submitted" | "completed_at" | "error_code"
  >,
): string {
  const batch = backfill.mode === "provider_batch";
  if (backfill.status === "running") {
    if (!batch) {
      return "Scoring: a job for each call runs after everything live, so a large range takes a while.";
    }
    return backfill.submitted
      ? "Waiting for the provider's batch: it answers within a day, and is read every five minutes."
      : "Preparing the provider's batch.";
  }
  if (backfill.status === "cancelled") {
    return isUnsettled(backfill)
      ? "Cancelling: the provider is asked to stop its batch, and the answers to requests it had already processed are stored when it ends."
      : "Cancelled: what had been scored stays, and what had not been sent was not.";
  }
  if (backfill.status === "failed") {
    return "Failed: the shadow rows already written stay.";
  }
  return backfill.error_code
    ? "Completed, some calls could not be scored."
    : "Completed: the shadow rows are in the comparison.";
}

/**
 * Why a backfill's first call failed: the fixed code the API keeps, never a
 * provider's words (an LLM call's own code, a provider batch's, or a
 * generic one). Empty when nothing failed.
 */
const ERROR_TEXT: Readonly<Record<string, string>> = {
  provider_batch_failed: "The provider failed the batch.",
  provider_batch_expired:
    "The provider let the batch expire before it was answered.",
  provider_batch_timeout:
    "The batch was not answered within 48 hours, so it was cancelled and given up.",
  provider_batch_submit_unknown:
    "Sending the batch to the provider did not finish, so whether the provider received it is unknown. It is never sent twice: an operator checks the provider's batches before you start again.",
  provider_batch_item_errored:
    "The provider answered a request of the batch with an error.",
  provider_batch_item_canceled:
    "A request of the batch was cancelled at the provider.",
  provider_batch_item_expired:
    "A request of the batch expired at the provider before it was answered.",
  provider_batch_item_missing:
    "The provider's results left a request of the batch unanswered.",
  model_disabled:
    "An operator disabled this model: what was left was not scored.",
  not_visible:
    "The model is no longer one your organization may read: what was left was not scored.",
  not_scored: "A communication had no assessment to shadow.",
  shadow_failed: "A communication could not be scored.",
  shadow_abandoned: "A scoring job gave up after its retries.",
  worker_stopped:
    "The worker submitting the provider's batch stopped, and the job was given up: start the backfill again.",
};

export function backfillErrorText(code: string): string {
  if (!code) {
    return "";
  }
  if (Object.hasOwn(ERROR_TEXT, code)) {
    return ERROR_TEXT[code];
  }
  return llmFailureText(code) ?? `A call failed (${code}).`;
}

// ---- refusals -------------------------------------------------------------------------

export const BACKFILL_CHANGED =
  "The calls in this range changed since the estimate you saw: estimate again to see the new count before starting.";

/**
 * Why estimating or starting a backfill was refused, with what to do next:
 * every code the API documents, and anything else in the API's own words.
 */
export function backfillRefusal(error: unknown): string {
  switch (problemCode(error)) {
    case "backfill_changed":
      return BACKFILL_CHANGED;
    case "backfill_empty":
      return "There is nothing to score in this range: widen the period, choose another campaign, or raise the limit.";
    case "backfill_too_large_for_batch":
      return "This range is too large for one provider batch: narrow it, or score it one request per call.";
    case "backfill_mode_unsupported":
      return "This model cannot be scored through a provider's batch interface (only an Anthropic or a Google model can): score it one request per call.";
    case "consent_missing":
      return "No owner has consented to sending text to this model's host. An owner grants consent under Settings, LLM providers; then start again.";
    case "credential_revoked":
      return "This model's credential is revoked: nothing can be sent through it.";
    case "llm_daily_cap_reached":
      return "The credential has fewer requests left today than this range needs. The count starts again at midnight UTC; narrow the range or lower the limit.";
    case "backfill_in_progress":
      return "This model is already being scored over this campaign. Wait for that one to finish, or cancel it, then start another.";
    case "backfill_not_running":
      return "This backfill is no longer running: it ended before the cancel arrived. The list shows how.";
    case "llm_refused":
      return "The model declined to answer: a refusal is never retried, and no other model is tried.";
    case "not_found":
      return "This model, campaign or backfill is not one your organization may use.";
    default:
      return problemMessage(error);
  }
}

/** The refusals that leave the estimate worthless: it is asked for again. */
const STALE_ESTIMATE = new Set([
  "backfill_changed",
  "backfill_empty",
  "backfill_too_large_for_batch",
  "backfill_mode_unsupported",
  "consent_missing",
  "llm_daily_cap_reached",
]);

/** Whether a refusal means what the estimate showed no longer holds. */
export function estimateOutdated(error: unknown): boolean {
  const code = problemCode(error);
  return code !== null && STALE_ESTIMATE.has(code);
}

/** The field an estimate's 422 points at, in this screen's words. */
export function estimateFieldRefusal(
  error: unknown,
): { field: BackfillField; message: string } | null {
  const fields = fieldMessages(error);
  if (fields.limit) {
    return {
      field: "limit",
      message: `The limit is 1 to ${BACKFILL_LIMIT_MAX.toLocaleString("en")} calls.`,
    };
  }
  if (fields.range_to || fields.range_from) {
    return { field: "to", message: "The period ends before it starts." };
  }
  if (fields.prompt_style) {
    return {
      field: "prompt_style",
      message: "The model takes no such prompt style.",
    };
  }
  if (fields.mode) {
    return {
      field: "mode",
      message:
        problemCode(error) === "backfill_mode_unsupported"
          ? backfillRefusal(error)
          : "Choose one job per call, or the provider's batch interface.",
    };
  }
  return null;
}
