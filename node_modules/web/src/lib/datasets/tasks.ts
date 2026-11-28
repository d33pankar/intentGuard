import type {
  AnnotationItemDetailOut,
  EnvelopeAnnotationItemDetailOut,
} from "@intentguard/api-client";
import { problemCode, problemMessage } from "@/lib/api/errors";
import type { Write } from "@/lib/api/invalidate";
import { count, text } from "./json";

/** What chose a task's items, as the task records it (`selection`). */
export interface TaskSelection {
  campaignId: string | null;
  eventFrom: string | null;
  eventTo: string | null;
  channel: string | null;
  notInOtherTask: boolean;
  sampleSize: number | null;
  seed: number | null;
  /** How many communications the filter matched, and how many were drawn. */
  matched: number | null;
  chosen: number | null;
}

export function taskSelection(
  selection: Readonly<Record<string, unknown>>,
): TaskSelection {
  return {
    campaignId: text(selection.campaign_id),
    eventFrom: text(selection.event_from),
    eventTo: text(selection.event_to),
    channel: text(selection.channel),
    notInOtherTask: selection.not_in_other_task === true,
    sampleSize: count(selection.sample_size),
    seed: count(selection.seed),
    matched: count(selection.matched),
    chosen: count(selection.chosen),
  };
}

/**
 * The item `annotation_items_next` answered with, or null for its 204: no
 * item is left for the caller. The client reads an empty 204 as `{}`.
 */
export function nextItemOf(response: unknown): AnnotationItemDetailOut | null {
  if (!response || typeof response !== "object") {
    return null;
  }
  return (response as EnvelopeAnnotationItemDetailOut).data ?? null;
}

/**
 * A refused reading the annotator simply moves on from (409s of
 * `annotations_create`): what to say, and what someone else's write left
 * stale, the next item, the task and its lists included.
 */
export interface MoveOn {
  notice: string;
  stale: Write;
}

const MOVE_ON: Readonly<Record<string, MoveOn>> = {
  already_annotated: {
    notice:
      "You had already read that item, so your reading stands; here is the next one.",
    stale: "annotationRecorded",
  },
  item_complete: {
    notice:
      "Two people read that item before you; your reading was not needed. Here is the next one.",
    stale: "annotationRecorded",
  },
  item_unavailable: {
    notice:
      "That item's text was removed by retention, so it can no longer be read. Here is the next one.",
    stale: "annotationRecorded",
  },
  task_closed: {
    notice: "The task was closed: no more readings are recorded.",
    stale: "annotationTaskClosed",
  },
  // The member added this case from its decision (slice 4.9): others label it.
  adder_not_blind: {
    notice:
      "You added this case from its decision, so another person labels it. Here is the next item.",
    stale: "annotationRecorded",
  },
  // A case's texts moved between reading and saving (slice 4.9): read it again.
  case_changed: {
    notice:
      "This case changed while you read it: it is shown again with its texts as they are now. Read it again, then label it.",
    stale: "annotationRecorded",
  },
};

/** How to move on after a refused reading, or null for any other problem. */
export function moveOnAfter(error: unknown): MoveOn | null {
  const code = problemCode(error);
  return code !== null && Object.hasOwn(MOVE_ON, code) ? MOVE_ON[code] : null;
}

/**
 * Why a task could not be closed: on a 409 `task_has_disputes`, how many
 * disputed items wait (as the page last read them) and what to do; the API's
 * own words otherwise.
 */
export function closeRefusal(error: unknown, disputed: number): string {
  if (problemCode(error) === "task_has_disputes") {
    const waiting =
      disputed === 1
        ? "A disputed item waits"
        : disputed > 1
          ? `${disputed.toLocaleString("en")} disputed items wait`
          : "Disputed items wait";
    return `${waiting} for an adjudication. Settle each one from the disputed items on this page, then close the task.`;
  }
  if (problemCode(error) === "task_closed") {
    return "The task is closed already.";
  }
  return problemMessage(error);
}
