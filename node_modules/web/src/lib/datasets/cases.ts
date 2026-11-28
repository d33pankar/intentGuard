import type {
  AnnotationItemOut,
  AnnotationTaskOut,
  CaseItemIn,
  DecisionOut,
} from "@intentguard/api-client";
import { problemCode, problemMessage } from "@/lib/api/errors";
import type { Write } from "@/lib/api/invalidate";
import { isWindowed, ROLLING_WINDOW, windowText } from "@/lib/windows";

/*
 * Cases as the annotation screens add and name them (ADR-0029's addendum,
 * slice 4.9): one customer and one campaign that decides by windows, in one
 * window. A month is named by its id (`2026-10`); a rolling window by
 * `rolling_30d` and its end, the 30 days up to it. The API is the authority
 * (`domain/cases.py`, `services.add_case`).
 */

/** The case a windowed decision version decides: its customer, campaign and window. */
export function caseOfDecision(
  decision: Pick<
    DecisionOut,
    "customer" | "campaign_id" | "window_id" | "window_end"
  >,
): CaseItemIn | null {
  if (!isWindowed(decision)) {
    return null;
  }
  return {
    kind: "case",
    customer_id: decision.customer.id,
    campaign_id: decision.campaign_id,
    window_id: decision.window_id,
    // A month is its id alone; a rolling window is named by its end.
    window_end:
      decision.window_id === ROLLING_WINDOW ? decision.window_end : null,
  };
}

/** The open case tasks among `tasks`, which a case can be added to. */
export function openCaseTasks<
  T extends Pick<AnnotationTaskOut, "kind" | "status">,
>(tasks: readonly T[]): T[] {
  return tasks.filter((t) => t.kind === "case" && t.status === "open");
}

/** A case item's window in words, as its list shows it; a communication item has none. */
export function itemWindowText(
  item: Pick<AnnotationItemOut, "window_id" | "window_start" | "window_end">,
): string | null {
  return item.window_id
    ? windowText({
        window_id: item.window_id,
        window_start: item.window_start,
        window_end: item.window_end,
      })
    : null;
}

/**
 * Why a case could not be added (`annotation_items_create`), in the
 * screen's words, and what the refusal says the page read out of date.
 */
export interface CaseRefusal {
  message: string;
  /** What to read again: the task closed or changed kind under the form. */
  stale: Write | null;
}

const REFUSALS: Readonly<Record<string, CaseRefusal>> = {
  case_not_windowed: {
    message:
      "This campaign decides per communication, or the window is not one of its: a case is a month of a monthly campaign, or the 30 days up to an event of a rolling one.",
    stale: null,
  },
  case_empty: {
    message:
      "The window holds no communication of this customer in this campaign: there is nothing to read.",
    stale: null,
  },
  case_too_large: {
    message:
      "The window holds more than 50 communications: a case is read whole, so it is too large to annotate.",
    stale: null,
  },
  item_unavailable: {
    message:
      "A text of this window was removed by retention, so the case can no longer be read whole.",
    stale: null,
  },
  case_in_task: {
    message: "The task already holds this case.",
    stale: null,
  },
  task_full: {
    message:
      "The task holds as many cases as a task may (2,000): add this case to another case task.",
    stale: null,
  },
  task_closed: {
    message: "The task was closed: it takes no more cases. Choose another.",
    stale: "annotationTaskClosed",
  },
  task_kind_mismatch: {
    message:
      "That task annotates single communications, not cases. Choose a case task.",
    stale: "annotationItemCreated",
  },
};

/** The refusal of a case in words; the API's own for anything else. */
export function caseRefusal(error: unknown): CaseRefusal {
  const code = problemCode(error);
  return code !== null && Object.hasOwn(REFUSALS, code)
    ? REFUSALS[code]
    : { message: problemMessage(error), stale: null };
}
